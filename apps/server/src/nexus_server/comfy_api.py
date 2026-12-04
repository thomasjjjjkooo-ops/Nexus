import asyncio
import hmac
import json
from time import time
from typing import Annotated
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nexus_server.access import Capability
from nexus_server.ai_gateway import Name, allowed_base, commit
from nexus_server.applications import audit_event
from nexus_server.auth import (
    AUTH_ERRORS,
    Admin,
    ComputeAccess,
    Principal,
    require_write_header,
    session_principal,
)
from nexus_server.comfy_worker import ACTIVE
from nexus_server.db import ComfyInstance, ComfyRun, ComfyWorkflow, ComputeJob
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem

router = APIRouter(prefix="/api/v1/ai/comfy", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]


class InstanceInput(BaseModel):
    name: Name
    base_url: WebURL


class InstanceView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    base_url: str


class WorkflowInput(BaseModel):
    name: Name
    graph: dict[str, dict] = Field(min_length=1, max_length=400)

    @field_validator("graph")
    @classmethod
    def validate_graph(cls, graph):
        if len(json.dumps(graph, ensure_ascii=True)) > 1024**2:
            raise ValueError("Workflow JSON exceeds 1 MiB.")
        for identity, node in graph.items():
            if (
                not (1 <= len(identity) <= 100)
                or not isinstance(node.get("class_type"), str)
                or not isinstance(node.get("inputs"), dict)
            ):
                raise ValueError(
                    "Use ComfyUI's API-format graph with class_type and inputs."
                )
        return graph


class WorkflowView(WorkflowInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID


class StartRun(BaseModel):
    instance_id: UUID
    workflow_id: UUID


class ImageView(BaseModel):
    filename: str
    subfolder: str
    type: str


class RunView(StartRun):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    state: str
    prompt_id: str | None
    event: str | None
    event_count: int
    node: str | None
    progress_value: int | None
    progress_max: int | None
    artifacts: list[ImageView]
    error: str | None
    created_at: int
    updated_at: int


class RunTicket(BaseModel):
    ticket: str


def find_instance(db: Session, identity: UUID | str) -> ComfyInstance:
    instance = db.get(ComfyInstance, str(identity))
    if instance is None:
        raise ApiProblem(
            404, "comfy_instance_missing", "The ComfyUI instance does not exist."
        )
    return instance


def find_run(db: Session, identity: UUID) -> ComfyRun:
    run = db.get(ComfyRun, str(identity))
    if run is None:
        raise ApiProblem(404, "comfy_run_missing", "The workflow run does not exist.")
    return run


def visible_run(db: Session, identity: UUID, principal: Principal) -> ComfyRun:
    run = find_run(db, identity)
    if not principal.can(Capability.ADMIN) and not db.scalar(
        select(ComputeJob.id)
        .where(ComputeJob.comfy_run_id == run.id, ComputeJob.owner_id == principal.id)
        .limit(1)
    ):
        raise ApiProblem(404, "comfy_run_missing", "The workflow run does not exist.")
    return run


def snapshot(engine, identity: UUID, principal: Principal) -> RunView:
    with Session(engine) as db:
        return RunView.model_validate(visible_run(db, identity, principal))


@router.get("/instances", operation_id="listComfyInstances")
def instances(request: Request, _admin: Admin) -> list[InstanceView]:
    with Session(request.app.state.engine) as db:
        return [
            InstanceView.model_validate(row)
            for row in db.scalars(select(ComfyInstance).order_by(ComfyInstance.name))
        ]


@router.post(
    "/instances",
    operation_id="registerComfyInstance",
    status_code=201,
    dependencies=WRITE,
)
def add_instance(
    payload: InstanceInput, request: Request, admin: Admin
) -> InstanceView:
    base = allowed_base(request, payload.base_url)
    info = request.app.state.comfy.call(base, "/system_stats")
    if not isinstance(info, dict) or "system" not in info:
        raise ApiProblem(
            502,
            "comfy_response",
            "The selected address did not return ComfyUI system information.",
        )
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        instance = ComfyInstance(id=str(uuid4()), name=payload.name, base_url=base)
        db.add(instance)
        db.add(audit_event(admin.username, "ai.comfy.instance", instance.name))
        commit(db)
        return InstanceView.model_validate(instance)


@router.delete(
    "/instances/{identity}",
    operation_id="deleteComfyInstance",
    status_code=204,
    dependencies=WRITE,
)
def remove_instance(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        instance = find_instance(db, identity)
        if db.scalar(
            select(ComfyRun.id).where(ComfyRun.instance_id == instance.id).limit(1)
        ):
            raise ApiProblem(
                409,
                "comfy_in_use",
                "Instances referenced by saved workflow runs cannot be removed.",
            )
        db.add(audit_event(admin.username, "ai.comfy.instance.delete", instance.name))
        db.delete(instance)
        commit(db)
    return Response(status_code=204)


@router.get("/instances/{identity}/models", operation_id="listComfyModels")
def list_instance_models(
    identity: UUID,
    request: Request,
    _admin: Admin,
    folder: Annotated[str | None, Query(pattern=r"^[a-zA-Z0-9_-]{1,100}$")] = None,
) -> list[str]:
    with Session(request.app.state.engine) as db:
        base = find_instance(db, identity).base_url
    path = "/models" + (f"/{folder}" if folder else "")
    value = request.app.state.comfy.call(base, path)
    if not isinstance(value, list) or not all(
        isinstance(entry, str) for entry in value
    ):
        raise ApiProblem(502, "comfy_response", "ComfyUI did not return a model list.")
    return value[:2000]


class WorkflowSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str


@router.get("/workflow-options", operation_id="listComfyWorkflowOptions")
def workflow_options(
    request: Request, _principal: ComputeAccess
) -> list[WorkflowSummary]:
    with Session(request.app.state.engine) as db:
        return [
            WorkflowSummary(id=identity, name=name)
            for identity, name in db.execute(
                select(ComfyWorkflow.id, ComfyWorkflow.name).order_by(
                    ComfyWorkflow.name
                )
            )
        ]


@router.get("/workflows", operation_id="listComfyWorkflows")
def workflows(request: Request, _admin: Admin) -> list[WorkflowView]:
    with Session(request.app.state.engine) as db:
        return [
            WorkflowView.model_validate(row)
            for row in db.scalars(select(ComfyWorkflow).order_by(ComfyWorkflow.name))
        ]


@router.post(
    "/workflows", operation_id="saveComfyWorkflow", status_code=201, dependencies=WRITE
)
def save_workflow(
    payload: WorkflowInput, request: Request, admin: Admin
) -> WorkflowView:
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = ComfyWorkflow(id=str(uuid4()), name=payload.name, graph=payload.graph)
        db.add(row)
        db.add(audit_event(admin.username, "ai.comfy.workflow", row.name))
        commit(db)
        return WorkflowView.model_validate(row)


@router.delete(
    "/workflows/{identity}",
    operation_id="deleteComfyWorkflow",
    status_code=204,
    dependencies=WRITE,
)
def remove_workflow(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        workflow = db.get(ComfyWorkflow, str(identity))
        if workflow is None:
            raise ApiProblem(
                404, "comfy_workflow_missing", "The workflow does not exist."
            )
        if db.scalar(
            select(ComfyRun.id).where(ComfyRun.workflow_id == workflow.id).limit(1)
        ):
            raise ApiProblem(
                409,
                "comfy_in_use",
                "Workflows referenced by saved runs cannot be removed.",
            )
        db.add(audit_event(admin.username, "ai.comfy.workflow.delete", workflow.name))
        db.delete(workflow)
        commit(db)
    return Response(status_code=204)


@router.get("/runs", operation_id="listComfyRuns")
def runs(request: Request, _admin: Admin) -> list[RunView]:
    with Session(request.app.state.engine) as db:
        return [
            RunView.model_validate(row)
            for row in db.scalars(
                select(ComfyRun)
                .order_by(ComfyRun.created_at.desc(), ComfyRun.id.desc())
                .limit(100)
            )
        ]


@router.get("/runs/{identity}", operation_id="getComfyRun")
def get_run(identity: UUID, request: Request, principal: ComputeAccess) -> RunView:
    return snapshot(request.app.state.engine, identity, principal)


@router.post("/runs", operation_id="startComfyRun", status_code=202, dependencies=WRITE)
def start_run(payload: StartRun, request: Request, admin: Admin) -> RunView:
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        instance = find_instance(db, payload.instance_id)
        request.app.state.comfy.ensure(instance.base_url)
        if request.app.state.compute.dedicate_comfy(instance.base_url):
            raise ApiProblem(
                409,
                "compute_executor_dedicated",
                "Submit this instance through the compute scheduler.",
            )
        workflow = db.get(ComfyWorkflow, str(payload.workflow_id))
        if not workflow:
            raise ApiProblem(
                404, "comfy_workflow_missing", "The workflow does not exist."
            )
        now = int(time())
        row = ComfyRun(
            id=str(uuid4()),
            instance_id=instance.id,
            workflow_id=workflow.id,
            state="queued",
            event_count=0,
            artifacts=[],
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.add(audit_event(admin.username, "ai.comfy.run", workflow.name))
        commit(db)
    request.app.state.comfy_worker.wake.set()
    return RunView.model_validate(row)


@router.post(
    "/runs/{identity}/cancel", operation_id="cancelComfyRun", dependencies=WRITE
)
def cancel_run(identity: UUID, request: Request, admin: Admin) -> RunView:
    with Session(request.app.state.engine) as db:
        row = find_run(db, identity)
        base = find_instance(db, row.instance_id).base_url
        state, prompt = row.state, row.prompt_id
    if state == "queued":
        expected = ("queued",)
    elif state == "submitted" and prompt:
        request.app.state.comfy.cancel_queued(base, prompt)
        expected = ("submitted",)
    else:
        raise ApiProblem(
            409, "comfy_not_queued", "Only queued runs can be canceled safely."
        )
    if not request.app.state.comfy_worker.save(
        str(identity), expected=expected, state="canceled"
    ):
        raise ApiProblem(
            409, "comfy_not_queued", "The run started before it could be canceled."
        )
    with Session(request.app.state.engine) as db:
        db.add(audit_event(admin.username, "ai.comfy.cancel", str(identity)))
        commit(db)
    return snapshot(request.app.state.engine, identity, admin)


@router.get("/runs/{identity}/results/{index}", operation_id="getComfyImage")
def get_image(
    identity: UUID, index: int, request: Request, principal: ComputeAccess
) -> Response:
    with Session(request.app.state.engine) as db:
        row = visible_run(db, identity, principal)
        if not 0 <= index < len(row.artifacts):
            raise ApiProblem(
                404, "comfy_image_missing", "The result image does not exist."
            )
        entry = row.artifacts[index]
        base = find_instance(db, row.instance_id).base_url
    data, mime_type = request.app.state.comfy.image(base, entry)
    return Response(
        data,
        media_type=mime_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline; filename*=UTF-8''"
            + quote(entry["filename"], safe=""),
        },
    )


def sign_ticket(key: bytes, identity: UUID, token_hash: str, expires: int) -> str:
    data = f"{identity}:{token_hash}:{expires}".encode()
    return hmac.digest(key, data, "sha256").hex()


@router.post(
    "/runs/{identity}/ticket", operation_id="createComfyEventTicket", dependencies=WRITE
)
def issue_ticket(
    identity: UUID, request: Request, principal: ComputeAccess
) -> RunTicket:
    snapshot(request.app.state.engine, identity, principal)
    expires = int(time()) + 30
    digest = sign_ticket(
        request.app.state.ai_event_key, identity, principal.token_hash, expires
    )
    return RunTicket(ticket=f"{expires}.{digest}")


@router.websocket("/runs/{identity}/events")
async def events(identity: UUID, socket: WebSocket):
    try:
        principal = await run_in_threadpool(session_principal, socket)
        if not principal.can(Capability.COMPUTE):
            raise ApiProblem(403, "permission_denied", "Compute access is required.")
        socket.app.state.account_limiter.reserve(str(principal.id))
        await run_in_threadpool(snapshot, socket.app.state.engine, identity, principal)
    except ApiProblem:
        await socket.close(code=1008)
        return
    await socket.accept()
    try:
        supplied = await asyncio.wait_for(socket.receive_text(), timeout=5)
        expiry, separator, signature = supplied.partition(".")
        if (
            len(supplied) > 80
            or not separator
            or not expiry.isdecimal()
            or not int(time()) <= int(expiry) <= int(time()) + 30
        ):
            await socket.close(code=1008)
            return
        expected = sign_ticket(
            socket.app.state.ai_event_key, identity, principal.token_hash, int(expiry)
        )
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            await socket.close(code=1008)
            return
        last = None
        for iteration in range(3600):
            if iteration % 12 == 0:
                principal = await run_in_threadpool(session_principal, socket)
                if not principal.can(Capability.COMPUTE):
                    await socket.close(code=1008)
                    return
            row = await run_in_threadpool(
                snapshot, socket.app.state.engine, identity, principal
            )
            value = row.model_dump(mode="json")
            if last != value:
                await socket.send_json(value)
                last = value
            if row.state not in ACTIVE:
                break
            await asyncio.sleep(0.25)
        await socket.close()
    except (ApiProblem, TimeoutError):
        await socket.close(code=1008)
    except WebSocketDisconnect:
        return
