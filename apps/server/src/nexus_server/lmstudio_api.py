import logging
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_server.ai_gateway import (
    ModelView,
    Name,
    allowed_base,
    build_model_parameters,
    commit,
)
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.db import AiModel, AiProvider, LmStudioDownload, LmStudioInstance
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/ai/lmstudio", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]

ReasoningLevel = Literal["off", "low", "medium", "high", "on"]
PluginId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,119}$",
    ),
]


class LmStudioLoadConfig(BaseModel):
    context_length: int | None = Field(default=None, ge=128, le=2_097_152)
    eval_batch_size: int | None = Field(default=None, ge=1, le=65536)
    flash_attention: bool | None = None
    offload_kv_cache_to_gpu: bool | None = None
    num_experts: int | None = Field(default=None, ge=1, le=256)


class LmStudioInstanceInput(BaseModel):
    name: Name
    base_url: WebURL
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    default_load_config: LmStudioLoadConfig = Field(default_factory=LmStudioLoadConfig)


class LmStudioInstanceView(BaseModel):
    id: UUID
    name: str
    base_url: str
    has_api_key: bool
    default_load_config: LmStudioLoadConfig
    created_at: int
    updated_at: int


class LmStudioLoadedInstanceView(BaseModel):
    id: str
    context_length: int | None = None
    eval_batch_size: int | None = None
    flash_attention: bool | None = None
    offload_kv_cache_to_gpu: bool | None = None
    num_experts: int | None = None


class LmStudioModelView(BaseModel):
    key: str
    display_name: str
    model_type: str
    publisher: str | None = None
    format: str | None = None
    architecture: str | None = None
    params_string: str | None = None
    quantization: str | None = None
    bits_per_weight: float | None = None
    size_bytes: int | None = None
    max_context_length: int | None = None
    vision: bool = False
    tool_use: bool = False
    state: str
    loaded_instances: list[LmStudioLoadedInstanceView]


class LmStudioStatusView(BaseModel):
    instance_id: UUID
    online: bool
    latency_ms: int | None = None
    api_version: str | None = None
    capabilities: list[str]
    loaded_count: int
    total_models: int
    total_size_bytes: int
    models: list[LmStudioModelView]
    error_code: str | None = None
    error_message: str | None = None


class LmStudioLoadInput(LmStudioLoadConfig):
    model: str = Field(min_length=1, max_length=240)
    use_instance_defaults: bool = True


class LmStudioLoadResult(BaseModel):
    model: str
    instance_id: str
    status: str
    load_time_seconds: float | None = None
    load_config: LmStudioLoadConfig


class LmStudioUnloadInput(BaseModel):
    instance_id: str = Field(min_length=1, max_length=240)


class LmStudioUnloadResult(BaseModel):
    instance_id: str


class LmStudioDownloadInput(BaseModel):
    model: str = Field(min_length=1, max_length=240)
    quantization: str | None = Field(default=None, min_length=1, max_length=64)


class LmStudioDownloadView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    instance_id: UUID
    job_id: str
    model: str
    quantization: str | None
    status: str
    total_size_bytes: int | None
    downloaded_bytes: int | None
    bytes_per_second: float | None
    created_at: int
    updated_at: int


class LmStudioChatInput(BaseModel):
    model: str = Field(min_length=1, max_length=240)
    prompt: str = Field(min_length=1, max_length=32000)
    system_prompt: str | None = Field(default=None, max_length=8000)
    previous_response_id: str | None = Field(default=None, max_length=160)
    reasoning: ReasoningLevel | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    top_k: int | None = Field(default=None, ge=1, le=1000)
    min_p: float | None = Field(default=None, ge=0.0, le=1.0)
    repeat_penalty: float | None = Field(default=None, ge=0.5, le=2.5)
    max_output_tokens: int | None = Field(default=None, ge=1, le=32768)
    context_length: int | None = Field(default=None, ge=128, le=2_097_152)
    store: bool = True
    mcp_plugins: list[PluginId] = Field(default_factory=list, max_length=16)


class LmStudioToolCallView(BaseModel):
    tool: str
    provider: str | None = None


class LmStudioChatStats(BaseModel):
    input_tokens: int | None = None
    total_output_tokens: int | None = None
    reasoning_output_tokens: int | None = None
    tokens_per_second: float | None = None
    time_to_first_token_seconds: float | None = None
    model_load_time_seconds: float | None = None


class LmStudioChatResult(BaseModel):
    api_version: str
    model_instance_id: str
    response_id: str | None = None
    content: str
    reasoning: str | None = None
    tool_calls: list[LmStudioToolCallView]
    duration_ms: int
    stats: LmStudioChatStats


class LmStudioSyncGatewayInput(BaseModel):
    model_key: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$")
    alias: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _instance_view(row: LmStudioInstance) -> LmStudioInstanceView:
    return LmStudioInstanceView(
        id=row.id,
        name=row.name,
        base_url=row.base_url,
        has_api_key=bool(row.credential),
        default_load_config=LmStudioLoadConfig.model_validate(
            row.default_load_config or {}
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _find_instance(db: Session, identity: UUID) -> LmStudioInstance:
    row = db.get(LmStudioInstance, str(identity))
    if row is None:
        raise ApiProblem(
            404,
            "lmstudio_instance_missing",
            "The LM Studio instance does not exist.",
        )
    return row


def _resolve_connection(
    request: Request, identity: UUID
) -> tuple[str, str | None, LmStudioLoadConfig, str]:
    with Session(request.app.state.engine) as db:
        row = _find_instance(db, identity)
        token = request.app.state.ai_vault.open(row.credential)
        defaults = LmStudioLoadConfig.model_validate(row.default_load_config or {})
        return row.base_url, token, defaults, row.name


@router.get("/instances", operation_id="listLmStudioInstances")
def list_instances(request: Request, _admin: Admin) -> list[LmStudioInstanceView]:
    with Session(request.app.state.engine) as db:
        return [
            _instance_view(row)
            for row in db.scalars(
                select(LmStudioInstance).order_by(LmStudioInstance.name)
            )
        ]


@router.post(
    "/instances",
    operation_id="registerLmStudioInstance",
    status_code=201,
    dependencies=WRITE,
)
def add_instance(
    payload: LmStudioInstanceInput, request: Request, admin: Admin
) -> LmStudioInstanceView:
    base = allowed_base(request, payload.base_url)
    raw_key = payload.api_key.get_secret_value() if payload.api_key else None
    request.app.state.lmstudio.inspect(base, token=raw_key)
    sealed = request.app.state.ai_vault.seal(raw_key) if raw_key else None
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = LmStudioInstance(
            id=str(uuid4()),
            name=payload.name,
            base_url=base,
            credential=sealed,
            default_load_config=payload.default_load_config.model_dump(mode="json"),
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.add(audit_event(admin.username, "ai.lmstudio.instance.create", row.name))
        commit(db)
        return _instance_view(row)


@router.put(
    "/instances/{identity}",
    operation_id="updateLmStudioInstance",
    dependencies=WRITE,
)
def update_instance(
    identity: UUID, payload: LmStudioInstanceInput, request: Request, admin: Admin
) -> LmStudioInstanceView:
    base = allowed_base(request, payload.base_url)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = _find_instance(db, identity)
        changed_base = base != row.base_url
        if changed_base or "api_key" in payload.model_fields_set:
            raw_key = payload.api_key.get_secret_value() if payload.api_key else None
            original = (row.base_url, row.credential)
            db.commit()
            request.app.state.lmstudio.inspect(base, token=raw_key)
            row = db.get(LmStudioInstance, str(identity), populate_existing=True)
            if row is None or original != (row.base_url, row.credential):
                raise ApiProblem(
                    409,
                    "ai_instance_changed",
                    "LM Studio configuration changed during the check.",
                )
            row.credential = (
                request.app.state.ai_vault.seal(raw_key) if raw_key else None
            )
            if changed_base:
                # Download IDs are scoped to the original LM Studio server.
                for job in db.scalars(
                    select(LmStudioDownload).where(
                        LmStudioDownload.instance_id == str(identity),
                        LmStudioDownload.status.in_(("downloading", "paused")),
                    )
                ):
                    job.status = "failed"
                    job.updated_at = int(time())
        row.name = payload.name
        row.base_url = base
        row.default_load_config = payload.default_load_config.model_dump(mode="json")
        row.updated_at = int(time())
        db.add(audit_event(admin.username, "ai.lmstudio.instance.update", row.name))
        commit(db)
        return _instance_view(row)


@router.delete(
    "/instances/{identity}",
    operation_id="deleteLmStudioInstance",
    status_code=204,
    dependencies=WRITE,
)
def remove_instance(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        row = _find_instance(db, identity)
        db.add(audit_event(admin.username, "ai.lmstudio.instance.delete", row.name))
        db.delete(row)
        commit(db)
    return Response(status_code=204)


@router.get("/instances/{identity}/status", operation_id="getLmStudioStatus")
def instance_status(
    identity: UUID, request: Request, _admin: Admin
) -> LmStudioStatusView:
    base, token, _, _ = _resolve_connection(request, identity)
    try:
        snapshot = request.app.state.lmstudio.inspect(base, token=token)
    except ApiProblem as error:
        if error.code == "ai_target_not_allowed":
            raise
        return LmStudioStatusView(
            instance_id=identity,
            online=False,
            latency_ms=None,
            api_version=None,
            capabilities=[],
            loaded_count=0,
            total_models=0,
            total_size_bytes=0,
            models=[],
            error_code=error.code,
            error_message=error.message,
        )
    models = [LmStudioModelView.model_validate(item) for item in snapshot["models"]]
    loaded_count = sum(len(item.loaded_instances) for item in models)
    total_size = sum(item.size_bytes or 0 for item in models)
    return LmStudioStatusView(
        instance_id=identity,
        online=True,
        latency_ms=snapshot["latency_ms"],
        api_version=snapshot["api_version"],
        capabilities=snapshot["capabilities"],
        loaded_count=loaded_count,
        total_models=len(models),
        total_size_bytes=total_size,
        models=models,
    )


@router.post(
    "/instances/{identity}/models/load",
    operation_id="loadLmStudioModel",
    dependencies=WRITE,
)
def load_model(
    identity: UUID, payload: LmStudioLoadInput, request: Request, admin: Admin
) -> LmStudioLoadResult:
    base, token, defaults, _ = _resolve_connection(request, identity)

    def pick(field: str):
        value = getattr(payload, field)
        if value is not None:
            return value
        return getattr(defaults, field) if payload.use_instance_defaults else None

    result = request.app.state.lmstudio.load_model(
        base,
        payload.model,
        context_length=pick("context_length"),
        eval_batch_size=pick("eval_batch_size"),
        flash_attention=pick("flash_attention"),
        offload_kv_cache_to_gpu=pick("offload_kv_cache_to_gpu"),
        num_experts=pick("num_experts"),
        token=token,
    )
    with Session(request.app.state.engine) as db:
        db.add(
            audit_event(admin.username, "ai.lmstudio.model.load", payload.model[:100])
        )
        commit(db)
    return LmStudioLoadResult.model_validate(result)


@router.post(
    "/instances/{identity}/models/unload",
    operation_id="unloadLmStudioModel",
    dependencies=WRITE,
)
def unload_model(
    identity: UUID, payload: LmStudioUnloadInput, request: Request, admin: Admin
) -> LmStudioUnloadResult:
    base, token, _, _ = _resolve_connection(request, identity)
    result = request.app.state.lmstudio.unload_model(
        base, payload.instance_id, token=token
    )
    with Session(request.app.state.engine) as db:
        db.add(
            audit_event(
                admin.username, "ai.lmstudio.model.unload", payload.instance_id[:100]
            )
        )
        commit(db)
    return LmStudioUnloadResult.model_validate(result)


@router.get(
    "/instances/{identity}/downloads",
    operation_id="listLmStudioDownloads",
)
def list_downloads(
    identity: UUID, request: Request, _admin: Admin
) -> list[LmStudioDownloadView]:
    base, token, _, _ = _resolve_connection(request, identity)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        rows = list(
            db.scalars(
                select(LmStudioDownload)
                .where(LmStudioDownload.instance_id == str(identity))
                .order_by(LmStudioDownload.created_at.desc())
                .limit(50)
            )
        )
        db.commit()
        changed = False
        now = int(time())
        for row in rows:
            if row.status in ("downloading", "paused") and row.job_id:
                try:
                    live = request.app.state.lmstudio.download_status(
                        base, row.job_id, token=token
                    )
                except ApiProblem:
                    continue
                row.status = live["status"]
                if live["total_size_bytes"] is not None:
                    row.total_size_bytes = live["total_size_bytes"]
                if live["downloaded_bytes"] is not None:
                    row.downloaded_bytes = live["downloaded_bytes"]
                row.bytes_per_second = live["bytes_per_second"]
                row.updated_at = now
                changed = True
        if changed:
            if _find_instance(db, identity).base_url != base:
                raise ApiProblem(
                    409,
                    "ai_instance_changed",
                    "LM Studio configuration changed during download polling.",
                )
            commit(db)
        return [LmStudioDownloadView.model_validate(row) for row in rows]


@router.post(
    "/instances/{identity}/downloads",
    operation_id="startLmStudioDownload",
    status_code=201,
    dependencies=WRITE,
)
def start_download(
    identity: UUID, payload: LmStudioDownloadInput, request: Request, admin: Admin
) -> LmStudioDownloadView:
    base, token, _, _ = _resolve_connection(request, identity)
    started = request.app.state.lmstudio.start_download(
        base, payload.model, quantization=payload.quantization, token=token
    )
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        if _find_instance(db, identity).base_url != base:
            raise ApiProblem(
                409,
                "ai_instance_changed",
                "LM Studio configuration changed during download startup.",
            )
        row = LmStudioDownload(
            id=str(uuid4()),
            instance_id=str(identity),
            job_id=started["job_id"],
            model=payload.model,
            quantization=payload.quantization,
            status=started["status"],
            total_size_bytes=started["total_size_bytes"],
            downloaded_bytes=started["downloaded_bytes"],
            bytes_per_second=started["bytes_per_second"],
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.add(
            audit_event(
                admin.username, "ai.lmstudio.model.download", payload.model[:100]
            )
        )
        commit(db)
        return LmStudioDownloadView.model_validate(row)


@router.post(
    "/instances/{identity}/chat",
    operation_id="lmStudioChat",
    dependencies=WRITE,
)
def native_chat(
    identity: UUID, payload: LmStudioChatInput, request: Request, admin: Admin
) -> LmStudioChatResult:
    base, token, _, _ = _resolve_connection(request, identity)
    result = request.app.state.lmstudio.chat(
        base,
        model=payload.model,
        prompt=payload.prompt,
        system_prompt=payload.system_prompt,
        previous_response_id=payload.previous_response_id,
        reasoning=payload.reasoning,
        temperature=payload.temperature,
        top_p=payload.top_p,
        top_k=payload.top_k,
        min_p=payload.min_p,
        repeat_penalty=payload.repeat_penalty,
        max_output_tokens=payload.max_output_tokens,
        context_length=payload.context_length,
        store=payload.store,
        mcp_plugins=payload.mcp_plugins,
        token=token,
    )
    # Privacy: never persist prompt or model output in audit logs.
    with Session(request.app.state.engine) as db:
        db.add(audit_event(admin.username, "ai.lmstudio.chat", payload.model[:100]))
        commit(db)
    return LmStudioChatResult.model_validate(result)


@router.post(
    "/instances/{identity}/sync-gateway",
    operation_id="syncLmStudioModelToGateway",
    status_code=201,
    dependencies=WRITE,
)
def sync_model_to_gateway(
    identity: UUID, payload: LmStudioSyncGatewayInput, request: Request, admin: Admin
) -> ModelView:
    engine = request.app.state.engine
    broker = request.app.state.litellm
    with request.app.state.ai_registry_lock:
        with Session(engine) as db:
            instance = _find_instance(db, identity)
            if db.scalar(select(AiModel.id).where(AiModel.name == payload.alias)):
                raise ApiProblem(
                    409, "ai_duplicate", "A model already uses this alias."
                )
            existing_provider = db.scalar(
                select(AiProvider).where(
                    AiProvider.kind == "lmstudio",
                    AiProvider.api_base == instance.base_url,
                )
            )
            instance_name = instance.name
            instance_base = instance.base_url
            instance_credential = instance.credential
            provider_id = existing_provider.id if existing_provider else str(uuid4())
            raw_credential = request.app.state.ai_vault.open(
                existing_provider.credential
                if existing_provider
                else instance_credential
            )
            parameters = build_model_parameters(
                "lmstudio",
                instance_base,
                payload.model_key,
                raw_credential,
                request,
            )

        model_id = str(uuid4())
        remote_id = broker.register(payload.alias, model_id, parameters)
        try:
            with Session(engine, expire_on_commit=False) as db:
                if existing_provider is None:
                    candidate_name = f"LM Studio · {instance_name}"[:100]
                    if db.scalar(
                        select(AiProvider.id).where(AiProvider.name == candidate_name)
                    ):
                        candidate_name = (
                            f"LM Studio · {instance_name[:70]} ({str(identity)[:8]})"[
                                :100
                            ]
                        )
                    provider = AiProvider(
                        id=provider_id,
                        name=candidate_name,
                        kind="lmstudio",
                        api_base=instance_base,
                        credential=instance_credential,
                    )
                    db.add(provider)
                    db.add(
                        audit_event(admin.username, "ai.provider.create", provider.name)
                    )
                    db.flush()
                item = AiModel(
                    id=model_id,
                    name=payload.alias,
                    provider_id=provider_id,
                    upstream_name=payload.model_key,
                    remote_id=remote_id,
                )
                db.add(item)
                db.add(
                    audit_event(
                        admin.username, "ai.lmstudio.sync_gateway", payload.alias
                    )
                )
                commit(db)
                return ModelView.model_validate(item)
        except (ApiProblem, SQLAlchemyError):
            try:
                broker.remove(remote_id)
            except ApiProblem:
                logger.warning(
                    "A synced LM Studio model route could not be rolled back in LiteLLM."
                )
            raise
