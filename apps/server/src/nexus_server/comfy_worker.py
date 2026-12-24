import logging
from threading import Event, Thread
from time import monotonic, time

from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from websockets.exceptions import ConnectionClosed, WebSocketException

from nexus_server.adapters.comfyui import (
    ComfyUI,
    apply_workflow_parameters,
    history_images,
    progress_event,
)
from nexus_server.db import ComfyInstance, ComfyRun, ComfyWorkflow
from nexus_server.problem import ApiProblem

logger = logging.getLogger(__name__)
ACTIVE = ("queued", "submitting", "submitted", "running")


class ComfyWorker:
    def __init__(self, engine: Engine, adapter: ComfyUI):
        self.engine = engine
        self.adapter = adapter
        self.closing = Event()
        self.wake = Event()
        self.thread = Thread(target=self.loop, name="nexus-comfy", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.closing.set()
        self.wake.set()
        self.thread.join(timeout=7)

    def loop(self) -> None:
        while not self.closing.is_set():
            try:
                with Session(self.engine) as db:
                    picked = db.execute(
                        select(
                            ComfyRun,
                            ComfyInstance.base_url,
                            ComfyWorkflow.graph,
                            ComfyWorkflow.parameter_schema,
                        )
                        .join(ComfyInstance, ComfyInstance.id == ComfyRun.instance_id)
                        .join(ComfyWorkflow, ComfyWorkflow.id == ComfyRun.workflow_id)
                        .where(ComfyRun.state.in_(ACTIVE))
                        .order_by(
                            (ComfyRun.state == "queued"),
                            ComfyRun.created_at,
                            ComfyRun.id,
                        )
                        .limit(1)
                    ).first()
                if picked:
                    self.run(*picked)
                    continue
            except SQLAlchemyError:
                logger.warning(
                    "ComfyUI worker will retry the local database operation."
                )
            self.wake.wait(timeout=1)
            self.wake.clear()

    def save(self, identity: str, *, expected=ACTIVE, **fields) -> bool:
        with Session(self.engine) as db:
            changed = db.scalar(
                update(ComfyRun)
                .where(ComfyRun.id == identity, ComfyRun.state.in_(expected))
                .values(updated_at=int(time()), **fields)
                .returning(ComfyRun.id)
            )
            db.commit()
            return changed is not None

    def active(self, identity: str) -> bool:
        with Session(self.engine) as db:
            return (
                db.scalar(select(ComfyRun.state).where(ComfyRun.id == identity))
                in ACTIVE
            )

    def run(
        self,
        job: ComfyRun,
        base: str,
        graph: dict,
        parameter_schema: list[dict] | None = None,
    ) -> None:
        prompt = job.prompt_id
        if job.state == "submitting" and not prompt:
            self.save(
                job.id,
                state="failed",
                error="The previous submission was interrupted before ComfyUI confirmed its identifier.",
            )
            return
        try:
            self.adapter.ensure(base)
            effective_graph, _ = apply_workflow_parameters(
                graph, parameter_schema or [], job.parameters or {}
            )
            if job.state == "queued":
                with self.adapter.socket(base, job.id) as stream:
                    if not self.save(job.id, expected=("queued",), state="submitting"):
                        return
                    prompt = self.adapter.submit(base, effective_graph, job.id)
                    self.save(job.id, state="submitted", prompt_id=prompt)
                    self.monitor(job.id, base, prompt, stream)
            elif prompt:
                self.monitor(job.id, base, prompt)
        except (WebSocketException, OSError, TimeoutError) as error:
            if prompt:
                self.monitor(job.id, base, prompt)
            elif not self.closing.is_set():
                self.save(
                    job.id,
                    state="failed",
                    error=f"ComfyUI WebSocket could not be opened ({type(error).__name__}).",
                )
        except ApiProblem as error:
            if not self.closing.is_set():
                self.save(job.id, state="failed", error=error.message)

    def monitor(self, identity: str, base: str, prompt: str, stream=None) -> None:
        deadline = monotonic() + 15 * 60
        next_history = monotonic() + (1 if stream is not None else 0)
        while not self.closing.is_set() and self.active(identity):
            if stream is not None:
                try:
                    packet = progress_event(stream.recv(timeout=0.75), prompt)
                except TimeoutError:
                    packet = None
                except ConnectionClosed:
                    stream = None
                    packet = None
                if packet:
                    self.save(
                        identity,
                        state="running",
                        event_count=ComfyRun.event_count + 1,
                        **packet,
                    )
                    if packet["event"] in (
                        "execution_success",
                        "execution_error",
                        "execution_interrupted",
                    ):
                        next_history = 0
                    # Drain actual node messages before letting history finalize a very short workflow.
                    if packet["event"] not in (
                        "execution_success",
                        "execution_error",
                        "execution_interrupted",
                    ):
                        continue
            if monotonic() >= next_history:
                try:
                    history = self.adapter.history(base, prompt)
                except ApiProblem:
                    history = None
                if history:
                    status = history.get("status") or {}
                    if status.get("status_str") == "error":
                        self.save(
                            identity,
                            state="failed",
                            error="ComfyUI reported a workflow execution error. Open the native queue to inspect the failed node.",
                        )
                        return
                    if (
                        status.get("status_str") == "success"
                        or status.get("completed") is True
                    ):
                        self.save(
                            identity,
                            state="succeeded",
                            artifacts=history_images(history),
                        )
                        return
                next_history = monotonic() + 1.5
            if monotonic() >= deadline:
                self.save(
                    identity,
                    state="failed",
                    error="ComfyUI did not publish a terminal result within 15 minutes.",
                )
                return
            if stream is None:
                self.closing.wait(0.75)
