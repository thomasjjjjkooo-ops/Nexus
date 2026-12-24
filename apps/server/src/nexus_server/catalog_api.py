from time import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.catalog import (
    CatalogModel,
    CatalogTemplate,
    DeployInput,
    DeploymentPlan,
    Slug,
    catalog_template,
    catalog_version,
    load_all_templates,
    make_plan,
    parse_custom_template,
    resolved_bind_roots,
    validate_plan_binds,
)
from nexus_server.db import (
    Application,
    ApplicationPassword,
    CustomCatalogTemplate,
    Deployment,
    DeploymentOperation,
)
from nexus_server.problem import ApiProblem, ErrorResponse

router = APIRouter(
    prefix="/api/v1/catalog",
    responses=AUTH_ERRORS
    | {
        404: {
            "model": ErrorResponse,
            "description": "Template, deployment or operation not found",
        },
        409: {
            "model": ErrorResponse,
            "description": "Deployment name or state conflict",
        },
        503: {"model": ErrorResponse, "description": "Docker access unavailable"},
    },
)
WRITES = [Depends(require_write_header)]


class ConfirmDeployment(DeployInput):
    confirm: Literal[True]


class ConfirmAction(CatalogModel):
    confirm: Literal[True]


class UpdateDeployment(ConfirmAction):
    version: str = Field(min_length=1, max_length=64)


class RemoveDeployment(ConfirmAction):
    retain_data: bool


class CustomTemplateInput(CatalogModel):
    yaml_text: str = Field(min_length=1, max_length=65536)


class OpenListPasswordResetInput(CatalogModel):
    password_id: UUID


class OpenListPasswordResetResult(BaseModel):
    deployment_id: UUID
    updated: bool


class Preflight(BaseModel):
    plan: DeploymentPlan
    architecture: str | None
    download_bytes: int | None
    blockers: list[str]


class OperationStatus(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    deployment_id: UUID
    kind: str
    state: str
    step: str
    created_at: int
    updated_at: int
    error: str | None


class DeploymentStatus(BaseModel):
    id: UUID
    name: str
    template_id: str
    state: str
    plan: DeploymentPlan
    volume_names: list[str]
    operation: OperationStatus


def load_deployment(session: Session, identity: UUID) -> Deployment:
    row = session.get(Deployment, str(identity))
    if row is None or row.state == "removed":
        raise ApiProblem(404, "deployment_missing", "The deployment does not exist.")
    return row


def ensure_docker(request: Request) -> None:
    request.app.state.deployment_engine.executable()


def commit(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as error:
        raise ApiProblem(
            409,
            "deployment_conflict",
            "Another application or deployment already uses this name.",
        ) from error


def new_operation(
    identity: str,
    deployment: Deployment,
    actor: str,
    kind: str,
    plan: DeploymentPlan,
    *,
    remove_data: bool = False,
) -> DeploymentOperation:
    now = int(time())
    return DeploymentOperation(
        id=identity,
        deployment_id=deployment.id,
        kind=kind,
        actor=actor,
        state="queued",
        step="queued",
        started_from=deployment.state,
        plan=plan.model_dump(mode="json"),
        remove_data=remove_data,
        created_at=now,
        updated_at=now,
    )


def validate_secret_bindings(
    request: Request, session: Session, plan: DeploymentPlan
) -> list[str]:
    if not plan.secret_bindings:
        return []
    errors: list[str] = []
    if not request.app.state.password_vault.enabled:
        errors.append(
            "Configure the Nexus encryption key before binding password vault secrets."
        )
        return errors
    for env_key, password_id in plan.secret_bindings.items():
        if session.get(ApplicationPassword, password_id) is None:
            errors.append(
                f"Password vault entry for {env_key} ({password_id}) does not exist."
            )
    return errors


def deployment_plan(
    request: Request, session: Session, value: DeployInput, owner: str, task: str
) -> DeploymentPlan:
    templates = load_all_templates(request.app.state.catalog, session)
    template = catalog_template(templates, value.template_id)
    project = f"nexusapp-{owner.replace('-', '')[:12]}-{task.replace('-', '')[:12]}"
    plan = make_plan(
        template,
        value,
        owner,
        project,
        allowed_bind_roots=request.app.state.settings.storage_bind_roots,
    )
    secret_errors = validate_secret_bindings(request, session, plan)
    if secret_errors:
        raise ApiProblem(422, "secret_missing", secret_errors[0])
    return plan


@router.get("/bind-roots", operation_id="listStorageBindRoots")
def list_bind_roots(request: Request, _admin: Admin) -> list[str]:
    roots = resolved_bind_roots(request.app.state.settings.storage_bind_roots)
    return [str(root) for root in roots]


@router.get("/templates", operation_id="listCatalogTemplates")
def list_templates(request: Request, _admin: Admin) -> list[CatalogTemplate]:
    with Session(request.app.state.engine) as session:
        templates = load_all_templates(request.app.state.catalog, session)
    return sorted(
        templates.values(),
        key=lambda template: template.name.casefold(),
    )


@router.post(
    "/custom",
    operation_id="importCustomTemplate",
    status_code=201,
    dependencies=WRITES,
)
def import_custom_template(
    payload: CustomTemplateInput, request: Request, admin: Admin
) -> CatalogTemplate:
    template = parse_custom_template(payload.yaml_text, set(request.app.state.catalog))
    now = int(time())
    with Session(request.app.state.engine) as session:
        existing = session.get(CustomCatalogTemplate, template.id)
        if existing is not None:
            raise ApiProblem(
                409,
                "template_exists",
                "A custom template with this id already exists. Delete it before re-importing.",
            )
        session.add(
            CustomCatalogTemplate(
                id=template.id,
                name=template.name,
                yaml_text=payload.yaml_text,
                created_by=admin.username,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(audit_event(admin.username, "catalog.custom.import", template.id))
        session.commit()
    return template


@router.delete(
    "/custom/{template_id}",
    operation_id="deleteCustomTemplate",
    status_code=204,
    dependencies=WRITES,
)
def delete_custom_template(
    template_id: Slug, request: Request, admin: Admin
) -> Response:
    with Session(request.app.state.engine) as session:
        row = session.get(CustomCatalogTemplate, template_id)
        if row is None:
            raise ApiProblem(
                404,
                "template_missing",
                "The requested custom application template does not exist.",
            )
        in_use = session.scalar(
            select(Deployment.id)
            .where(Deployment.template_id == template_id, Deployment.state != "removed")
            .limit(1)
        )
        if in_use is not None:
            raise ApiProblem(
                409,
                "template_in_use",
                "Remove existing deployments using this template before deleting it.",
            )
        session.delete(row)
        session.add(audit_event(admin.username, "catalog.custom.delete", template_id))
        session.commit()
    return Response(status_code=204)


@router.post("/preview", operation_id="previewDeployment", dependencies=WRITES)
def preview(payload: DeployInput, request: Request, _admin: Admin) -> Preflight:
    with Session(request.app.state.engine) as session:
        templates = load_all_templates(request.app.state.catalog, session)
        template = catalog_template(templates, payload.template_id)
        version = catalog_version(template, payload.version)
        plan = make_plan(
            template,
            payload,
            "preview",
            "nexusapp-preview",
            allowed_bind_roots=request.app.state.settings.storage_bind_roots,
        )
        architecture, blockers = request.app.state.deployment_engine.blockers(
            plan, template.requirements, set(version.download_bytes)
        )
        blockers.extend(validate_secret_bindings(request, session, plan))
        if session.scalar(
            select(Application.id).where(Application.name == payload.name)
        ) or session.scalar(
            select(Deployment.id).where(Deployment.name == payload.name)
        ):
            blockers.append("Another application or deployment already uses this name.")
    return Preflight(
        plan=plan,
        architecture=architecture,
        download_bytes=version.download_bytes.get(architecture),
        blockers=blockers,
    )


@router.get("/deployments", operation_id="listDeployments")
def list_deployments(request: Request, _admin: Admin) -> list[DeploymentStatus]:
    with Session(request.app.state.engine) as session:
        rows = session.execute(
            select(Deployment, DeploymentOperation)
            .join(
                DeploymentOperation,
                Deployment.last_operation_id == DeploymentOperation.id,
            )
            .where(Deployment.state != "removed")
            .order_by(Deployment.name)
        )
        return [
            DeploymentStatus(
                id=row.id,
                name=row.name,
                template_id=row.template_id,
                state=row.state,
                plan=DeploymentPlan.model_validate(row.plan),
                volume_names=row.volume_names,
                operation=OperationStatus.model_validate(operation),
            )
            for row, operation in rows
        ]


@router.get("/operations/{operation_id}", operation_id="getDeploymentOperation")
def read_operation(
    operation_id: UUID, request: Request, _admin: Admin
) -> OperationStatus:
    with Session(request.app.state.engine) as session:
        operation = session.get(DeploymentOperation, str(operation_id))
        if operation is None:
            raise ApiProblem(
                404, "operation_missing", "The deployment operation does not exist."
            )
        return OperationStatus.model_validate(operation)


@router.post(
    "/deployments",
    operation_id="deployCatalogApp",
    status_code=202,
    dependencies=WRITES,
)
def deploy(
    payload: ConfirmDeployment, request: Request, admin: Admin
) -> OperationStatus:
    ensure_docker(request)
    owner, task = str(uuid4()), str(uuid4())
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        plan = deployment_plan(request, session, payload, owner, task)
        if session.scalar(
            select(Application.id).where(Application.name == payload.name)
        ):
            raise ApiProblem(
                409,
                "deployment_conflict",
                "Another application already uses this name.",
            )
        deployment = Deployment(
            id=owner,
            name=payload.name,
            template_id=payload.template_id,
            state="deploying",
            plan=plan.model_dump(mode="json"),
            volume_names=list(plan.volumes.values()),
            last_operation_id=task,
        )
        session.add(deployment)
        try:
            session.flush()
        except IntegrityError as error:
            raise ApiProblem(
                409, "deployment_conflict", "Another deployment already uses this name."
            ) from error
        operation = new_operation(task, deployment, admin.username, "deploy", plan)
        session.add(operation)
        commit(session)
    request.app.state.deployment_worker.wake.set()
    return OperationStatus.model_validate(operation)


def reserve(
    request: Request,
    session: Session,
    deployment: Deployment,
    plan: DeploymentPlan,
    task: str,
    working_state: str,
    actor: str,
    kind: str,
    *,
    remove_data: bool = False,
) -> OperationStatus:
    operation = new_operation(
        task, deployment, actor, kind, plan, remove_data=remove_data
    )
    names = sorted(set(deployment.volume_names).union(plan.volumes.values()))
    written = session.scalar(
        update(Deployment)
        .where(Deployment.id == deployment.id, Deployment.state == deployment.state)
        .values(state=working_state, last_operation_id=task, volume_names=names)
        .returning(Deployment.id)
    )
    if written is None:
        raise ApiProblem(
            409,
            "deployment_busy",
            "The deployment state changed. Refresh its status and retry.",
        )
    session.add(operation)
    commit(session)
    request.app.state.deployment_worker.wake.set()
    return OperationStatus.model_validate(operation)


@router.post(
    "/deployments/{identity}/update",
    operation_id="updateDeployment",
    status_code=202,
    dependencies=WRITES,
)
def upgrade(
    identity: UUID, payload: UpdateDeployment, request: Request, admin: Admin
) -> OperationStatus:
    ensure_docker(request)
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        deployment = load_deployment(session, identity)
        if deployment.state != "active":
            raise ApiProblem(
                409, "deployment_busy", "Only an active deployment can be updated."
            )
        current = DeploymentPlan.model_validate(deployment.plan)
        if payload.version == current.version:
            raise ApiProblem(
                409, "version_unchanged", "Choose a different pinned version."
            )
        task = str(uuid4())
        values = DeployInput(
            template_id=deployment.template_id,
            name=deployment.name,
            version=payload.version,
            ports=current.ports,
            environment=current.environment,
            host_binds=current.host_binds,
        )
        candidate = deployment_plan(request, session, values, deployment.id, task)
        return reserve(
            request,
            session,
            deployment,
            candidate,
            task,
            "updating",
            admin.username,
            "update",
        )


@router.post(
    "/deployments/{identity}/restore",
    operation_id="restoreDeployment",
    status_code=202,
    dependencies=WRITES,
)
def restore(
    identity: UUID, _payload: ConfirmAction, request: Request, admin: Admin
) -> OperationStatus:
    ensure_docker(request)
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        deployment = load_deployment(session, identity)
        if deployment.state not in ("retained", "failed"):
            raise ApiProblem(
                409,
                "deployment_busy",
                "Only a retained or failed deployment can be restored.",
            )
        plan = DeploymentPlan.model_validate(deployment.plan)
        validate_plan_binds(
            plan,
            deployment.template_id,
            request.app.state.catalog,
            request.app.state.settings.storage_bind_roots,
        )
        secret_errors = validate_secret_bindings(request, session, plan)
        if secret_errors:
            raise ApiProblem(422, "secret_missing", secret_errors[0])
        return reserve(
            request,
            session,
            deployment,
            plan,
            str(uuid4()),
            "deploying",
            admin.username,
            "restore",
        )


@router.post(
    "/deployments/{identity}/remove",
    operation_id="removeDeployment",
    status_code=202,
    dependencies=WRITES,
)
def remove(
    identity: UUID, payload: RemoveDeployment, request: Request, admin: Admin
) -> OperationStatus:
    ensure_docker(request)
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        deployment = load_deployment(session, identity)
        if deployment.state not in ("active", "retained", "failed"):
            raise ApiProblem(
                409,
                "deployment_busy",
                "Wait for the current operation before removing the deployment.",
            )
        plan = DeploymentPlan.model_validate(deployment.plan)
        return reserve(
            request,
            session,
            deployment,
            plan,
            str(uuid4()),
            "removing",
            admin.username,
            "remove",
            remove_data=not payload.retain_data,
        )


@router.post(
    "/deployments/{identity}/openlist-password",
    operation_id="resetOpenListAdminPassword",
    dependencies=WRITES,
)
def reset_openlist_password(
    identity: UUID,
    payload: OpenListPasswordResetInput,
    request: Request,
    admin: Admin,
) -> OpenListPasswordResetResult:
    ensure_docker(request)
    vault = request.app.state.password_vault
    if not vault.enabled:
        raise ApiProblem(
            503,
            "vault_disabled",
            "Configure the Nexus encryption key before using Password Manager bindings.",
        )
    with Session(request.app.state.engine) as session:
        deployment = load_deployment(session, identity)
        if deployment.template_id != "openlist":
            raise ApiProblem(
                422,
                "unsupported_template",
                "Admin password reset is only available for OpenList deployments.",
            )
        if deployment.state != "active":
            raise ApiProblem(
                409,
                "deployment_busy",
                "Only an active OpenList deployment can reset its admin password.",
            )
        app_row = session.get(Application, deployment.id)
        if app_row is None or not app_row.container_id:
            raise ApiProblem(
                409,
                "container_missing",
                "The OpenList container is not registered or running.",
            )
        pw_row = session.get(ApplicationPassword, str(payload.password_id))
        if pw_row is None:
            raise ApiProblem(
                404,
                "password_missing",
                "The selected Password Manager entry does not exist.",
            )
        opened = vault.open(pw_row.encrypted_password)
        prefix = pw_row.id + ":"
        if opened is None or not opened.startswith(prefix):
            raise vault.invalid()
        secret_value = opened[len(prefix) :]
        container_id = app_row.container_id
    request.app.state.deployment_engine.reset_openlist_password(
        container_id, str(identity), secret_value
    )
    with Session(request.app.state.engine) as session:
        session.add(
            audit_event(
                admin.username, "catalog.openlist.password_set", deployment.name
            )
        )
        session.commit()
    return OpenListPasswordResetResult(deployment_id=identity, updated=True)
