from time import time
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.access import Capability
from nexus_server.auth import AUTH_ERRORS, ComputeAccess, require_write_header
from nexus_server.compute_policy import (
    ComputeKind,
    EngineID,
    JobInput,
    Mode,
    ModelBinding,
    Priority,
)
from nexus_server.compute_scheduler import device_online
from nexus_server.db import ComputeJob, ComputeModel, GpuDevice, RemoteNode
from nexus_server.node_protocol import GpuMetrics
from nexus_server.problem import ApiProblem

router = APIRouter(prefix="/api/v1/gpu", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]


class DeviceView(BaseModel):
    node_id: str
    node_name: str
    online: bool
    maintenance: bool = False
    maintenance_reason: str | None = None
    metrics: GpuMetrics
    available_system_mib: int | None = None


class ExecutorView(BaseModel):
    id: EngineID
    kind: str
    compute: Mode
    node_id: str | None
    device_id: str | None
    cpu_memory_mib: int | None
    maintenance: bool = False
    models: list[ModelBinding]


class ComputeView(BaseModel):
    executors: list[ExecutorView]
    devices: list[DeviceView]


class ComputeModelView(BaseModel):
    name: str
    state: str
    owned: bool
    last_used_at: int | None


class JobView(BaseModel):
    id: UUID
    task_type: ComputeKind
    compute: Mode
    priority: Priority
    estimated_memory_mib: int
    preferred_node: str | None
    model: str | None
    workflow_id: UUID | None
    state: str
    executor_id: str | None
    device: str | None
    comfy_run_id: UUID | None
    held: bool
    message: str | None
    created_at: int
    updated_at: int


class JobDetail(JobView):
    result: dict | None


def job_view(job, detail=False):
    fields = {
        name: job.spec[name]
        for name in (
            "compute",
            "priority",
            "estimated_memory_mib",
            "preferred_node",
            "model",
            "workflow_id",
        )
    }
    fields.update(
        {
            name: getattr(job, name)
            for name in (
                "id",
                "task_type",
                "state",
                "executor_id",
                "device",
                "comfy_run_id",
                "message",
                "created_at",
                "updated_at",
            )
        }
    )
    fields["held"] = job.executor_lock is not None
    if detail:
        return JobDetail(**fields, result=job.result)
    return JobView(**fields)


@router.get("", operation_id="getComputeResources")
def resources(request: Request, _principal: ComputeAccess) -> ComputeView:
    manager = request.app.state.compute
    with Session(manager.engine) as db:
        now = int(time())
        rows = db.execute(
            select(GpuDevice, RemoteNode)
            .join(RemoteNode, RemoteNode.id == GpuDevice.node_id)
            .order_by(RemoteNode.name, GpuDevice.identity)
            .limit(200)
        )
        devices = []
        for gpu, node in rows:
            available = (node.report or {}).get("resources", {}).get("memory_available")
            devices.append(
                DeviceView(
                    node_id=node.id,
                    node_name=node.name,
                    online=device_online(node, gpu, now),
                    maintenance=node.maintenance_at is not None,
                    maintenance_reason=node.maintenance_reason,
                    metrics=GpuMetrics.model_validate(gpu.metrics),
                    available_system_mib=available // 1024**2
                    if available is not None
                    and gpu.metrics.get("memory_kind") == "unified"
                    else None,
                )
            )
        executor_node_ids = {
            row.node_id for row in manager.executors.values() if row.node_id
        }
        maintenance_nodes = (
            set(
                db.scalars(
                    select(RemoteNode.id).where(
                        RemoteNode.id.in_(executor_node_ids),
                        RemoteNode.maintenance_at.is_not(None),
                    )
                )
            )
            if executor_node_ids
            else set()
        )
    return ComputeView(
        executors=[
            ExecutorView.model_validate(row, from_attributes=True).model_copy(
                update={"maintenance": row.node_id in maintenance_nodes}
            )
            for row in manager.executors.values()
        ],
        devices=devices,
    )


@router.get("/jobs", operation_id="listComputeJobs")
def jobs(request: Request, principal: ComputeAccess) -> list[JobView]:
    with Session(request.app.state.compute.engine) as db:
        statement = select(ComputeJob)
        if not principal.can(Capability.ADMIN):
            statement = statement.where(ComputeJob.owner_id == principal.id)
        latest = db.scalars(
            statement.order_by(
                ComputeJob.created_at.desc(), ComputeJob.id.desc()
            ).limit(100)
        )
        return [job_view(row) for row in latest]


@router.get("/jobs/{identity}", operation_id="getComputeJob")
def get_job(identity: UUID, request: Request, principal: ComputeAccess) -> JobDetail:
    with Session(request.app.state.compute.engine) as db:
        row = db.get(ComputeJob, str(identity))
        if not row or (
            not principal.can(Capability.ADMIN) and row.owner_id != principal.id
        ):
            raise ApiProblem(
                404, "compute_job_missing", "The compute task does not exist."
            )
        return job_view(row, detail=True)


@router.post(
    "/jobs", operation_id="submitComputeJob", status_code=202, dependencies=WRITE
)
def submit(payload: JobInput, request: Request, principal: ComputeAccess) -> JobView:
    if not principal.can(Capability.ADMIN) and (
        payload.task_type in ("model_load", "model_unload")
        or payload.priority == "high"
    ):
        raise ApiProblem(
            403,
            "permission_denied",
            "Only administrators can manage model residency or use high priority.",
        )
    return job_view(
        request.app.state.compute.submit(
            payload, principal.username, owner_id=principal.id
        )
    )


@router.post(
    "/jobs/{identity}/cancel", operation_id="cancelComputeJob", dependencies=WRITE
)
def cancel(identity: UUID, request: Request, principal: ComputeAccess) -> JobView:
    owner_id = None if principal.can(Capability.ADMIN) else principal.id
    return job_view(
        request.app.state.compute.cancel(
            str(identity), principal.username, owner_id=owner_id
        )
    )


@router.get("/executors/{identity}/models", operation_id="listComputeModels")
async def models(
    identity: EngineID, request: Request, _principal: ComputeAccess
) -> list[ComputeModelView]:
    manager = request.app.state.compute
    executor = manager.executors.get(identity)
    router = manager.routers.get(identity)
    if not executor or not router:
        raise ApiProblem(
            404, "compute_executor_missing", "This model executor is not configured."
        )
    states = await router.model_states()
    with Session(manager.engine) as db:
        records = {
            row.name: row
            for row in db.scalars(
                select(ComputeModel).where(ComputeModel.executor_id == identity)
            )
        }
        return [
            ComputeModelView(
                name=model.name,
                state=states.get(model.name) or "unavailable",
                owned=bool(
                    records.get(model.name)
                    and records[model.name].owned
                    and states.get(model.name) != "unloaded"
                ),
                last_used_at=records[model.name].last_used_at
                if model.name in records
                else None,
            )
            for model in executor.models
        ]
