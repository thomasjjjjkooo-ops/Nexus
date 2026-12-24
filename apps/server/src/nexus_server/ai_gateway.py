import json
import logging
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from secrets import token_urlsafe
from time import monotonic, time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from anyio import CancelScope
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from httpx2 import HTTPError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header, token_digest
from nexus_server.db import AiClientKey, AiModel, AiProvider, AiUsage
from nexus_server.domain_types import ProviderKind
from nexus_server.network import WebURL, gateway_json
from nexus_server.problem import ApiProblem

logger = logging.getLogger(__name__)
admin_router = APIRouter(prefix="/api/v1/ai", responses=AUTH_ERRORS)
gateway_router = APIRouter(prefix="/llm/v1")
WRITE = [Depends(require_write_header)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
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


ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def normalize_fallbacks(values: list[str], self_name: str | None = None) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = raw.strip()
        if not item:
            continue
        if not ALIAS_PATTERN.fullmatch(item):
            raise ValueError(f"Invalid fallback model alias: {item}")
        if self_name and item == self_name:
            raise ValueError("A model cannot list itself as a fallback.")
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


class ModelInput(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    provider_id: UUID
    upstream_name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$")
    input_price_per_1m: float | None = Field(default=None, ge=0, le=10000)
    output_price_per_1m: float | None = Field(default=None, ge=0, le=10000)
    fallback_models: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("fallback_models")
    @classmethod
    def check_fallbacks(cls, value: list[str]) -> list[str]:
        return normalize_fallbacks(value)


class ModelUpdate(BaseModel):
    input_price_per_1m: float | None = Field(default=None, ge=0, le=10000)
    output_price_per_1m: float | None = Field(default=None, ge=0, le=10000)
    fallback_models: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("fallback_models")
    @classmethod
    def check_fallbacks(cls, value: list[str]) -> list[str]:
        return normalize_fallbacks(value)


class ModelView(ModelInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID


class NewKey(BaseModel):
    name: Name
    daily_token_limit: int | None = Field(default=None, ge=1, le=10_000_000_000)
    monthly_token_limit: int | None = Field(default=None, ge=1, le=100_000_000_000)
    daily_budget_usd: float | None = Field(default=None, gt=0, le=1_000_000)
    monthly_budget_usd: float | None = Field(default=None, gt=0, le=10_000_000)


class KeyUpdate(BaseModel):
    name: Name | None = None
    daily_token_limit: int | None = Field(default=None, ge=1, le=10_000_000_000)
    monthly_token_limit: int | None = Field(default=None, ge=1, le=100_000_000_000)
    daily_budget_usd: float | None = Field(default=None, gt=0, le=1_000_000)
    monthly_budget_usd: float | None = Field(default=None, gt=0, le=10_000_000)


class KeyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    created_at: int
    revoked_at: int | None
    daily_token_limit: int | None = None
    monthly_token_limit: int | None = None
    daily_budget_usd: float | None = None
    monthly_budget_usd: float | None = None
    daily_tokens_used: int = 0
    monthly_tokens_used: int = 0
    daily_cost_usd: float = 0.0
    monthly_cost_usd: float = 0.0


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
    fallback_count: int = 0
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float = 0.0
    mean_duration_ms: float | None
    mean_first_token_ms: float | None


class UsageTrendBucket(BaseModel):
    bucket_start: int
    label: str
    requests: int
    failures: int
    fallbacks: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


class ModelCostSummary(BaseModel):
    model: str
    requests: int
    fallbacks: int
    tokens: int
    estimated_cost_usd: float


class UsageTrendsView(BaseModel):
    window: Literal["24h", "7d", "30d"]
    total_requests: int
    total_failures: int
    total_fallbacks: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost_usd: float
    buckets: list[UsageTrendBucket]
    by_model: list[ModelCostSummary]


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
    base = allowed_base(request, payload.api_base) if payload.api_base else None
    if (item.kind, item.api_base) != (payload.kind, base):
        item.credential = None
    item.name = payload.name
    item.kind = payload.kind
    item.api_base = base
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
        # Registry edits are serialized by ai_registry_lock. Release the SQLite
        # transaction before contacting LiteLLM to register replacement routes.
        db.commit()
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
            db.rollback()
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


def estimate_cost_usd(
    input_tokens: int | None,
    output_tokens: int | None,
    input_price_per_1m: float | None,
    output_price_per_1m: float | None,
) -> float | None:
    if input_price_per_1m is None and output_price_per_1m is None:
        return None
    if input_tokens is None and output_tokens is None:
        return None
    total = (
        (input_tokens or 0) * (input_price_per_1m or 0.0)
        + (output_tokens or 0) * (output_price_per_1m or 0.0)
    ) / 1_000_000.0
    return round(total, 8)


def utc_window_starts(now: int) -> tuple[int, int]:
    dt = datetime.fromtimestamp(now, tz=UTC)
    day_start = int(dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    month_start = int(
        dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    )
    return day_start, month_start


def validate_model_fallbacks(aliases: list[str], self_name: str) -> list[str]:
    try:
        return normalize_fallbacks(aliases, self_name=self_name)
    except ValueError as error:
        raise ApiProblem(422, "invalid_request", str(error)) from error


@admin_router.post(
    "/models", operation_id="registerAiModel", status_code=201, dependencies=WRITE
)
def add_model(payload: ModelInput, request: Request, admin: Admin) -> ModelView:
    engine = request.app.state.engine
    broker = request.app.state.litellm
    fallbacks = validate_model_fallbacks(payload.fallback_models, payload.name)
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
                    input_price_per_1m=payload.input_price_per_1m,
                    output_price_per_1m=payload.output_price_per_1m,
                    fallback_models=fallbacks,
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


@admin_router.put(
    "/models/{identity}",
    operation_id="updateAiModel",
    dependencies=WRITE,
)
def update_model(
    identity: UUID, payload: ModelUpdate, request: Request, admin: Admin
) -> ModelView:
    with (
        request.app.state.ai_registry_lock,
        Session(request.app.state.engine, expire_on_commit=False) as db,
    ):
        item = find_model(db, identity)
        fallbacks = validate_model_fallbacks(payload.fallback_models, item.name)
        item.input_price_per_1m = payload.input_price_per_1m
        item.output_price_per_1m = payload.output_price_per_1m
        item.fallback_models = fallbacks
        db.add(audit_event(admin.username, "ai.model.update", item.name))
        commit(db)
        return ModelView.model_validate(item)


@admin_router.delete(
    "/models/{identity}",
    operation_id="deleteAiModel",
    status_code=204,
    dependencies=WRITE,
)
def remove_model(identity: UUID, request: Request, admin: Admin) -> Response:
    with (
        request.app.state.ai_registry_lock,
        Session(request.app.state.engine, expire_on_commit=False) as db,
    ):
        item = find_model(db, identity)
        db.commit()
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


def _key_usage_totals(
    db: Session, since: int, key_id: str | None = None
) -> dict[str, tuple[int, float]]:
    stmt = (
        select(
            AiUsage.key_id,
            func.sum(
                func.coalesce(AiUsage.input_tokens, 0)
                + func.coalesce(AiUsage.output_tokens, 0)
            ),
            func.sum(func.coalesce(AiUsage.estimated_cost_usd, 0.0)),
        )
        .where(AiUsage.at >= since)
        .group_by(AiUsage.key_id)
    )
    if key_id is not None:
        stmt = stmt.where(AiUsage.key_id == key_id)
    return {
        kid: (int(tok or 0), round(float(cost or 0.0), 6))
        for kid, tok, cost in db.execute(stmt)
    }


def _build_key_view(
    item: AiClientKey,
    daily: dict[str, tuple[int, float]],
    monthly: dict[str, tuple[int, float]],
) -> KeyView:
    d_tok, d_cost = daily.get(item.id, (0, 0.0))
    m_tok, m_cost = monthly.get(item.id, (0, 0.0))
    return KeyView(
        id=item.id,
        name=item.name,
        created_at=item.created_at,
        revoked_at=item.revoked_at,
        daily_token_limit=item.daily_token_limit,
        monthly_token_limit=item.monthly_token_limit,
        daily_budget_usd=item.daily_budget_usd,
        monthly_budget_usd=item.monthly_budget_usd,
        daily_tokens_used=d_tok,
        monthly_tokens_used=m_tok,
        daily_cost_usd=d_cost,
        monthly_cost_usd=m_cost,
    )


@admin_router.get("/keys", operation_id="listAiClientKeys")
def keys(request: Request, _admin: Admin) -> list[KeyView]:
    now = int(time())
    day_start, month_start = utc_window_starts(now)
    with Session(request.app.state.engine) as db:
        daily = _key_usage_totals(db, day_start)
        monthly = _key_usage_totals(db, month_start)
        return [
            _build_key_view(item, daily, monthly)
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
            daily_token_limit=payload.daily_token_limit,
            monthly_token_limit=payload.monthly_token_limit,
            daily_budget_usd=payload.daily_budget_usd,
            monthly_budget_usd=payload.monthly_budget_usd,
        )
        db.add(item)
        db.add(audit_event(admin.username, "ai.key.create", item.name))
        commit(db)
        return IssuedKey(**_build_key_view(item, {}, {}).model_dump(), key=secret)


@admin_router.put(
    "/keys/{identity}",
    operation_id="updateAiClientKey",
    dependencies=WRITE,
)
def update_key(
    identity: UUID, payload: KeyUpdate, request: Request, admin: Admin
) -> KeyView:
    now = int(time())
    day_start, month_start = utc_window_starts(now)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        item = db.get(AiClientKey, str(identity))
        if item is None:
            raise ApiProblem(404, "key_missing", "The application key does not exist.")
        if payload.name is not None:
            item.name = payload.name
        item.daily_token_limit = payload.daily_token_limit
        item.monthly_token_limit = payload.monthly_token_limit
        item.daily_budget_usd = payload.daily_budget_usd
        item.monthly_budget_usd = payload.monthly_budget_usd
        db.add(audit_event(admin.username, "ai.key.update", item.name))
        commit(db)
        daily = _key_usage_totals(db, day_start, item.id)
        monthly = _key_usage_totals(db, month_start, item.id)
        return _build_key_view(item, daily, monthly)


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
                func.count(AiUsage.id).filter(AiUsage.fallback_used.is_(True)),
                func.sum(AiUsage.input_tokens),
                func.sum(AiUsage.output_tokens),
                func.sum(func.coalesce(AiUsage.estimated_cost_usd, 0.0)),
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
                fallback_count=fallback_count or 0,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                estimated_cost_usd=round(float(cost or 0.0), 6),
                mean_duration_ms=duration,
                mean_first_token_ms=first,
            )
            for identity, client, model, requests, failures, fallback_count, input_tokens, output_tokens, cost, duration, first in rows
        ]


@admin_router.get("/usage/trends", operation_id="getAiUsageTrends")
def usage_trends(
    request: Request,
    _admin: Admin,
    window: Literal["24h", "7d", "30d"] = Query(default="7d"),
) -> UsageTrendsView:
    now = int(time())
    if window == "24h":
        step = 3600
        count = 24
        anchor = now - (now % 3600)
        start = anchor - (count - 1) * step
    elif window == "7d":
        step = 86400
        count = 7
        anchor = now - (now % 86400)
        start = anchor - (count - 1) * step
    else:
        step = 86400
        count = 30
        anchor = now - (now % 86400)
        start = anchor - (count - 1) * step

    bucket_map: dict[int, dict[str, int | float]] = {}
    for index in range(count):
        ts = start + index * step
        bucket_map[ts] = {
            "requests": 0,
            "failures": 0,
            "fallbacks": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cost": 0.0,
        }

    model_map: dict[str, dict[str, int | float]] = {}
    total_requests = 0
    total_failures = 0
    total_fallbacks = 0
    total_input = 0
    total_output = 0
    total_cost = 0.0

    with Session(request.app.state.engine) as db:
        rows = db.scalars(select(AiUsage).where(AiUsage.at >= start)).all()

    for row in rows:
        b_ts = start + ((row.at - start) // step) * step
        if b_ts < start:
            continue
        if b_ts > anchor:
            b_ts = anchor
        bucket = bucket_map.get(b_ts)
        if bucket is None:
            continue
        is_fail = 1 if row.outcome in ("failed", "aborted") else 0
        is_fb = 1 if row.fallback_used else 0
        in_tok = int(row.input_tokens or 0)
        out_tok = int(row.output_tokens or 0)
        cost = float(row.estimated_cost_usd or 0.0)

        bucket["requests"] = int(bucket["requests"]) + 1
        bucket["failures"] = int(bucket["failures"]) + is_fail
        bucket["fallbacks"] = int(bucket["fallbacks"]) + is_fb
        bucket["input_tokens"] = int(bucket["input_tokens"]) + in_tok
        bucket["output_tokens"] = int(bucket["output_tokens"]) + out_tok
        bucket["cost"] = float(bucket["cost"]) + cost

        model_key = row.served_model or row.model
        m_entry = model_map.setdefault(
            model_key, {"requests": 0, "fallbacks": 0, "tokens": 0, "cost": 0.0}
        )
        m_entry["requests"] = int(m_entry["requests"]) + 1
        m_entry["fallbacks"] = int(m_entry["fallbacks"]) + is_fb
        m_entry["tokens"] = int(m_entry["tokens"]) + in_tok + out_tok
        m_entry["cost"] = float(m_entry["cost"]) + cost

        total_requests += 1
        total_failures += is_fail
        total_fallbacks += is_fb
        total_input += in_tok
        total_output += out_tok
        total_cost += cost

    buckets = [
        UsageTrendBucket(
            bucket_start=ts,
            label=(
                datetime.fromtimestamp(ts, tz=UTC).strftime("%H:00")
                if window == "24h"
                else datetime.fromtimestamp(ts, tz=UTC).strftime("%m-%d")
            ),
            requests=int(data["requests"]),
            failures=int(data["failures"]),
            fallbacks=int(data["fallbacks"]),
            input_tokens=int(data["input_tokens"]),
            output_tokens=int(data["output_tokens"]),
            estimated_cost_usd=round(float(data["cost"]), 6),
        )
        for ts, data in sorted(bucket_map.items())
    ]
    by_model = [
        ModelCostSummary(
            model=name,
            requests=int(data["requests"]),
            fallbacks=int(data["fallbacks"]),
            tokens=int(data["tokens"]),
            estimated_cost_usd=round(float(data["cost"]), 6),
        )
        for name, data in sorted(
            model_map.items(),
            key=lambda item: (
                -float(item[1]["cost"]),
                -int(item[1]["tokens"]),
                item[0],
            ),
        )
    ]
    return UsageTrendsView(
        window=window,
        total_requests=total_requests,
        total_failures=total_failures,
        total_fallbacks=total_fallbacks,
        total_input_tokens=total_input,
        total_output_tokens=total_output,
        total_cost_usd=round(total_cost, 6),
        buckets=buckets,
        by_model=by_model,
    )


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
        payload = gateway_json(data)
    except (ValueError, RecursionError) as error:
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


def begin_usage(
    request: Request, key: str, alias: str
) -> tuple[int, list[str], dict[str, tuple[float | None, float | None]]]:
    with (
        request.app.state.ai_usage_lock,
        Session(request.app.state.engine, expire_on_commit=False) as db,
    ):
        route = db.execute(
            select(AiModel, AiProvider.api_base)
            .join(AiProvider, AiModel.provider_id == AiProvider.id)
            .where(AiModel.name == alias)
        ).first()
        if route is None:
            raise ApiProblem(
                404, "model_missing", "The model alias is not registered in Nexus."
            )
        primary_model, primary_base = route
        ai_targets = request.app.state.settings.ai_targets
        if primary_base and primary_base not in ai_targets:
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
        if count is not None and count >= REQUESTS_PER_MINUTE:
            raise ApiProblem(
                429,
                "gateway_rate_limit",
                "This application has reached its request limit.",
            )

        key_row = db.get(AiClientKey, key)
        if key_row is not None and any(
            limit is not None
            for limit in (
                key_row.daily_token_limit,
                key_row.monthly_token_limit,
                key_row.daily_budget_usd,
                key_row.monthly_budget_usd,
            )
        ):
            day_start, month_start = utc_window_starts(now)
            d_tok, d_cost = _key_usage_totals(db, day_start, key).get(key, (0, 0.0))
            m_tok, m_cost = _key_usage_totals(db, month_start, key).get(key, (0, 0.0))
            if (
                key_row.daily_token_limit is not None
                and d_tok >= key_row.daily_token_limit
            ):
                raise ApiProblem(
                    429,
                    "ai_quota_exceeded",
                    "This application key has reached its daily token quota.",
                )
            if (
                key_row.monthly_token_limit is not None
                and m_tok >= key_row.monthly_token_limit
            ):
                raise ApiProblem(
                    429,
                    "ai_quota_exceeded",
                    "This application key has reached its monthly token quota.",
                )
            if (
                key_row.daily_budget_usd is not None
                and d_cost >= key_row.daily_budget_usd
            ):
                raise ApiProblem(
                    402,
                    "ai_budget_exceeded",
                    "This application key has reached its daily USD budget.",
                )
            if (
                key_row.monthly_budget_usd is not None
                and m_cost >= key_row.monthly_budget_usd
            ):
                raise ApiProblem(
                    402,
                    "ai_budget_exceeded",
                    "This application key has reached its monthly USD budget.",
                )

        candidates = [alias]
        pricing: dict[str, tuple[float | None, float | None]] = {
            alias: (primary_model.input_price_per_1m, primary_model.output_price_per_1m)
        }
        raw_fallbacks = primary_model.fallback_models or []
        if raw_fallbacks:
            fb_rows = db.execute(
                select(AiModel, AiProvider.api_base)
                .join(AiProvider, AiModel.provider_id == AiProvider.id)
                .where(AiModel.name.in_(raw_fallbacks))
            ).all()
            fb_lookup = {m.name: (m, base) for m, base in fb_rows}
            for fb_name in raw_fallbacks:
                if fb_name in pricing or fb_name not in fb_lookup:
                    continue
                fb_model, fb_base = fb_lookup[fb_name]
                if fb_base and fb_base not in ai_targets:
                    continue
                candidates.append(fb_name)
                pricing[fb_name] = (
                    fb_model.input_price_per_1m,
                    fb_model.output_price_per_1m,
                )

        row = AiUsage(
            key_id=key,
            model=alias,
            served_model=alias,
            fallback_used=False,
            at=now,
            outcome="pending",
        )
        db.add(row)
        db.commit()
        return row.id, candidates, pricing


def finish_usage(
    engine,
    row_id: int,
    outcome: str,
    elapsed: int,
    counts: tuple[int | None, int | None],
    first: int | None = None,
    served_model: str | None = None,
    fallback_used: bool = False,
    pricing: tuple[float | None, float | None] | None = None,
) -> None:
    try:
        with Session(engine) as db:
            row = db.get(AiUsage, row_id)
            if row is None:
                return
            row.duration_ms = elapsed
            row.first_token_ms = first
            row.outcome = outcome
            row.input_tokens, row.output_tokens = counts
            if served_model is not None:
                row.served_model = served_model
            row.fallback_used = fallback_used
            if pricing is not None:
                row.estimated_cost_usd = estimate_cost_usd(
                    counts[0], counts[1], pricing[0], pricing[1]
                )
            db.commit()
    except SQLAlchemyError:
        logger.warning("An AI usage row could not be finalized.")


async def stream_completion(
    response,
    engine,
    row_id: int,
    started: float,
    served_model: str,
    fallback_used: bool,
    pricing: tuple[float | None, float | None] | None,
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
    except (HTTPError, ValueError, TypeError, AttributeError, RecursionError):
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
                    served_model,
                    fallback_used,
                    pricing,
                )


@gateway_router.post("/chat/completions", operation_id="gatewayChatCompletion")
async def chat(request: Request, identity: ClientIdentity):
    payload = await completion_request(request)
    engine = request.app.state.engine
    primary_alias = payload["model"]
    row_id, candidates, pricing_map = await run_in_threadpool(
        begin_usage, request, identity, primary_alias
    )
    started = monotonic()
    last_error: ApiProblem | None = None

    for index, candidate in enumerate(candidates):
        fallback_used = index > 0
        attempt_payload = (
            payload if candidate == primary_alias else {**payload, "model": candidate}
        )
        response = None
        try:
            response = await request.app.state.litellm.completion(attempt_payload)
            if not response.is_success:
                status_code = response.status_code
                await response.aclose()
                last_error = ApiProblem(
                    502,
                    "completion_rejected",
                    f"LiteLLM rejected the completion (HTTP {status_code}).",
                )
                if index + 1 < len(candidates):
                    logger.warning(
                        "Gateway model %s failed (HTTP %s); trying fallback %s.",
                        candidate,
                        status_code,
                        candidates[index + 1],
                    )
                continue

            if payload["stream"]:
                headers = {
                    "Cache-Control": "no-store",
                    "X-Accel-Buffering": "no",
                    "X-Nexus-Served-Model": candidate,
                }
                if fallback_used:
                    headers["X-Nexus-Fallback-Used"] = "1"
                return StreamingResponse(
                    stream_completion(
                        response,
                        engine,
                        row_id,
                        started,
                        candidate,
                        fallback_used,
                        pricing_map.get(candidate),
                    ),
                    media_type="text/event-stream",
                    headers=headers,
                )

            result = response.json()
            if not isinstance(result, dict) or "error" in result:
                last_error = ApiProblem(
                    502, "litellm_response", "LiteLLM returned an unexpected response."
                )
                if index + 1 < len(candidates):
                    logger.warning(
                        "Gateway model %s returned invalid payload; trying fallback %s.",
                        candidate,
                        candidates[index + 1],
                    )
                continue

            headers = {"X-Nexus-Served-Model": candidate}
            if fallback_used:
                headers["X-Nexus-Fallback-Used"] = "1"
            reply = JSONResponse(content=result, headers=headers)
            await run_in_threadpool(
                finish_usage,
                engine,
                row_id,
                "success",
                round((monotonic() - started) * 1000),
                tokens(result.get("usage")),
                None,
                candidate,
                fallback_used,
                pricing_map.get(candidate),
            )
            return reply

        except ApiProblem as error:
            if response is not None:
                await response.aclose()
            last_error = error
            if index + 1 < len(candidates):
                logger.warning(
                    "Gateway model %s errored (%s); trying fallback %s.",
                    candidate,
                    error.code,
                    candidates[index + 1],
                )
        except (ValueError, RecursionError) as error:
            if response is not None:
                await response.aclose()
            last_error = ApiProblem(
                502, "litellm_response", "LiteLLM returned an unexpected response."
            )
            if index + 1 < len(candidates):
                logger.warning(
                    "Gateway model %s returned non-JSON (%s); trying fallback %s.",
                    candidate,
                    type(error).__name__,
                    candidates[index + 1],
                )

    await run_in_threadpool(
        finish_usage,
        engine,
        row_id,
        "failed",
        round((monotonic() - started) * 1000),
        (None, None),
        None,
        primary_alias,
        len(candidates) > 1,
        None,
    )
    raise last_error or ApiProblem(
        502, "litellm_response", "LiteLLM returned an unexpected response."
    )
