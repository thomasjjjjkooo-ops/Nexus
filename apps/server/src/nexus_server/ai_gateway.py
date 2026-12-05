import json
import logging
import re
from collections.abc import AsyncIterator
from secrets import token_urlsafe
from time import monotonic, time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from anyio import CancelScope
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse
from httpx2 import HTTPError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header, token_digest
from nexus_server.db import AiClientKey, AiModel, AiProvider, AiUsage
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem

logger = logging.getLogger(__name__)
admin_router = APIRouter(prefix="/api/v1/ai", responses=AUTH_ERRORS)
gateway_router = APIRouter(prefix="/llm/v1")
WRITE = [Depends(require_write_header)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
ProviderKind = Literal[
    "openai_compatible",
    "openai",
    "anthropic",
    "gemini",
    "deepseek",
    "openrouter",
    "ollama",
    "lmstudio",
]
PROVIDER_PREFIX = {
    "openai_compatible": "openai",
    "ollama": "ollama_chat",
    "lmstudio": "openai",
}
CHAT_FIELDS = {
    "model",
    "messages",
    "stream",
    "max_tokens",
    "max_completion_tokens",
    "temperature",
    "top_p",
    "stop",
    "frequency_penalty",
    "presence_penalty",
    "seed",
    "logit_bias",
    "logprobs",
    "top_logprobs",
    "response_format",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "reasoning_effort",
    "n",
}
BODY_LIMIT = 2 * 1024**2
REQUESTS_PER_MINUTE = 60


class ProviderInput(BaseModel):
    name: Name
    kind: ProviderKind
    api_base: WebURL | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1, max_length=4096)


class ProviderView(BaseModel):
    id: UUID
    name: str
    kind: ProviderKind
    api_base: str | None
    has_api_key: bool


class ModelInput(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    provider_id: UUID
    upstream_name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$")


class ModelView(ModelInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID


class NewKey(BaseModel):
    name: Name


class KeyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    created_at: int
    revoked_at: int | None


class IssuedKey(KeyView):
    key: str


class TestResult(BaseModel):
    text: str
    duration_ms: int
    input_tokens: int | None
    output_tokens: int | None


class UsageGroup(BaseModel):
    key_id: UUID
    client: str
    model: str
    requests: int
    failures: int
    input_tokens: int | None
    output_tokens: int | None
    mean_duration_ms: float | None
    mean_first_token_ms: float | None


class GatewayStatus(BaseModel):
    enabled: bool
    allowed_bases: list[str]
    path: str = "/llm/v1"


def commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as error:
        raise ApiProblem(
            409,
            "ai_duplicate",
            "An AI configuration already uses this name or identifier.",
        ) from error


def provider_view(item: AiProvider) -> ProviderView:
    return ProviderView(
        id=item.id,
        name=item.name,
        kind=item.kind,
        api_base=item.api_base,
        has_api_key=bool(item.credential),
    )


def find_provider(db: Session, identity: UUID) -> AiProvider:
    result = db.get(AiProvider, str(identity))
    if result is None:
        raise ApiProblem(404, "provider_missing", "The provider does not exist.")
    return result


def allowed_base(request: Request, value: WebURL) -> str:
    normalized = str(value).rstrip("/")
    if normalized not in request.app.state.settings.ai_targets:
        raise ApiProblem(
            403,
            "ai_target_not_allowed",
            "The service address is outside the configured AI allowlist.",
        )
    return normalized


def update_provider_values(
    item: AiProvider, payload: ProviderInput, request: Request
) -> None:
    if (
        payload.kind in ("openai_compatible", "ollama", "lmstudio")
        and not payload.api_base
    ):
        raise ApiProblem(
            422,
            "provider_base_required",
            "This provider needs an explicit API base URL.",
        )
    item.name = payload.name
    item.kind = payload.kind
    item.api_base = (
        allowed_base(request, payload.api_base) if payload.api_base else None
    )
    if "api_key" in payload.model_fields_set:
        item.credential = request.app.state.ai_vault.seal(
            payload.api_key.get_secret_value() if payload.api_key else None
        )


@admin_router.get("/gateway", operation_id="getAiGateway")
def gateway_status(request: Request, _admin: Admin) -> GatewayStatus:
    return GatewayStatus(
        enabled=request.app.state.litellm.enabled,
        allowed_bases=sorted(request.app.state.settings.ai_targets),
    )


@admin_router.get("/providers", operation_id="listAiProviders")
def providers(request: Request, _admin: Admin) -> list[ProviderView]:
    with Session(request.app.state.engine) as db:
        return [
            provider_view(item)
            for item in db.scalars(select(AiProvider).order_by(AiProvider.name))
        ]


@admin_router.post(
    "/providers", operation_id="registerAiProvider", status_code=201, dependencies=WRITE
)
def add_provider(
    payload: ProviderInput, request: Request, admin: Admin
) -> ProviderView:
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        item = AiProvider(id=str(uuid4()))
        update_provider_values(item, payload, request)
        db.add(item)
        db.add(audit_event(admin.username, "ai.provider.create", item.name))
        commit(db)
        return provider_view(item)


def ensure_provider_unused(db: Session, item: AiProvider) -> None:
    if db.scalar(select(AiModel.id).where(AiModel.provider_id == item.id).limit(1)):
        raise ApiProblem(
            409,
            "provider_in_use",
            "Remove the registered model routes before changing this provider.",
        )


def build_model_parameters(
    kind: str,
    api_base: str | None,
    upstream_name: str,
    credential: str | None,
    request: Request,
) -> dict:
    parameters = {"model": f"{PROVIDER_PREFIX.get(kind, kind)}/{upstream_name}"}
    if api_base:
        if api_base not in request.app.state.settings.ai_targets:
            raise ApiProblem(
                403,
                "ai_target_not_allowed",
                "The provider base is outside the current AI allowlist.",
            )
        parameters["api_base"] = (
            f"{api_base}/v1"
            if kind == "lmstudio" and not api_base.endswith("/v1")
            else api_base
        )
    if credential:
        parameters["api_key"] = credential
    elif kind == "openai_compatible":
        parameters["api_key"] = "local-provider"
    elif kind == "lmstudio":
        parameters["api_key"] = "lm-studio"
    return parameters


@admin_router.put(
    "/providers/{identity}", operation_id="updateAiProvider", dependencies=WRITE
)
def edit_provider(
    identity: UUID, payload: ProviderInput, request: Request, admin: Admin
) -> ProviderView:
    broker = request.app.state.litellm
    with (
        request.app.state.ai_registry_lock,
        Session(request.app.state.engine, expire_on_commit=False) as db,
    ):
        item = find_provider(db, identity)
        bound = list(
            db.scalars(
                select(AiModel)
                .where(AiModel.provider_id == item.id)
                .order_by(AiModel.name)
            )
        )
        if not bound:
            update_provider_values(item, payload, request)
            db.add(audit_event(admin.username, "ai.provider.update", item.name))
            commit(db)
            return provider_view(item)

        normalized_base = (
            allowed_base(request, payload.api_base) if payload.api_base else None
        )
        if payload.kind != item.kind or normalized_base != item.api_base:
            raise ApiProblem(
                409,
                "provider_in_use",
                "Remove the registered model routes before changing this provider's type or API base.",
            )
        rotating_key = "api_key" in payload.model_fields_set
        if not rotating_key:
            item.name = payload.name
            db.add(audit_event(admin.username, "ai.provider.update", item.name))
            commit(db)
            return provider_view(item)

        raw_key = payload.api_key.get_secret_value() if payload.api_key else None
        sealed = request.app.state.ai_vault.seal(raw_key)
        replacements: list[tuple[AiModel, str, str]] = []
        try:
            for model in bound:
                params = build_model_parameters(
                    item.kind, item.api_base, model.upstream_name, raw_key, request
                )
                new_remote_id = broker.register(model.name, str(uuid4()), params)
                replacements.append((model, model.remote_id, new_remote_id))
            item.name = payload.name
            item.credential = sealed
            for model, _, new_remote_id in replacements:
                model.remote_id = new_remote_id
            db.add(audit_event(admin.username, "ai.provider.rotate_key", item.name))
            commit(db)
        except (ApiProblem, SQLAlchemyError):
            for _, _, new_remote_id in replacements:
                try:
                    broker.remove(new_remote_id)
                except ApiProblem:
                    logger.warning(
                        "A rotated model route could not be rolled back in LiteLLM."
                    )
            raise
        for _, old_remote_id, _ in replacements:
            try:
                broker.remove(old_remote_id)
            except ApiProblem:
                logger.warning(
                    "An outdated model route could not be removed after key rotation."
                )
        return provider_view(item)


@admin_router.delete(
    "/providers/{identity}",
    operation_id="deleteAiProvider",
    status_code=204,
    dependencies=WRITE,
)
def remove_provider(identity: UUID, request: Request, admin: Admin) -> Response:
    with request.app.state.ai_registry_lock, Session(request.app.state.engine) as db:
        item = find_provider(db, identity)
        ensure_provider_unused(db, item)
        db.add(audit_event(admin.username, "ai.provider.delete", item.name))
        db.delete(item)
        commit(db)
    return Response(status_code=204)


@admin_router.get("/models", operation_id="listAiModels")
def models(request: Request, _admin: Admin) -> list[ModelView]:
    with Session(request.app.state.engine) as db:
        return [
            ModelView.model_validate(item)
            for item in db.scalars(select(AiModel).order_by(AiModel.name))
        ]


@admin_router.post(
    "/models", operation_id="registerAiModel", status_code=201, dependencies=WRITE
)
def add_model(payload: ModelInput, request: Request, admin: Admin) -> ModelView:
    engine = request.app.state.engine
    broker = request.app.state.litellm
    with request.app.state.ai_registry_lock:
        with Session(engine) as db:
            provider = find_provider(db, payload.provider_id)
            if db.scalar(select(AiModel.id).where(AiModel.name == payload.name)):
                raise ApiProblem(
                    409, "ai_duplicate", "A model already uses this alias."
                )
            credential = request.app.state.ai_vault.open(provider.credential)
            parameters = build_model_parameters(
                provider.kind,
                provider.api_base,
                payload.upstream_name,
                credential,
                request,
            )
        identity = str(uuid4())
        remote_id = broker.register(payload.name, identity, parameters)
        try:
            with Session(engine, expire_on_commit=False) as db:
                item = AiModel(
                    id=identity,
                    name=payload.name,
                    provider_id=str(payload.provider_id),
                    upstream_name=payload.upstream_name,
                    remote_id=remote_id,
                )
                db.add(item)
                db.add(audit_event(admin.username, "ai.model.create", item.name))
                commit(db)
                return ModelView.model_validate(item)
        except (ApiProblem, SQLAlchemyError):
            try:
                broker.remove(remote_id)
            except ApiProblem:
                logger.warning(
                    "A model route could not be removed after local registration failed."
                )
            raise


def find_model(db: Session, identity: UUID) -> AiModel:
    item = db.get(AiModel, str(identity))
    if item is None:
        raise ApiProblem(404, "model_missing", "The model route does not exist.")
    return item


@admin_router.delete(
    "/models/{identity}",
    operation_id="deleteAiModel",
    status_code=204,
    dependencies=WRITE,
)
def remove_model(identity: UUID, request: Request, admin: Admin) -> Response:
    with request.app.state.ai_registry_lock, Session(request.app.state.engine) as db:
        item = find_model(db, identity)
        request.app.state.litellm.remove(item.remote_id)
        db.add(audit_event(admin.username, "ai.model.delete", item.name))
        db.delete(item)
        commit(db)
    return Response(status_code=204)


def tokens(usage: object) -> tuple[int | None, int | None]:
    def count(name: str) -> int | None:
        value = usage.get(name) if isinstance(usage, dict) else None
        return value if type(value) is int and 0 <= value <= 2**31 - 1 else None

    return count("prompt_tokens"), count("completion_tokens")


@admin_router.post(
    "/models/{identity}/test", operation_id="testAiModel", dependencies=WRITE
)
def test_model(identity: UUID, request: Request, _admin: Admin) -> TestResult:
    with Session(request.app.state.engine) as db:
        model = find_model(db, identity)
        provider = find_provider(db, UUID(model.provider_id))
        alias = model.name
        api_base = provider.api_base
    if api_base and api_base not in request.app.state.settings.ai_targets:
        raise ApiProblem(
            403,
            "ai_target_not_allowed",
            "The provider base is outside the current AI allowlist.",
        )
    started = monotonic()
    result = request.app.state.litellm.call(
        "/v1/chat/completions",
        {
            "model": alias,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": 12,
            "stream": False,
        },
    )
    choices = result.get("choices") or []
    text = (choices[0].get("message") or {}).get("content") if choices else None
    if not isinstance(text, str):
        raise ApiProblem(502, "litellm_response", "The model returned no text.")
    input_tokens, output_tokens = tokens(result.get("usage"))
    return TestResult(
        text=text[:500],
        duration_ms=round((monotonic() - started) * 1000),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


@admin_router.get("/keys", operation_id="listAiClientKeys")
def keys(request: Request, _admin: Admin) -> list[KeyView]:
    with Session(request.app.state.engine) as db:
        return [
            KeyView.model_validate(item)
            for item in db.scalars(
                select(AiClientKey).order_by(AiClientKey.created_at.desc())
            )
        ]


@admin_router.post(
    "/keys", operation_id="createAiClientKey", status_code=201, dependencies=WRITE
)
def issue_key(payload: NewKey, request: Request, admin: Admin) -> IssuedKey:
    secret = "nxs_" + token_urlsafe(32)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        item = AiClientKey(
            id=str(uuid4()),
            name=payload.name,
            token_hash=token_digest(secret),
            created_at=int(time()),
        )
        db.add(item)
        db.add(audit_event(admin.username, "ai.key.create", item.name))
        commit(db)
        return IssuedKey(**KeyView.model_validate(item).model_dump(), key=secret)


@admin_router.delete(
    "/keys/{identity}",
    operation_id="revokeAiClientKey",
    status_code=204,
    dependencies=WRITE,
)
def revoke_key(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        item = db.get(AiClientKey, str(identity))
        if item is None:
            raise ApiProblem(404, "key_missing", "The application key does not exist.")
        if item.revoked_at is None:
            item.revoked_at = int(time())
            db.add(audit_event(admin.username, "ai.key.revoke", item.name))
            commit(db)
    return Response(status_code=204)


@admin_router.get("/usage", operation_id="listAiUsage")
def usage(request: Request, _admin: Admin) -> list[UsageGroup]:
    with Session(request.app.state.engine) as db:
        rows = db.execute(
            select(
                AiClientKey.id,
                AiClientKey.name,
                AiUsage.model,
                func.count(AiUsage.id),
                func.count(AiUsage.id).filter(
                    AiUsage.outcome.in_(("failed", "aborted"))
                ),
                func.sum(AiUsage.input_tokens),
                func.sum(AiUsage.output_tokens),
                func.avg(AiUsage.duration_ms),
                func.avg(AiUsage.first_token_ms),
            )
            .join(AiUsage, AiClientKey.id == AiUsage.key_id)
            .group_by(AiClientKey.id, AiClientKey.name, AiUsage.model)
            .order_by(AiClientKey.name, AiUsage.model)
        )
        return [
            UsageGroup(
                key_id=identity,
                client=client,
                model=model,
                requests=requests,
                failures=failures,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                mean_duration_ms=duration,
                mean_first_token_ms=first,
            )
            for identity, client, model, requests, failures, input_tokens, output_tokens, duration, first in rows
        ]


def client_key(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() == "bearer" and re.fullmatch(r"nxs_[A-Za-z0-9_-]{43}", token):
        with Session(request.app.state.engine) as db:
            identity = db.scalar(
                select(AiClientKey.id).where(
                    AiClientKey.token_hash == token_digest(token),
                    AiClientKey.revoked_at.is_(None),
                )
            )
        if identity:
            return identity
    raise ApiProblem(
        401, "invalid_api_key", "A valid Nexus application key is required."
    )


ClientIdentity = Annotated[str, Depends(client_key)]


@gateway_router.get("/models", operation_id="listGatewayModels")
def gateway_models(request: Request, _identity: ClientIdentity) -> dict:
    with Session(request.app.state.engine) as db:
        return {
            "object": "list",
            "data": [
                {"id": alias, "object": "model", "owned_by": "nexus"}
                for alias in db.scalars(select(AiModel.name).order_by(AiModel.name))
            ],
        }


async def completion_request(request: Request) -> dict:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > BODY_LIMIT:
            raise ApiProblem(
                413, "chat_too_large", "Chat requests are limited to 2 MiB."
            )
        data.extend(chunk)
    try:
        payload = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise ApiProblem(
            422, "invalid_chat", "A valid chat completion JSON object is required."
        ) from error
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("model"), str)
        or not isinstance(payload.get("messages"), list)
    ):
        raise ApiProblem(
            422, "invalid_chat", "Specify a registered model and a list of messages."
        )
    allowed = {key: value for key, value in payload.items() if key in CHAT_FIELDS}
    allowed["stream"] = payload.get("stream") is True
    if allowed["stream"]:
        allowed["stream_options"] = {"include_usage": True}
    return allowed


def begin_usage(request: Request, key: str, alias: str) -> int:
    with (
        request.app.state.ai_usage_lock,
        Session(request.app.state.engine, expire_on_commit=False) as db,
    ):
        route = db.execute(
            select(AiProvider.api_base).join(AiModel).where(AiModel.name == alias)
        ).first()
        if route is None:
            raise ApiProblem(
                404, "model_missing", "The model alias is not registered in Nexus."
            )
        if route[0] and route[0] not in request.app.state.settings.ai_targets:
            raise ApiProblem(
                403,
                "ai_target_not_allowed",
                "The provider base is outside the current AI allowlist.",
            )
        now = int(time())
        count = db.scalar(
            select(func.count(AiUsage.id)).where(
                AiUsage.key_id == key, AiUsage.at > now - 60
            )
        )
        if count >= REQUESTS_PER_MINUTE:
            raise ApiProblem(
                429,
                "gateway_rate_limit",
                "This application has reached its request limit.",
            )
        row = AiUsage(key_id=key, model=alias, at=now, outcome="pending")
        db.add(row)
        db.commit()
        return row.id


def finish_usage(
    engine,
    row_id: int,
    outcome: str,
    elapsed: int,
    counts: tuple[int | None, int | None],
    first: int | None = None,
) -> None:
    try:
        with Session(engine) as db:
            row = db.get(AiUsage, row_id)
            row.duration_ms = elapsed
            row.first_token_ms = first
            row.outcome = outcome
            row.input_tokens, row.output_tokens = counts
            db.commit()
    except SQLAlchemyError:
        logger.warning("An AI usage row could not be finalized.")


async def stream_completion(
    response, engine, row_id: int, started: float
) -> AsyncIterator[bytes]:
    counts = (None, None)
    first = None
    outcome = "aborted"
    try:
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                body = line[5:].strip()
                if body == "[DONE]":
                    outcome = "success"
                else:
                    packet = json.loads(body)
                    if not isinstance(packet, dict) or "error" in packet:
                        outcome = "failed"
                        yield b'data: {"error":{"message":"The upstream model stream failed."}}\n\n'
                        break
                    if packet.get("usage") is not None:
                        counts = tokens(packet["usage"])
                    if first is None and any(
                        (choice.get("delta") or {}).get(field)
                        for choice in (packet.get("choices") or [])
                        for field in ("content", "reasoning_content", "tool_calls")
                    ):
                        first = round((monotonic() - started) * 1000)
            yield (line + "\n").encode()
    except (HTTPError, ValueError, AttributeError):
        outcome = "failed"
        yield b'data: {"error":{"message":"The upstream model stream ended unexpectedly."}}\n\n'
    finally:
        with CancelScope(shield=True):
            try:
                await response.aclose()
            finally:
                await run_in_threadpool(
                    finish_usage,
                    engine,
                    row_id,
                    outcome,
                    round((monotonic() - started) * 1000),
                    counts,
                    first,
                )


@gateway_router.post("/chat/completions", operation_id="gatewayChatCompletion")
async def chat(request: Request, identity: ClientIdentity):
    payload = await completion_request(request)
    engine = request.app.state.engine
    row_id = await run_in_threadpool(begin_usage, request, identity, payload["model"])
    started = monotonic()
    try:
        response = await request.app.state.litellm.completion(payload)
        if not response.is_success:
            await response.aclose()
            raise ApiProblem(
                502,
                "completion_rejected",
                f"LiteLLM rejected the completion (HTTP {response.status_code}).",
            )
        if payload["stream"]:
            return StreamingResponse(
                stream_completion(response, engine, row_id, started),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
            )
        result = response.json()
        if not isinstance(result, dict) or "error" in result:
            raise ApiProblem(
                502, "litellm_response", "LiteLLM returned an unexpected response."
            )
    except (ApiProblem, ValueError) as error:
        await run_in_threadpool(
            finish_usage,
            engine,
            row_id,
            "failed",
            round((monotonic() - started) * 1000),
            (None, None),
        )
        if isinstance(error, ApiProblem):
            raise
        raise ApiProblem(
            502, "litellm_response", "LiteLLM returned an unexpected response."
        ) from error
    await run_in_threadpool(
        finish_usage,
        engine,
        row_id,
        "success",
        round((monotonic() - started) * 1000),
        tokens(result.get("usage")),
    )
    return result
