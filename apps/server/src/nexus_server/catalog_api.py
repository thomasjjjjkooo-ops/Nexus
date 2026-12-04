from time import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.catalog import (
    CatalogModel,
    CatalogTemplate,
    DeployInput,
    DeploymentPlan,
    catalog_template,
    catalog_version,
    make_plan,
)
from nexus_server.db import Application, Deployment, DeploymentOperation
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


def deployment_plan(
    request: Request, value: DeployInput, owner: str, task: str
) -> DeploymentPlan:
    template = catalog_template(request.app.state.catalog, value.template_id)
    project = f"nexusapp-{owner.replace('-', '')[:12]}-{task.replace('-', '')[:12]}"
    return make_plan(template, value, owner, project)


@router.get("/templates", operation_id="listCatalogTemplates")
def list_templates(request: Request, _admin: Admin) -> list[CatalogTemplate]:
    return sorted(
        request.app.state.catalog.values(),
        key=lambda template: template.name.casefold(),
    )


@router.post("/preview", operation_id="previewDeployment", dependencies=WRITES)
def preview(payload: DeployInput, request: Request, _admin: Admin) -> Preflight:
    template = catalog_template(request.app.state.catalog, payload.template_id)
    version = catalog_version(template, payload.version)
    plan = make_plan(template, payload, "preview", "nexusapp-preview")
    architecture, blockers = request.app.state.deployment_engine.blockers(
        plan, template.requirements, set(version.download_bytes)
    )
    with Session(request.app.state.engine) as session:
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
    plan = deployment_plan(request, payload, owner, task)
    with Session(request.app.state.engine, expire_on_commit=False) as session:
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
    written = session.execute(
        update(Deployment)
        .where(Deployment.id == deployment.id, Deployment.state == deployment.state)
        .values(state=working_state, last_operation_id=task, volume_names=names)
    )
    if written.rowcount != 1:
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
        )
        candidate = deployment_plan(request, values, deployment.id, task)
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
