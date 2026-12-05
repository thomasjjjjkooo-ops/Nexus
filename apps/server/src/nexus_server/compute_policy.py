import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, SecretStr, TypeAdapter, ValidationError, model_validator

from nexus_server.network import WebURL
from nexus_server.node_protocol import NodeID, WireModel

Mode = Literal["cuda", "metal", "cpu"]
ComputeKind = Literal[
    "llm_inference",
    "embeddings",
    "batch_processing",
    "image_generation",
    "lora_training",
    "model_load",
    "model_unload",
]
Priority = Literal["low", "normal", "high"]
EngineID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,59}$")]
DeviceID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,100}$")]
ModelName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,179}$")]
TextInput = Annotated[str, Field(min_length=1, max_length=8000)]
MODEL_TASKS = {"model_load", "model_unload"}
WORKFLOW_TASKS = {"image_generation", "lora_training"}
PRIORITIES = {"low": 0, "normal": 1, "high": 2}
GPU_FRESHNESS = 35
MIB = 1024**2
ACTIVE = ("reserved", "running", "canceling")
TERMINAL = ("succeeded", "failed", "canceled", "interrupted")


class ModelBinding(WireModel):
    name: ModelName
    purpose: Literal["chat", "embedding"] = "chat"
    idle_seconds: int = Field(default=300, ge=5, le=86400)


class Executor(WireModel):
    id: EngineID
    kind: Literal["llama", "lmstudio", "ollama", "comfy"]
    compute: Mode
    base_url: WebURL
    node_id: NodeID | None = None
    device_id: DeviceID | None = None
    cpu_memory_mib: int | None = Field(default=None, ge=1, le=2**20)
    models: list[ModelBinding] = Field(default_factory=list, max_length=32)
    api_key_file: str | None = Field(default=None, repr=False, exclude=True)

    @model_validator(mode="after")
    def check_binding(self):
        if self.compute == "cpu":
            if self.cpu_memory_mib is None or self.device_id:
                raise ValueError("CPU executors require a memory budget and no GPU ID.")
        elif not self.node_id or not self.device_id or self.cpu_memory_mib is not None:
            raise ValueError("CUDA and Metal executors require a node ID and a GPU ID.")
        if self.kind in ("llama", "lmstudio", "ollama") and not self.models:
            raise ValueError(
                "A model inference executor requires an explicit model allowlist."
            )
        if self.kind == "comfy" and (self.models or self.api_key_file):
            raise ValueError(
                "A ComfyUI executor uses its existing instance and workbench."
            )
        if len({model.name for model in self.models}) != len(self.models):
            raise ValueError("Model names must be unique per executor.")
        return self

    @property
    def url(self):
        return str(self.base_url).rstrip("/")

    @property
    def resource_key(self):
        if self.compute == "cuda":
            return f"cuda:{self.device_id}"
        return (
            f"{self.node_id}:{self.device_id}" if self.device_id else f"cpu:{self.id}"
        )


class JobInput(WireModel):
    task_type: ComputeKind
    compute: Mode
    priority: Priority = "normal"
    estimated_memory_mib: int = Field(default=0, ge=0, le=2**20)
    preferred_node: NodeID | None = None
    executor: EngineID | None = None
    allow_queue: bool = True
    model: ModelName | None = None
    inputs: list[TextInput] = Field(default_factory=list, max_length=8)
    max_tokens: int = Field(default=128, ge=1, le=1024)
    workflow_id: UUID | None = None

    @model_validator(mode="after")
    def check_task(self):
        if self.task_type in WORKFLOW_TASKS:
            if self.workflow_id is None or self.model is not None or self.inputs:
                raise ValueError("Workflow tasks require a saved ComfyUI workflow.")
        elif not self.model or self.workflow_id is not None:
            raise ValueError("Specify one explicitly registered executor model.")
        elif self.task_type in MODEL_TASKS:
            if not self.executor or self.inputs:
                raise ValueError("Model management requires an executor and no prompt.")
        elif not self.inputs or (
            self.task_type == "llm_inference" and len(self.inputs) != 1
        ):
            raise ValueError("Supply the required number of inputs.")
        if self.task_type != "model_unload" and self.estimated_memory_mib == 0:
            raise ValueError("Provide an estimated memory requirement in MiB.")
        return self


def compatible(spec: JobInput, executor: Executor):
    if spec.compute != executor.compute:
        return False
    if spec.executor and spec.executor != executor.id:
        return False
    if spec.preferred_node and spec.preferred_node != executor.node_id:
        return False
    if spec.task_type in WORKFLOW_TASKS:
        return executor.kind == "comfy"
    return any(
        configured.name == spec.model
        and (
            spec.task_type in MODEL_TASKS
            or (configured.purpose == "embedding") == (spec.task_type == "embeddings")
        )
        for configured in executor.models
    )


def read_executors():
    try:
        entries = TypeAdapter(list[Executor]).validate_json(
            os.environ.get("NEXUS_GPU_EXECUTORS", "") or "[]"
        )
        ids = {entry.id for entry in entries}
        if len(entries) > 24 or len(ids) != len(entries):
            raise ValueError("Executor IDs must be unique.")
        # Aliasing one upstream would defeat its per-executor lease.
        if len({entry.url for entry in entries}) != len(entries):
            raise ValueError("Executor addresses must be unique.")
        keys = {}
        for entry in entries:
            if entry.api_key_file:
                value = Path(entry.api_key_file).read_text(encoding="utf-8").strip()
                if not value:
                    raise ValueError("The model API key is empty.")
                keys[entry.id] = SecretStr(value)
        return {entry.id: entry for entry in entries}, keys
    except (ValidationError, ValueError, OSError):
        raise ValueError(
            "Invalid NEXUS_GPU_EXECUTORS configuration or credential file."
        ) from None
