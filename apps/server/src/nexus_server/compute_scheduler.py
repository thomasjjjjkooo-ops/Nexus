import asyncio
import logging
from contextlib import suppress
from time import monotonic, time, time_ns
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nexus_server.adapters.llama_router import LlamaRouter
from nexus_server.adapters.lmstudio import LmStudioRouter
from nexus_server.adapters.ollama import OllamaRouter
from nexus_server.applications import audit_event
from nexus_server.comfy_worker import ACTIVE as COMFY_ACTIVE
from nexus_server.compute_policy import (
    ACTIVE,
    GPU_FRESHNESS,
    MIB,
    PRIORITIES,
    TERMINAL,
    JobInput,
    compatible,
    read_executors,
)
from nexus_server.db import (
    ComfyInstance,
    ComfyRun,
    ComfyWorkflow,
    ComputeJob,
    ComputeModel,
    GpuDevice,
    RemoteNode,
)
from nexus_server.node_protocol import OFFLINE_SECONDS
from nexus_server.problem import ApiProblem

logger = logging.getLogger(__name__)


def milliseconds():
    return time_ns() // 1_000_000


def online(node, now):
    return bool(
        node
        and node.revoked_at is None
        and node.last_seen is not None
        and now - node.last_seen < OFFLINE_SECONDS
    )


def device_online(node, device, now):
    if not online(node, now) or not node.report or not device:
        return False
    return (
        any(
            item["id"] == device.identity and item["sampled_at"] == device.sampled_at
            for item in node.report.get("gpus", ())
        )
        and 0 <= now - device.sampled_at <= GPU_FRESHNESS
    )


def empty_job(spec):
    now = milliseconds()
    return ComputeJob(
        id=str(uuid4()),
        task_type=spec.task_type,
        priority=PRIORITIES[spec.priority],
        state="queued",
        spec=spec.model_dump(mode="json"),
        created_at=now,
        updated_at=now,
    )


class ComputeScheduler:
    def __init__(self, engine, comfy, comfy_worker, http):
        self.engine = engine
        self.comfy = comfy
        self.comfy_worker = comfy_worker
        self.executors, keys = read_executors()
        self.routers = {
            entry.id: (
                LmStudioRouter(
                    http,
                    entry.url,
                    keys[entry.id].get_secret_value() if entry.id in keys else None,
                )
                if entry.kind == "lmstudio"
                else OllamaRouter(
                    http,
                    entry.url,
                    keys[entry.id].get_secret_value() if entry.id in keys else None,
                )
                if entry.kind == "ollama"
                else LlamaRouter(
                    http,
                    entry.url,
                    keys[entry.id].get_secret_value() if entry.id in keys else None,
                )
            )
            for entry in self.executors.values()
            if entry.kind in ("llama", "lmstudio", "ollama")
        }
        self.tasks = {}
        self.canceled = {}
        self.control = None
        self.stopping = False
        self.last_maintenance = 0.0

    def dedicate_comfy(self, base):
        return any(
            entry.kind == "comfy" and entry.url == base
            for entry in self.executors.values()
        )

    def node_executor_ids(self, node_id: str) -> list[str]:
        return [
            entry.id for entry in self.executors.values() if entry.node_id == node_id
        ]

    def node_drain_counts(self, db, node_id: str) -> tuple[int, int]:
        executor_ids = self.node_executor_ids(node_id)
        if not executor_ids:
            return 0, 0
        active_jobs = db.scalars(
            select(ComputeJob.id).where(
                (
                    ComputeJob.state.in_(ACTIVE)
                    & ComputeJob.executor_id.in_(executor_ids)
                )
                | ComputeJob.executor_lock.in_(executor_ids)
            )
        ).all()
        loaded_models = db.scalars(
            select(ComputeModel.name).where(
                ComputeModel.executor_id.in_(executor_ids),
                ComputeModel.owned.is_(True),
                ComputeModel.observed_state != "unloaded",
            )
        ).all()
        return len(active_jobs), len(loaded_models)

    def drain_node(
        self,
        db,
        node_id: str,
        actor: str,
        *,
        cancel_running: bool = False,
        unload_models: bool = False,
    ) -> tuple[int, int]:
        executor_ids = self.node_executor_ids(node_id)
        if not executor_ids:
            return 0, 0
        now_ms = milliseconds()
        # Immediately release reserved non-unload jobs back to the queue.
        reserved = db.scalars(
            select(ComputeJob).where(
                ComputeJob.executor_id.in_(executor_ids),
                ComputeJob.state == "reserved",
                ComputeJob.task_type != "model_unload",
            )
        ).all()
        for job in reserved:
            job.state = "queued"
            job.message = "node_maintenance"
            job.executor_lock = None
            job.device_lock = None
            job.updated_at = now_ms

        canceled_jobs = 0
        if cancel_running:
            running = db.scalars(
                select(ComputeJob).where(
                    ComputeJob.executor_id.in_(executor_ids),
                    ComputeJob.state == "running",
                    ComputeJob.task_type != "model_unload",
                )
            ).all()
            for job in running:
                job.state = "canceling"
                job.message = None
                job.updated_at = now_ms
                db.add(audit_event(actor, "compute.cancel", job.id))
                canceled_jobs += 1

        queued_unloads = 0
        if unload_models:
            pending_unloads = db.scalars(
                select(ComputeJob).where(
                    ComputeJob.task_type == "model_unload",
                    ComputeJob.state.in_(("queued", *ACTIVE)),
                )
            ).all()
            existing_unloads = {
                (job.spec.get("executor"), job.spec.get("model"))
                for job in pending_unloads
            }
            for row in db.scalars(
                select(ComputeModel).where(
                    ComputeModel.executor_id.in_(executor_ids),
                    ComputeModel.owned.is_(True),
                    ComputeModel.observed_state != "unloaded",
                )
            ).all():
                executor = self.executors.get(row.executor_id)
                if not executor or executor.kind not in ("llama", "lmstudio", "ollama"):
                    continue
                if not any(item.name == row.name for item in executor.models):
                    continue
                if (executor.id, row.name) in existing_unloads:
                    continue
                spec = JobInput(
                    task_type="model_unload",
                    model=row.name,
                    executor=executor.id,
                    compute=executor.compute,
                    priority="high",
                )
                job = empty_job(spec)
                db.add(job)
                db.add(audit_event(actor, "compute.submit", job.id))
                existing_unloads.add((executor.id, row.name))
                queued_unloads += 1

        return canceled_jobs, queued_unloads

    def available(self, db, executor, spec, now):
        node = db.get(RemoteNode, executor.node_id) if executor.node_id else None
        if executor.node_id and not online(node, now):
            return "node_offline"
        if (
            executor.node_id
            and node is not None
            and node.maintenance_at is not None
            and spec.task_type != "model_unload"
        ):
            return "node_maintenance"
        if executor.compute == "cpu":
            capacity = executor.cpu_memory_mib
        else:
            device = db.get(GpuDevice, (executor.node_id, executor.device_id))
            if (
                node is None
                or device is None
                or not device_online(node, device, now)
                or device.metrics["backend"] != executor.compute
            ):
                return "gpu_unavailable"
            if executor.compute == "cuda":
                capacity = device.metrics.get("free_mib")
            else:
                available = (node.report.get("resources") or {}).get("memory_available")
                capacity = None if available is None else available / MIB
        if spec.task_type != "model_unload" and (
            capacity is None or capacity < spec.estimated_memory_mib
        ):
            return "insufficient_memory"
        if executor.kind == "comfy":
            instance = db.scalar(
                select(ComfyInstance).where(ComfyInstance.base_url == executor.url)
            )
            if not instance or executor.url not in self.comfy.allowed:
                return "backend_unconfigured"
            if db.scalar(
                select(ComfyRun.id)
                .where(
                    ComfyRun.instance_id == instance.id,
                    ComfyRun.state.in_(COMFY_ACTIVE),
                )
                .limit(1)
            ):
                return "resource_busy"
        return None

    def reserve(self, db, job, spec, peers=()):
        now = int(time())
        reason = "no_matching_executor"
        for executor in self.executors.values():
            if not compatible(spec, executor):
                continue
            blocked = self.available(db, executor, spec, now)
            if blocked:
                reason = blocked
                continue
            if any(
                compatible(peer, executor)
                and not self.available(db, executor, peer, now)
                for peer in peers
            ):
                reason = "resource_busy"
                continue
            busy = db.scalar(
                select(ComputeJob.id)
                .where(
                    (ComputeJob.executor_lock == executor.id)
                    | (ComputeJob.device_lock == executor.resource_key)
                )
                .limit(1)
            )
            if busy:
                reason = "resource_busy"
                continue
            try:
                with db.begin_nested():
                    claimed = db.scalar(
                        update(ComputeJob)
                        .where(ComputeJob.id == job.id, ComputeJob.state == "queued")
                        .values(
                            state="reserved",
                            executor_id=executor.id,
                            executor_lock=executor.id,
                            device=executor.resource_key,
                            device_lock=executor.resource_key,
                            message=None,
                            updated_at=milliseconds(),
                        )
                        .returning(ComputeJob.id)
                    )
                    if claimed is None:
                        return False
            except IntegrityError:
                reason = "resource_busy"
                continue
            return True
        job.message = reason
        return False

    def submit(self, spec, actor, *, owner_id=None):
        if not self.executors:
            raise ApiProblem(
                503, "compute_disabled", "Configure at least one compute executor."
            )
        if not any(compatible(spec, item) for item in self.executors.values()):
            raise ApiProblem(
                422,
                "compute_executor_missing",
                "No configured executor supports this workload, model and placement.",
            )
        with Session(self.engine, expire_on_commit=False) as db:
            if (
                spec.workflow_id
                and db.get(ComfyWorkflow, str(spec.workflow_id)) is None
            ):
                raise ApiProblem(
                    404, "comfy_workflow_missing", "The workflow does not exist."
                )
            if spec.task_type == "model_unload":
                model = db.get(ComputeModel, (spec.executor, spec.model))
                if not model or not model.owned:
                    raise ApiProblem(
                        409,
                        "compute_model_unmanaged",
                        "This model was not loaded by the scheduler.",
                    )
            job = empty_job(spec)
            job.owner_id = owner_id
            db.add(job)
            if not spec.allow_queue and not self.reserve_now(db, job, spec):
                raise ApiProblem(
                    409,
                    "compute_queue_required",
                    "No compatible resource is immediately available.",
                )
            db.add(audit_event(actor, "compute.submit", job.id))
            db.commit()
            return job

    def reserve_now(self, db, job, spec):
        db.flush()
        # A no-wait request cannot jump ahead of an already queued peer.
        peers = db.scalars(
            select(ComputeJob.spec)
            .where(
                ComputeJob.state == "queued",
                ComputeJob.id != job.id,
                ComputeJob.priority >= job.priority,
            )
            .limit(160)
        ).all()
        return self.reserve(
            db, job, spec, [JobInput.model_validate(peer) for peer in peers]
        )

    def cancel(self, identity, actor, *, owner_id=None):
        with Session(self.engine, expire_on_commit=False) as db:
            db.execute(
                update(ComputeJob)
                .where(ComputeJob.id == identity)
                .values(updated_at=ComputeJob.updated_at)
            )
            job = db.get(ComputeJob, identity)
            if not job or (owner_id is not None and job.owner_id != owner_id):
                raise ApiProblem(
                    404, "compute_job_missing", "The compute task does not exist."
                )
            if job.state in TERMINAL:
                raise ApiProblem(
                    409, "compute_job_finished", "This task is already terminal."
                )
            if job.state in ("queued", "reserved"):
                self.finish(job, "canceled")
            else:
                job.state = "canceling"
                job.message = None
                job.updated_at = milliseconds()
            db.add(audit_event(actor, "compute.cancel", identity))
            db.commit()
            return job

    def finish(self, job, state, message=None, *, result=None, quarantine=False):
        job.state = state
        job.message = message
        job.result = result
        job.updated_at = milliseconds()
        if not quarantine:
            job.executor_lock = None
            job.device_lock = None

    def finalize(self, identity, state, message=None, *, result=None, quarantine=False):
        with Session(self.engine) as db:
            db.execute(
                update(ComputeJob)
                .where(ComputeJob.id == identity)
                .values(updated_at=ComputeJob.updated_at)
            )
            job = db.get(ComputeJob, identity)
            if job and job.state in ACTIVE:
                self.finish(job, state, message, result=result, quarantine=quarantine)
                db.add(audit_event("scheduler", "compute.finish", job.id, state))
                db.commit()

    def init_running(self):
        with Session(self.engine) as db:
            for job in db.scalars(
                select(ComputeJob).where(
                    ComputeJob.state.in_(("running", "canceling")),
                    ComputeJob.comfy_run_id.is_(None),
                )
            ):
                self.finish(job, "interrupted", "scheduler_restarted", quarantine=True)
            db.commit()

    def queue_tick(self):
        with Session(self.engine, expire_on_commit=False) as db:
            queued = db.scalars(
                select(ComputeJob)
                .where(ComputeJob.state == "queued")
                .order_by(
                    ComputeJob.priority.desc(), ComputeJob.created_at, ComputeJob.id
                )
                .limit(160)
            ).all()
            for job in queued:
                self.reserve(db, job, JobInput.model_validate(job.spec))
            db.commit()
        with Session(self.engine, expire_on_commit=False) as db:
            reserved = db.scalars(
                select(ComputeJob).where(ComputeJob.state == "reserved")
            ).all()
            launches = []
            for job in reserved:
                executor = self.executors.get(job.executor_id)
                spec = JobInput.model_validate(job.spec)
                if not executor:
                    db.execute(
                        update(ComputeJob)
                        .where(ComputeJob.id == job.id, ComputeJob.state == "reserved")
                        .values(
                            state="failed",
                            message="backend_unconfigured",
                            executor_lock=None,
                            device_lock=None,
                            updated_at=milliseconds(),
                        )
                    )
                    continue
                blocked = self.available(db, executor, spec, int(time()))
                if blocked:
                    db.execute(
                        update(ComputeJob)
                        .where(ComputeJob.id == job.id, ComputeJob.state == "reserved")
                        .values(
                            state="queued",
                            message=blocked,
                            executor_lock=None,
                            device_lock=None,
                        )
                    )
                    continue
                claim = db.scalar(
                    update(ComputeJob)
                    .where(ComputeJob.id == job.id, ComputeJob.state == "reserved")
                    .values(state="running", updated_at=milliseconds())
                    .returning(ComputeJob.id)
                )
                if claim is None:
                    continue
                if executor.kind == "comfy":
                    self.dispatch_workflow(db, job, executor, spec)
                else:
                    launches.append((job.id, executor, spec))
            db.commit()
            return launches

    def dispatch_workflow(self, db, job, executor, spec):
        # The request and its ComfyUI link commit together. Recovery observes that run.
        instance = db.scalar(
            select(ComfyInstance).where(ComfyInstance.base_url == executor.url)
        )
        if not instance or not db.get(ComfyWorkflow, str(spec.workflow_id)):
            self.finish(job, "failed", "backend_unconfigured")
            return
        now = int(time())
        run = ComfyRun(
            id=str(uuid4()),
            instance_id=instance.id,
            workflow_id=str(spec.workflow_id),
            state="queued",
            event_count=0,
            artifacts=[],
            created_at=now,
            updated_at=now,
        )
        db.add(run)
        db.flush()
        job.comfy_run_id = run.id
        self.comfy_worker.wake.set()

    def model_state(self, executor, model, *, owned=None, state):
        with Session(self.engine) as db:
            values = {"last_used_at": int(time()), "observed_state": state}
            if owned is not None:
                values["owned"] = owned
            changed = db.scalar(
                update(ComputeModel)
                .where(ComputeModel.executor_id == executor, ComputeModel.name == model)
                .values(**values)
                .returning(ComputeModel.executor_id)
            )
            if changed is None:
                values.setdefault("owned", False)
                db.add(ComputeModel(executor_id=executor, name=model, **values))
            db.commit()

    def owns_model(self, executor, model):
        with Session(self.engine) as db:
            row = db.get(ComputeModel, (executor, model))
            return bool(row and row.owned)

    async def execute(self, identity, executor, spec):
        router = self.routers[executor.id]
        try:
            if spec.task_type == "model_unload":
                if not await run_in_threadpool(
                    self.owns_model, executor.id, spec.model
                ):
                    raise ApiProblem(
                        409,
                        "compute_model_unmanaged",
                        "The model is outside scheduler ownership.",
                    )
                await router.unload(spec.model)
                await run_in_threadpool(
                    self.model_state,
                    executor.id,
                    spec.model,
                    owned=False,
                    state="unloaded",
                )
                result = {"model_state": "unloaded"}
            else:
                owned = await router.load(spec.model)
                await run_in_threadpool(
                    self.model_state,
                    executor.id,
                    spec.model,
                    owned=True if owned else None,
                    state="loaded",
                )
                result = (
                    {"model_state": "loaded"}
                    if spec.task_type == "model_load"
                    else await router.execute(spec)
                )
                if spec.task_type != "model_load":
                    await run_in_threadpool(
                        self.model_state, executor.id, spec.model, state="loaded"
                    )
        except asyncio.CancelledError:
            if not self.stopping:
                reason = self.canceled.get(identity)
                state = "canceled" if reason == "user_canceled" else "interrupted"
                await run_in_threadpool(
                    self.finalize, identity, state, reason, quarantine=True
                )
        except ApiProblem as error:
            uncertain = error.code in {
                "compute_backend_unreachable",
                "compute_model_timeout",
                "compute_backend_response",
            }
            await run_in_threadpool(
                self.finalize,
                identity,
                "interrupted" if uncertain else "failed",
                error.code,
                quarantine=uncertain,
            )
        except SQLAlchemyError:
            await run_in_threadpool(
                self.finalize,
                identity,
                "interrupted",
                "compute_persistence_failed",
                quarantine=True,
            )
        except (TypeError, AttributeError, KeyError):
            await run_in_threadpool(
                self.finalize,
                identity,
                "interrupted",
                "compute_backend_response",
                quarantine=True,
            )
        else:
            await run_in_threadpool(self.finalize, identity, "succeeded", result=result)

    def reconcile(self):
        now = int(time())
        interrupt = {}
        comfy_cancel = []
        held = []
        with Session(self.engine, expire_on_commit=False) as db:
            jobs = db.scalars(
                select(ComputeJob).where(
                    ComputeJob.executor_lock.is_not(None),
                    ComputeJob.state != "reserved",
                )
            ).all()
            for job in jobs:
                executor = self.executors.get(job.executor_id)
                if job.state in TERMINAL:
                    if executor and (
                        not executor.node_id
                        or online(db.get(RemoteNode, executor.node_id), now)
                    ):
                        held.append((job.id, executor, job.spec["model"]))
                    continue
                if job.comfy_run_id:
                    run = db.get(ComfyRun, job.comfy_run_id)
                    if run and run.state not in COMFY_ACTIVE:
                        if run.state == "succeeded":
                            self.finish(
                                job, "succeeded", result={"images": len(run.artifacts)}
                            )
                        elif (
                            run.state == "canceled"
                            or run.event == "execution_interrupted"
                        ):
                            self.finish(job, "canceled")
                        elif run.event == "execution_error":
                            self.finish(job, "failed", "workflow_failed")
                        else:
                            self.finish(
                                job,
                                "interrupted",
                                "workflow_unconfirmed",
                                quarantine=bool(run.prompt_id) or run.state == "failed",
                            )
                    elif (
                        run
                        and job.state == "canceling"
                        and job.message not in ("cancel_sent", "cancel_unavailable")
                    ):
                        comfy_cancel.append((job.id, run.id))
                elif job.state in ("running", "canceling"):
                    if job.state == "canceling":
                        interrupt[job.id] = "user_canceled"
                    elif executor is None or (
                        executor.node_id
                        and not online(db.get(RemoteNode, executor.node_id), now)
                    ):
                        interrupt[job.id] = "node_offline"
            db.commit()
        return interrupt, comfy_cancel, held

    def cancel_comfy(self, identity, run_id):
        with Session(self.engine) as db:
            run = db.get(ComfyRun, run_id)
            if run is None or run.state not in COMFY_ACTIVE:
                return
            if run.state == "queued":
                changed = db.scalar(
                    update(ComfyRun)
                    .where(ComfyRun.id == run.id, ComfyRun.state == "queued")
                    .values(state="canceled", updated_at=int(time()))
                    .returning(ComfyRun.id)
                )
                if changed is not None:
                    db.commit()
                    return
            if not run.prompt_id:
                return
            prompt = run.prompt_id
            base = db.get_one(ComfyInstance, run.instance_id).base_url
        try:
            result = self.comfy.call(base, f"/api/jobs/{prompt}/cancel", {})
        except ApiProblem as error:
            if error.code != "comfy_rejected":
                raise
            with Session(self.engine) as db:
                db.execute(
                    update(ComputeJob)
                    .where(ComputeJob.id == identity, ComputeJob.state == "canceling")
                    .values(message="cancel_unavailable")
                )
                db.commit()
            return
        if not isinstance(result, dict) or not result.get("cancelled"):
            return
        queue = self.comfy.call(base, "/queue")
        active = any(
            isinstance(row, list) and len(row) > 1 and row[1] == prompt
            for key in ("queue_running", "queue_pending")
            for row in queue.get(key, [])
        )
        if not active and self.comfy.history(base, prompt) is None:
            self.comfy_worker.save(run_id, state="canceled")
        with Session(self.engine) as db:
            db.execute(
                update(ComputeJob)
                .where(ComputeJob.id == identity, ComputeJob.state == "canceling")
                .values(message="cancel_sent")
            )
            db.commit()

    def release(self, identity):
        with Session(self.engine) as db:
            db.execute(
                update(ComputeJob)
                .where(
                    ComputeJob.id == identity,
                    ComputeJob.state.in_(TERMINAL),
                )
                .values(executor_lock=None, device_lock=None)
            )
            db.commit()

    def idle_models(self):
        now = int(time())
        with Session(self.engine) as db:
            pending = db.scalars(
                select(ComputeJob).where(
                    ComputeJob.state.in_(("queued", *ACTIVE))
                    | ComputeJob.executor_lock.is_not(None)
                )
            ).all()
            pending_specs = [
                (item, JobInput.model_validate(item.spec)) for item in pending
            ]
            blocked_resources: dict[str, list[tuple[ComputeJob, JobInput]]] = {}
            for item, spec in pending_specs:
                if item.state != "queued" or item.message != "insufficient_memory":
                    continue
                for candidate in self.executors.values():
                    if compatible(spec, candidate):
                        blocked_resources.setdefault(candidate.resource_key, []).append(
                            (item, spec)
                        )
            for row in db.scalars(
                select(ComputeModel).where(ComputeModel.owned.is_(True))
            ):
                if row.observed_state == "unloaded":
                    continue
                executor = self.executors.get(row.executor_id)
                if not executor or executor.kind not in ("llama", "lmstudio", "ollama"):
                    continue
                model = next(
                    (item for item in executor.models if item.name == row.name), None
                )
                if not model:
                    continue
                if any(
                    item.executor_lock == executor.id
                    or item.device_lock == executor.resource_key
                    or (
                        spec.task_type == "model_unload"
                        and spec.executor == executor.id
                        and spec.model == row.name
                    )
                    for item, spec in pending_specs
                ):
                    continue
                waiting_for_model = [
                    item.priority
                    for item, spec in pending_specs
                    if spec.model == row.name and compatible(spec, executor)
                ]
                timed_out = (
                    now - row.last_used_at >= model.idle_seconds
                    and not waiting_for_model
                )
                pressure_jobs = [
                    item.priority
                    for item, spec in blocked_resources.get(executor.resource_key, ())
                    if not (spec.model == row.name and compatible(spec, executor))
                ]
                pressure = bool(pressure_jobs) and (
                    not waiting_for_model or max(pressure_jobs) > max(waiting_for_model)
                )
                if not timed_out and not pressure:
                    continue
                spec = JobInput(
                    task_type="model_unload",
                    model=row.name,
                    executor=executor.id,
                    compute=executor.compute,
                    priority="high" if pressure else "normal",
                )
                job = empty_job(spec)
                db.add(job)
                pending_specs.append((job, spec))
            db.commit()

    async def maintenance(self, held):
        for identity, executor, model in held:
            try:
                if executor.kind == "comfy":
                    queue = await run_in_threadpool(
                        self.comfy.call, executor.url, "/queue"
                    )
                    idle = (
                        isinstance(queue, dict)
                        and queue.get("queue_running") == []
                        and queue.get("queue_pending") == []
                    )
                else:
                    idle = await self.routers[executor.id].idle(model)
                if idle:
                    await run_in_threadpool(self.release, identity)
            except ApiProblem:
                continue
        await run_in_threadpool(self.idle_models)

    async def loop(self):
        initialized = False
        while not self.stopping:
            try:
                if not initialized:
                    await run_in_threadpool(self.init_running)
                    initialized = True
                interrupt, comfy_cancel, held = await run_in_threadpool(self.reconcile)
                for identity, reason in interrupt.items():
                    if identity in self.tasks and identity not in self.canceled:
                        self.canceled[identity] = reason
                        self.tasks[identity].cancel()
                for identity, run in comfy_cancel:
                    with suppress(ApiProblem):
                        await run_in_threadpool(self.cancel_comfy, identity, run)
                for identity, task in list(self.tasks.items()):
                    if task.done():
                        with suppress(asyncio.CancelledError):
                            if task.exception():
                                await run_in_threadpool(
                                    self.finalize,
                                    identity,
                                    "interrupted",
                                    "compute_persistence_failed",
                                    quarantine=True,
                                )
                        del self.tasks[identity]
                        self.canceled.pop(identity, None)
                if monotonic() - self.last_maintenance > 3 and (
                    self.control is None or self.control.done()
                ):
                    if (
                        self.control
                        and not self.control.cancelled()
                        and self.control.exception()
                    ):
                        logger.warning("Compute model maintenance will retry.")
                    self.last_maintenance = monotonic()
                    self.control = asyncio.create_task(self.maintenance(held))
                for identity, executor, spec in await run_in_threadpool(
                    self.queue_tick
                ):
                    self.tasks[identity] = asyncio.create_task(
                        self.execute(identity, executor, spec)
                    )
            except (SQLAlchemyError, ApiProblem):
                logger.warning("Compute scheduler will retry a failed reconciliation.")
            await asyncio.sleep(0.35)

    async def close(self):
        self.stopping = True
        pending = [*self.tasks.values()]
        if self.control:
            pending.append(self.control)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
