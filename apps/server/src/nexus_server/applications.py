import json
from collections.abc import Iterator
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.adapters.base import Operation, ServiceAdapter, ServiceStatus
from nexus_server.adapters.docker import (
    ContainerStats,
    ContainerSummary,
    DockerAdapter,
    LogOutput,
)
from nexus_server.auth import AUTH_ERRORS, Admin, Observe, Operate, require_write_header
from nexus_server.db import Application, AuditEvent, Deployment
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem, ErrorResponse

Kind = Literal["external", "docker"]
WRITE = [Depends(require_write_header)]
APP_ERRORS = AUTH_ERRORS | {
    404: {"model": ErrorResponse, "description": "Application or container not found"},
    409: {
        "model": ErrorResponse,
        "description": "Conflict with the application or container state",
    },
    502: {"model": ErrorResponse, "description": "Docker returned an error"},
    503: {"model": ErrorResponse, "description": "Docker unavailable"},
}
router = APIRouter(prefix="/api/v1/apps", responses=APP_ERRORS)


class ApplicationInput(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    kind: Kind
    ui_url: WebURL
    health_url: WebURL | None = None
    container_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @model_validator(mode="after")
    def validate_binding(self) -> "ApplicationInput":
        if (self.kind == "docker") != (self.container_id is not None):
            raise ValueError("A container ID is required for Docker applications only.")
        return self


class RegisteredApp(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    kind: Kind
    ui_url: str
    health_url: str | None
    container_id: str | None
    deployment_managed: bool = False
    web_ui: bool = True


class DockerContainers(BaseModel):
    enabled: bool
    containers: list[ContainerSummary]


def get_app(database: Session, app_id: UUID) -> Application:
    app = database.get(Application, str(app_id))
    if app is None:
        raise ApiProblem(
            404, "application_missing", "The application is not registered."
        )
    return app


def registered_app(request: Request, app_id: UUID) -> Application:
    with Session(request.app.state.engine) as database:
        return get_app(database, app_id)


def app_view(app: Application, deployment: Deployment | None) -> RegisteredApp:
    return RegisteredApp.model_validate(app).model_copy(
        update={
            "deployment_managed": deployment is not None,
            "web_ui": deployment.plan["web_ui"] if deployment else True,
        }
    )


def require_manual_registration(database: Session, app_id: str) -> None:
    if database.get(Deployment, app_id) is not None:
        raise ApiProblem(
            409,
            "catalog_managed",
            "Use the deployment controls to modify or remove this catalog application.",
        )


def validate_configuration(
    request: Request, payload: ApplicationInput, existing: Application | None = None
) -> None:
    if (
        payload.health_url
        and str(payload.health_url) not in request.app.state.settings.health_targets
    ):
        raise ApiProblem(
            403,
            "health_target_not_allowed",
            "The probe URL is outside the configured allowlist.",
        )
    if payload.container_id and (
        existing is None or payload.container_id != existing.container_id
    ):
        container = request.app.state.docker.inspect(payload.container_id)
        if (container["Config"].get("Labels") or {}).get("io.nexus.deployment"):
            raise ApiProblem(
                409,
                "catalog_managed",
                "This container is already managed by the catalog.",
            )


def commit_configuration(database: Session) -> None:
    try:
        database.commit()
    except IntegrityError as error:
        raise ApiProblem(
            409, "application_duplicate", "The name or container is already registered."
        ) from error


def audit_event(
    actor: str, action: str, subject: str, outcome: str = "success"
) -> AuditEvent:
    return AuditEvent(
        at=int(time()), actor=actor, action=action, subject=subject, outcome=outcome
    )


def docker_for_app(request: Request, app: Application) -> DockerAdapter:
    if app.kind != "docker":
        raise ApiProblem(
            409,
            "operation_unavailable",
            "External applications only support health checks.",
        )
    return request.app.state.docker


@router.get("", operation_id="listApps")
def list_apps(request: Request, _admin: Observe) -> list[RegisteredApp]:
    with Session(request.app.state.engine) as database:
        return [
            app_view(app, deployment)
            for app, deployment in database.execute(
                select(Application, Deployment)
                .outerjoin(Deployment, Application.id == Deployment.id)
                .order_by(Application.name, Application.id)
            )
        ]


@router.get("/docker/containers", operation_id="listDockerContainers")
def list_docker_containers(request: Request, _admin: Admin) -> DockerContainers:
    adapter: DockerAdapter = request.app.state.docker
    return DockerContainers(
        enabled=adapter.client is not None,
        containers=adapter.containers() if adapter.client else [],
    )


@router.post("", operation_id="registerApp", status_code=201, dependencies=WRITE)
def register_app(
    payload: ApplicationInput, request: Request, admin: Admin
) -> RegisteredApp:
    validate_configuration(request, payload)
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        if database.scalar(
            select(Deployment.id).where(Deployment.name == payload.name)
        ):
            raise ApiProblem(
                409,
                "application_duplicate",
                "The name is already reserved by a catalog deployment.",
            )
        app = Application(id=str(uuid4()), **payload.model_dump(mode="json"))
        database.add(app)
        database.add(audit_event(admin.username, "app.register", app.name))
        commit_configuration(database)
        return RegisteredApp.model_validate(app)


@router.get("/{app_id}", operation_id="getApp")
def read_app(app_id: UUID, request: Request, _admin: Observe) -> RegisteredApp:
    with Session(request.app.state.engine) as database:
        app = get_app(database, app_id)
        return app_view(app, database.get(Deployment, app.id))


@router.put("/{app_id}", operation_id="updateApp", dependencies=WRITE)
def edit_app(
    app_id: UUID, payload: ApplicationInput, request: Request, admin: Admin
) -> RegisteredApp:
    existing = registered_app(request, app_id)
    validate_configuration(request, payload, existing)
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        app = get_app(database, app_id)
        require_manual_registration(database, app.id)
        if database.scalar(
            select(Deployment.id).where(Deployment.name == payload.name)
        ):
            raise ApiProblem(
                409,
                "application_duplicate",
                "The name is already reserved by a catalog deployment.",
            )
        for key, value in payload.model_dump(mode="json").items():
            setattr(app, key, value)
        database.add(audit_event(admin.username, "app.update", app.name))
        commit_configuration(database)
        return RegisteredApp.model_validate(app)


@router.delete(
    "/{app_id}", operation_id="unregisterApp", status_code=204, dependencies=WRITE
)
def remove_app(app_id: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        app = get_app(database, app_id)
        require_manual_registration(database, app.id)
        database.add(audit_event(admin.username, "app.unregister", app.name))
        database.delete(app)
        database.commit()
    return Response(status_code=204)


@router.get("/{app_id}/status", operation_id="getAppStatus")
def app_status(app_id: UUID, request: Request, _admin: Observe) -> ServiceStatus:
    app = registered_app(request, app_id)
    adapter: ServiceAdapter = (
        request.app.state.docker if app.kind == "docker" else request.app.state.external
    )
    status = adapter.status(app)
    monitor_worker = getattr(request.app.state, "monitor_worker", None)
    if monitor_worker is not None:
        monitor_worker.record(app.id, status, min_gap_seconds=5)
    return status


@router.get("/{app_id}/logs", operation_id="getAppLogs")
def app_logs(
    app_id: UUID,
    request: Request,
    admin: Admin,
    tail: Annotated[int, Query(ge=1, le=500)] = 200,
) -> LogOutput:
    app = registered_app(request, app_id)
    adapter = docker_for_app(request, app)
    logs = adapter.logs(app.container_id, tail)
    with Session(request.app.state.engine) as database:
        database.add(audit_event(admin.username, "app.logs", app.name))
        database.commit()
    return logs


@router.get("/{app_id}/stats", operation_id="getAppStats")
def app_stats(app_id: UUID, request: Request, _admin: Observe) -> ContainerStats:
    app = registered_app(request, app_id)
    adapter = docker_for_app(request, app)
    return adapter.stats(app.container_id)


@router.get("/{app_id}/logs/stream", operation_id="streamAppLogs")
def stream_app_logs(
    app_id: UUID,
    request: Request,
    admin: Admin,
    tail: Annotated[int, Query(ge=1, le=500)] = 100,
    duration: Annotated[int, Query(ge=1, le=120)] = 60,
) -> StreamingResponse:
    app = registered_app(request, app_id)
    adapter = docker_for_app(request, app)
    # Pre-validate authorization & log availability before opening SSE stream
    container = adapter.inspect(app.container_id)
    if container["HostConfig"]["LogConfig"]["Type"] == "none":
        raise ApiProblem(
            409, "logs_unavailable", "Logging is disabled for this container."
        )
    with Session(request.app.state.engine) as database:
        database.add(audit_event(admin.username, "app.logs.stream", app.name))
        database.commit()

    def events() -> Iterator[str]:
        try:
            for line in adapter.stream_logs(
                app.container_id, tail=tail, max_seconds=duration
            ):
                yield f"event: log\ndata: {json.dumps({'line': line})}\n\n"
            yield 'event: end\ndata: {"reason":"complete"}\n\n'
        except ApiProblem as error:
            yield f"event: error\ndata: {json.dumps({'code': error.code, 'message': error.message})}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post(
    "/{app_id}/{operation}",
    operation_id="operateApp",
    status_code=204,
    dependencies=WRITE,
)
def operate_app(
    app_id: UUID, operation: Operation, request: Request, admin: Operate
) -> Response:
    lock = request.app.state.deployment_worker.operation_lock(str(app_id))
    if not lock.acquire(blocking=False):
        raise ApiProblem(
            409,
            "deployment_busy",
            "Wait for the current application operation to finish.",
        )
    try:
        operate_registered_app(app_id, operation, request, admin.username)
    finally:
        lock.release()
    return Response(status_code=204)


def operate_registered_app(
    app_id: UUID, operation: Operation, request: Request, actor: str
) -> None:
    app = registered_app(request, app_id)
    adapter = docker_for_app(request, app)
    engine = request.app.state.engine
    with Session(engine, expire_on_commit=False) as database:
        deployment = database.get(Deployment, app.id)
        if deployment and deployment.state != "active":
            raise ApiProblem(
                409,
                "deployment_busy",
                "Wait for the current deployment operation to finish.",
            )
        event = audit_event(actor, f"app.{operation}", app.name, "pending")
        database.add(event)
        database.commit()
    outcome = "failed"
    try:
        adapter.operate(app.container_id, operation)
        outcome = "success"
    finally:
        with Session(engine) as database:
            database.execute(
                update(AuditEvent)
                .where(AuditEvent.id == event.id)
                .values(outcome=outcome)
            )
            database.commit()
