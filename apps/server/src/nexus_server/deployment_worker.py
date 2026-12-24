import logging
from pathlib import Path
from threading import Event, Lock, Thread
from time import time

from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_server.adapters.deployment_engine import DeploymentEngine, DockerCommandError
from nexus_server.alerts import AlertManager
from nexus_server.catalog import (
    CatalogTemplate,
    DeploymentPlan,
    catalog_template,
    catalog_version,
    load_all_templates,
    validate_plan_binds,
)
from nexus_server.db import (
    Application,
    ApplicationPassword,
    AuditEvent,
    Deployment,
    DeploymentOperation,
)
from nexus_server.problem import ApiProblem
from nexus_server.secrets import Vault

logger = logging.getLogger(__name__)


class DeploymentWorker:
    def __init__(
        self,
        database: Engine,
        docker: DeploymentEngine,
        templates: dict[str, CatalogTemplate],
        alerts: AlertManager | None = None,
        password_vault: Vault | None = None,
        allowed_bind_roots: tuple[Path, ...] = (),
    ):
        self.database = database
        self.docker = docker
        self.templates = templates
        self.alerts = alerts
        self.password_vault = password_vault
        self.allowed_bind_roots = allowed_bind_roots
        self.wake = Event()
        self.locks: dict[str, Lock] = {}
        self.locks_guard = Lock()
        self.thread = Thread(target=self.loop, name="nexus-deployment", daemon=True)

    def operation_lock(self, identity: str) -> Lock:
        with self.locks_guard:
            if identity not in self.locks:
                self.locks[identity] = Lock()
            return self.locks[identity]

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.docker.closing.set()
        self.wake.set()
        self.thread.join(timeout=6)

    def loop(self) -> None:
        while not self.docker.closing.is_set():
            try:
                picked = self.take_operation()
                if picked is not None:
                    operation, deployment, recovering = picked
                    with self.operation_lock(deployment.id):
                        self.execute(operation, deployment, recovering)
                    continue
            except InterruptedError:
                break
            except SQLAlchemyError:
                logger.warning("Deployment worker will retry the database operation.")
            self.wake.wait(timeout=1)
            self.wake.clear()

    def take_operation(self) -> tuple[DeploymentOperation, Deployment, bool] | None:
        with Session(self.database, expire_on_commit=False) as session:
            operation = session.scalar(
                select(DeploymentOperation)
                .where(DeploymentOperation.state.in_(("running", "queued")))
                .order_by(
                    (DeploymentOperation.state == "running").desc(),
                    DeploymentOperation.created_at,
                    DeploymentOperation.id,
                )
                .limit(1)
            )
            if operation is None:
                return None
            recovering = operation.state == "running"
            if not recovering:
                claimed = session.scalar(
                    update(DeploymentOperation)
                    .where(
                        DeploymentOperation.id == operation.id,
                        DeploymentOperation.state == "queued",
                    )
                    .values(state="running", step="preflight", updated_at=int(time()))
                    .returning(DeploymentOperation.id)
                )
                if claimed is None:
                    return None
            deployment = session.get_one(Deployment, operation.deployment_id)
            session.commit()
            return operation, deployment, recovering

    def step(
        self,
        operation: DeploymentOperation,
        stage: str,
        *,
        restart_previous: bool | None = None,
    ) -> None:
        with Session(self.database) as session:
            saved = session.get_one(DeploymentOperation, operation.id)
            saved.step = stage
            saved.updated_at = int(time())
            if restart_previous is not None:
                saved.restart_previous = restart_previous
                operation.restart_previous = restart_previous
            session.commit()
        operation.step = stage

    def execute(
        self, operation: DeploymentOperation, deployment: Deployment, recovering: bool
    ) -> None:
        candidate = DeploymentPlan.model_validate(operation.plan)
        current = DeploymentPlan.model_validate(deployment.plan)
        if recovering and operation.kind != "remove":
            self.recover(
                operation,
                deployment,
                candidate,
                current,
                "Deployment interrupted before completion.",
            )
            return
        try:
            if operation.kind == "remove":
                self.remove(operation, deployment, current)
                return
            identity = self.install(operation, deployment, candidate, current)
            self.complete(operation, "active", candidate, identity)
        except (DockerCommandError, ApiProblem) as error:
            if operation.kind == "remove":
                state = (
                    "retained"
                    if operation.step == "removing_data"
                    else operation.started_from
                )
                self.complete(operation, state, current, error=str(error))
            else:
                self.recover(operation, deployment, candidate, current, str(error))

    def install(
        self,
        operation: DeploymentOperation,
        deployment: Deployment,
        candidate: DeploymentPlan,
        current: DeploymentPlan,
    ) -> str:
        owner = deployment.id
        is_update = operation.kind == "update"
        previous_id = None
        previous_running = False
        if is_update:
            with Session(self.database) as session:
                previous = session.get(Application, owner)
                previous_id = previous.container_id if previous else None
            container = self.docker.docker.inspect(previous_id)
            if container["Config"]["Labels"].get("io.nexus.deployment") != owner:
                raise DockerCommandError(
                    "The current container is outside this deployment's ownership."
                )
            previous_running = container["State"]["Running"]

        if operation.kind == "restore":
            collision = self.docker.conflicts(set(candidate.ports.values()))
            errors = (
                [f"Ports already in use: {', '.join(map(str, sorted(collision)))}"]
                if collision
                else []
            )
        else:
            with Session(self.database) as session:
                all_templates = load_all_templates(self.templates, session)
            template = catalog_template(all_templates, deployment.template_id)
            version = catalog_version(template, candidate.version)
            _, errors = self.docker.blockers(
                candidate,
                template.requirements,
                set(version.download_bytes),
                previous_id,
            )
        if errors:
            raise DockerCommandError("\n".join(errors))

        validate_plan_binds(
            candidate, deployment.template_id, self.templates, self.allowed_bind_roots
        )
        self.docker.compose(candidate, "config", "--quiet", timeout=15)
        self.step(operation, "pulling")
        self.docker.compose(candidate, "pull", "--policy", "missing", "--quiet")

        # A missing binding must fail before stopping a working installation.
        resolved_secrets = self.resolve_secrets(candidate)
        if is_update:
            if candidate.volumes.keys() != current.volumes.keys():
                raise DockerCommandError(
                    "Volume layout changed. This update requires an explicit data migration."
                )
            for name in current.volumes.values():
                self.docker.provision_volume(name, owner, existing=True)
            self.step(operation, "copying_data", restart_previous=previous_running)
            self.docker.compose(current, "stop", "--timeout", "5", timeout=35)
            for key, source in current.volumes.items():
                self.docker.snapshot_volume(
                    source,
                    candidate.volumes[key],
                    owner,
                    f"{candidate.project}-copy-{key}",
                )
        else:
            self.step(operation, "preparing_data")
            for name in candidate.volumes.values():
                self.docker.provision_volume(
                    name, owner, existing=operation.started_from == "retained"
                )
        if operation.started_from != "retained":
            for key, filesystem_owner in candidate.volume_owners.items():
                self.docker.set_volume_owner(
                    candidate.volumes[key],
                    owner,
                    filesystem_owner,
                    f"{candidate.project}-copy-{key}",
                )

        validate_plan_binds(
            candidate, deployment.template_id, self.templates, self.allowed_bind_roots
        )
        self.step(operation, "starting")
        identity = self.docker.start(candidate, owner, secrets=resolved_secrets)
        if is_update:
            self.step(operation, "switching")
            self.docker.down(current)
        return identity

    def resolve_secrets(self, plan: DeploymentPlan) -> dict[str, str]:
        if not plan.secret_bindings:
            return {}
        if self.password_vault is None or not self.password_vault.enabled:
            raise DockerCommandError(
                "Password vault is unavailable to decrypt deployment secrets."
            )
        resolved: dict[str, str] = {}
        with Session(self.database) as session:
            for env_key, password_id in plan.secret_bindings.items():
                entry = session.get(ApplicationPassword, password_id)
                if entry is None:
                    raise DockerCommandError(
                        f"Referenced password entry for {env_key} no longer exists."
                    )
                value = self.password_vault.open(entry.encrypted_password)
                prefix = entry.id + ":"
                if value is None or not value.startswith(prefix):
                    raise DockerCommandError(
                        f"Could not decrypt password entry bound to {env_key}."
                    )
                if "\x00" in value:
                    raise DockerCommandError(
                        f"The password bound to {env_key} contains a NUL character."
                    )
                resolved[env_key] = value[len(prefix) :]
        return resolved

    def recover(
        self,
        operation: DeploymentOperation,
        deployment: Deployment,
        candidate: DeploymentPlan,
        current: DeploymentPlan,
        message: str,
    ) -> None:
        previous_step = operation.step
        self.step(operation, "rolling_back")
        state = "active" if operation.kind == "update" else operation.started_from
        if state not in ("active", "retained"):
            state = "failed"
        issues = []
        # The candidate has no side effects before data preparation begins.
        if previous_step not in ("preflight", "pulling") or operation.restart_previous:
            try:
                self.docker.remove_helpers(candidate, deployment.id)
                self.docker.down(candidate)
            except (DockerCommandError, ApiProblem) as error:
                issues.append(str(error))
        identity = None
        if operation.restart_previous:
            try:
                validate_plan_binds(
                    current,
                    deployment.template_id,
                    self.templates,
                    self.allowed_bind_roots,
                )
                identity = self.docker.start(
                    current, deployment.id, secrets=self.resolve_secrets(current)
                )
            except (DockerCommandError, ApiProblem) as error:
                state = "failed"
                issues.append(f"Previous version could not be restarted: {error}")
        if issues:
            message = "\n".join((message, *issues))
        self.complete(operation, state, current, identity, error=message)

    def remove(
        self,
        operation: DeploymentOperation,
        deployment: Deployment,
        current: DeploymentPlan,
    ) -> None:
        if operation.step != "removing_data":
            self.step(operation, "stopping")
            self.docker.down(current)
            self.step(operation, "removing_data")
        if operation.remove_data:
            for name in deployment.volume_names:
                self.docker.erase_volume(name, deployment.id)
        self.complete(
            operation, "removed" if operation.remove_data else "retained", current
        )

    def complete(
        self,
        operation: DeploymentOperation,
        state: str,
        plan: DeploymentPlan,
        container_id: str | None = None,
        *,
        error: str | None = None,
    ) -> None:
        now = int(time())
        with Session(self.database) as session:
            saved = session.get_one(DeploymentOperation, operation.id)
            deployment = session.get_one(Deployment, operation.deployment_id)
            app = session.get(Application, deployment.id)
            deployment.state = state
            deployment.plan = plan.model_dump(mode="json")
            subject = deployment.name
            if container_id:
                if app is None:
                    app = Application(
                        id=deployment.id, name=subject, kind="docker", health_url=None
                    )
                    session.add(app)
                app.container_id = container_id
                app.ui_url = f"http://127.0.0.1:{next(iter(plan.ports.values()))}/"
            if (
                operation.kind == "remove"
                and state in ("retained", "removed")
                and app is not None
            ):
                session.delete(app)
            if state == "removed":
                deployment.name = "deleted-" + deployment.id
                deployment.volume_names = []
            saved.state = "failed" if error else "succeeded"
            saved.step = "failed" if error else "done"
            saved.error = error[:3000] if error else None
            saved.updated_at = now
            session.add(
                AuditEvent(
                    at=now,
                    actor=operation.actor,
                    action=f"catalog.{operation.kind}",
                    subject=subject,
                    outcome="failed" if error else "success",
                )
            )
            session.commit()
        if error and self.alerts is not None:
            try:
                self.alerts.dispatch_event(
                    "deployment_failed",
                    subject=f"Deployment failed: {subject}",
                    summary=f"{operation.kind} failed for {subject}: {error[:240]}",
                    severity="critical",
                    target_id=operation.deployment_id,
                    target_name=subject,
                )
            except Exception:
                logger.warning("Alert dispatch for deployment failure failed.")
