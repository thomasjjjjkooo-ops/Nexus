"""FastAPI endpoints for Ollama native instance and model lifecycle management."""

import logging
from datetime import UTC, datetime
from time import time
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_server.ai_gateway import ModelView, build_model_parameters
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.db import AiModel, AiProvider, OllamaInstance, OllamaPull
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem, ErrorResponse

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/ai/ollama",
    responses=AUTH_ERRORS
    | {
        403: {"model": ErrorResponse, "description": "Forbidden or target not allowed"},
        404: {"model": ErrorResponse, "description": "Ollama instance not found"},
        409: {"model": ErrorResponse, "description": "Ollama conflict"},
    },
)
WRITE = [Depends(require_write_header)]

InstanceName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
OllamaModelRef = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)
]
KeepAliveValue = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
]


class OllamaInstanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: InstanceName
    base_url: WebURL
    api_token: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    clear_token: bool = False
    default_keep_alive: KeepAliveValue = "5m"


class OllamaInstanceView(BaseModel):
    id: UUID
    name: str
    base_url: str
    has_token: bool
    default_keep_alive: str
    created_at: datetime
    updated_at: datetime


class OllamaModelView(BaseModel):
    name: str
    size_bytes: int | None
    size_vram_bytes: int | None
    digest: str | None
    modified_at: str | None
    expires_at: str | None
    family: str | None
    parameter_size: str | None
    quantization_level: str | None
    format: str | None
    running: bool


class OllamaInspectView(BaseModel):
    version: str
    capabilities: list[str]
    latency_ms: int
    running_count: int
    models: list[OllamaModelView]


class OllamaLoadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: OllamaModelRef
    keep_alive: KeepAliveValue | None = None


class OllamaLoadResult(BaseModel):
    model: str
    status: str
    keep_alive: str


class OllamaModelActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: OllamaModelRef


class OllamaUnloadResult(BaseModel):
    model: str
    status: str


class OllamaPullView(BaseModel):
    id: UUID
    instance_id: UUID
    model: str
    status: str
    detail: str | None
    total_bytes: int | None
    completed_bytes: int | None
    created_at: datetime
    updated_at: datetime


class OllamaSyncGatewayInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: OllamaModelRef
    alias: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _instance_view(row: OllamaInstance) -> OllamaInstanceView:
    return OllamaInstanceView(
        id=UUID(row.id),
        name=row.name,
        base_url=row.base_url,
        has_token=row.credential is not None,
        default_keep_alive=row.default_keep_alive,
        created_at=datetime.fromtimestamp(row.created_at, UTC),
        updated_at=datetime.fromtimestamp(row.updated_at, UTC),
    )


def _pull_view(row: OllamaPull) -> OllamaPullView:
    return OllamaPullView(
        id=UUID(row.id),
        instance_id=UUID(row.instance_id),
        model=row.model,
        status=row.status,
        detail=row.detail,
        total_bytes=row.total_bytes,
        completed_bytes=row.completed_bytes,
        created_at=datetime.fromtimestamp(row.created_at, UTC),
        updated_at=datetime.fromtimestamp(row.updated_at, UTC),
    )


def _find_instance(database: Session, identity: UUID) -> OllamaInstance:
    row = database.get(OllamaInstance, str(identity))
    if row is None:
        raise ApiProblem(404, "ollama_instance_missing", "Ollama instance not found.")
    return row


def _resolve_connection(
    request: Request, identity: UUID
) -> tuple[str, str | None, str, str]:
    with Session(request.app.state.engine) as database:
        row = _find_instance(database, identity)
        token = (
            request.app.state.ai_vault.open(row.credential) if row.credential else None
        )
        return row.base_url, token, row.default_keep_alive, row.name


@router.get("/instances", operation_id="listOllamaInstances")
def list_instances(request: Request, _admin: Admin) -> list[OllamaInstanceView]:
    with Session(request.app.state.engine) as database:
        rows = list(
            database.scalars(
                select(OllamaInstance).order_by(OllamaInstance.name, OllamaInstance.id)
            )
        )
    return [_instance_view(item) for item in rows]


@router.post(
    "/instances",
    status_code=201,
    operation_id="createOllamaInstance",
    dependencies=WRITE,
)
def create_instance(
    payload: OllamaInstanceInput, request: Request, admin: Admin
) -> OllamaInstanceView:
    base_url = request.app.state.ollama.require_allowed(str(payload.base_url))
    encrypted = (
        request.app.state.ai_vault.seal(payload.api_token.get_secret_value())
        if payload.api_token
        else None
    )
    now = int(time())
    row = OllamaInstance(
        id=str(uuid4()),
        name=payload.name,
        base_url=base_url,
        credential=encrypted,
        default_keep_alive=payload.default_keep_alive,
        created_at=now,
        updated_at=now,
    )
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        database.add(row)
        database.add(
            audit_event(
                admin.username, "ai.ollama.instance.create", "success", row.name
            )
        )
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            raise ApiProblem(
                409,
                "ai_duplicate",
                "An Ollama instance with this name or base URL already exists.",
            ) from None
    return _instance_view(row)


@router.put(
    "/instances/{identity}",
    operation_id="updateOllamaInstance",
    dependencies=WRITE,
)
def update_instance(
    identity: UUID, payload: OllamaInstanceInput, request: Request, admin: Admin
) -> OllamaInstanceView:
    base_url = request.app.state.ollama.require_allowed(str(payload.base_url))
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        row = _find_instance(database, identity)
        row.name = payload.name
        row.base_url = base_url
        row.default_keep_alive = payload.default_keep_alive
        row.updated_at = now
        if payload.clear_token:
            row.credential = None
        elif payload.api_token:
            row.credential = request.app.state.ai_vault.seal(
                payload.api_token.get_secret_value()
            )
        database.add(
            audit_event(
                admin.username, "ai.ollama.instance.update", "success", row.name
            )
        )
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            raise ApiProblem(
                409,
                "ai_duplicate",
                "An Ollama instance with this name or base URL already exists.",
            ) from None
    return _instance_view(row)


@router.delete(
    "/instances/{identity}",
    status_code=204,
    operation_id="deleteOllamaInstance",
    dependencies=WRITE,
)
def delete_instance(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        row = _find_instance(database, identity)
        name = row.name
        database.delete(row)
        database.add(
            audit_event(admin.username, "ai.ollama.instance.delete", "success", name)
        )
        database.commit()
    return Response(status_code=204)


@router.get("/instances/{identity}/inspect", operation_id="inspectOllamaInstance")
def inspect_instance(
    identity: UUID, request: Request, _admin: Admin
) -> OllamaInspectView:
    base, token, _, _ = _resolve_connection(request, identity)
    result = request.app.state.ollama.inspect(base, token=token)
    return OllamaInspectView.model_validate(result)


@router.post(
    "/instances/{identity}/models/load",
    operation_id="loadOllamaModel",
    dependencies=WRITE,
)
def load_model(
    identity: UUID, payload: OllamaLoadInput, request: Request, admin: Admin
) -> OllamaLoadResult:
    base, token, default_keep_alive, _ = _resolve_connection(request, identity)
    keep_alive = payload.keep_alive or default_keep_alive
    result = request.app.state.ollama.load_model(
        base, payload.model, keep_alive=keep_alive, token=token
    )
    with Session(request.app.state.engine) as database:
        database.add(
            audit_event(
                admin.username, "ai.ollama.model.load", "success", payload.model[:100]
            )
        )
        database.commit()
    return OllamaLoadResult.model_validate(result)


@router.post(
    "/instances/{identity}/models/unload",
    operation_id="unloadOllamaModel",
    dependencies=WRITE,
)
def unload_model(
    identity: UUID, payload: OllamaModelActionInput, request: Request, admin: Admin
) -> OllamaUnloadResult:
    base, token, _, _ = _resolve_connection(request, identity)
    result = request.app.state.ollama.unload_model(base, payload.model, token=token)
    with Session(request.app.state.engine) as database:
        database.add(
            audit_event(
                admin.username, "ai.ollama.model.unload", "success", payload.model[:100]
            )
        )
        database.commit()
    return OllamaUnloadResult.model_validate(result)


@router.post(
    "/instances/{identity}/models/pull",
    status_code=201,
    operation_id="pullOllamaModel",
    dependencies=WRITE,
)
def pull_model(
    identity: UUID, payload: OllamaModelActionInput, request: Request, admin: Admin
) -> OllamaPullView:
    base, token, _, _ = _resolve_connection(request, identity)
    now = int(time())
    pull_id = str(uuid4())
    status = "completed"
    detail: str | None = None
    total_bytes: int | None = None
    completed_bytes: int | None = None
    try:
        pulled = request.app.state.ollama.pull_model(base, payload.model, token=token)
        status = pulled["status"]
        detail = pulled["detail"]
        total_bytes = pulled["total_bytes"]
        completed_bytes = pulled["completed_bytes"]
    except ApiProblem as problem:
        status = "failed"
        detail = problem.message[:240]
        with Session(request.app.state.engine) as database:
            database.add(
                OllamaPull(
                    id=pull_id,
                    instance_id=str(identity),
                    model=payload.model,
                    status=status,
                    detail=detail,
                    total_bytes=None,
                    completed_bytes=None,
                    created_at=now,
                    updated_at=int(time()),
                )
            )
            database.add(
                audit_event(
                    admin.username,
                    "ai.ollama.model.pull",
                    "failed",
                    payload.model[:100],
                )
            )
            database.commit()
        raise

    row = OllamaPull(
        id=pull_id,
        instance_id=str(identity),
        model=payload.model,
        status=status,
        detail=detail,
        total_bytes=total_bytes,
        completed_bytes=completed_bytes,
        created_at=now,
        updated_at=int(time()),
    )
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        database.add(row)
        database.add(
            audit_event(
                admin.username, "ai.ollama.model.pull", "success", payload.model[:100]
            )
        )
        database.commit()
    return _pull_view(row)


@router.post(
    "/instances/{identity}/models/delete",
    status_code=204,
    operation_id="deleteOllamaModel",
    dependencies=WRITE,
)
def delete_model(
    identity: UUID, payload: OllamaModelActionInput, request: Request, admin: Admin
) -> Response:
    base, token, _, _ = _resolve_connection(request, identity)
    request.app.state.ollama.delete_model(base, payload.model, token=token)
    with Session(request.app.state.engine) as database:
        database.add(
            audit_event(
                admin.username, "ai.ollama.model.delete", "success", payload.model[:100]
            )
        )
        database.commit()
    return Response(status_code=204)


@router.get("/instances/{identity}/pulls", operation_id="listOllamaPulls")
def list_pulls(identity: UUID, request: Request, _admin: Admin) -> list[OllamaPullView]:
    with Session(request.app.state.engine) as database:
        _find_instance(database, identity)
        rows = list(
            database.scalars(
                select(OllamaPull)
                .where(OllamaPull.instance_id == str(identity))
                .order_by(OllamaPull.created_at.desc(), OllamaPull.id.desc())
                .limit(50)
            )
        )
    return [_pull_view(item) for item in rows]


@router.post(
    "/instances/{identity}/sync-gateway",
    status_code=201,
    operation_id="syncOllamaToGateway",
    dependencies=WRITE,
)
def sync_gateway(
    identity: UUID, payload: OllamaSyncGatewayInput, request: Request, admin: Admin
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
                    AiProvider.kind == "ollama",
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
                "ollama",
                instance_base,
                payload.model,
                raw_credential,
                request,
            )

        model_id = str(uuid4())
        remote_id = broker.register(payload.alias, model_id, parameters)
        try:
            with Session(engine, expire_on_commit=False) as db:
                if existing_provider is None:
                    candidate_name = f"Ollama · {instance_name}"[:100]
                    if db.scalar(
                        select(AiProvider.id).where(AiProvider.name == candidate_name)
                    ):
                        candidate_name = (
                            f"Ollama · {instance_name[:74]} ({str(identity)[:8]})"[:100]
                        )
                    provider = AiProvider(
                        id=provider_id,
                        name=candidate_name,
                        kind="ollama",
                        api_base=instance_base,
                        credential=instance_credential,
                    )
                    db.add(provider)
                    db.add(
                        audit_event(
                            admin.username,
                            "ai.provider.create",
                            "success",
                            provider.name,
                        )
                    )
                    db.flush()
                item = AiModel(
                    id=model_id,
                    name=payload.alias,
                    provider_id=provider_id,
                    upstream_name=payload.model,
                    remote_id=remote_id,
                )
                db.add(item)
                db.add(
                    audit_event(
                        admin.username,
                        "ai.ollama.sync_gateway",
                        "success",
                        payload.alias,
                    )
                )
                db.commit()
                return ModelView.model_validate(item)
        except (ApiProblem, SQLAlchemyError):
            try:
                broker.remove(remote_id)
            except ApiProblem:
                logger.warning(
                    "A synced Ollama model route could not be rolled back in LiteLLM."
                )
            raise
