"""FastAPI router for alert notification channels, rules, evaluation, and deliveries."""

from datetime import UTC, datetime
from time import time
from typing import Annotated, Literal, cast
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.access import Capability
from nexus_server.adapters.notifications import ChannelKind
from nexus_server.alerts import DEFAULT_THRESHOLDS, AlertEventType
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, Observe, require_write_header
from nexus_server.db import AlertChannel, AlertDelivery, AlertRule
from nexus_server.problem import ApiProblem, ErrorResponse

router = APIRouter(
    prefix="/api/v1/alerts",
    responses=AUTH_ERRORS
    | {
        403: {"model": ErrorResponse, "description": "Forbidden or target not allowed"},
        404: {"model": ErrorResponse, "description": "Alert resource not found"},
        409: {"model": ErrorResponse, "description": "Alert resource conflict"},
    },
)
WRITE = [Depends(require_write_header)]

ChannelName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
RuleName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
TargetFilter = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]


class AlertChannelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ChannelName
    kind: ChannelKind
    target: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)
    ]
    config: dict[str, str | int | float | bool | list[str]] = Field(
        default_factory=dict
    )
    secret: str | None = Field(default=None, max_length=4096)
    clear_secret: bool = False
    enabled: bool = True


class AlertChannelView(BaseModel):
    id: UUID
    name: str
    kind: ChannelKind
    target: str
    config: dict[str, object]
    has_secret: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


class AlertRuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RuleName
    event_type: AlertEventType
    channel_id: UUID
    enabled: bool = True
    target_filter: TargetFilter | None = None
    threshold: float | None = Field(default=None, ge=0.0, le=100000.0)
    cooldown_seconds: int = Field(default=300, ge=0, le=86400)
    silence_during_maintenance: bool = True


class AlertRuleView(BaseModel):
    id: UUID
    name: str
    event_type: AlertEventType
    channel_id: UUID
    channel_name: str
    enabled: bool
    target_filter: str | None
    threshold: float | None
    cooldown_seconds: int
    silence_during_maintenance: bool
    last_triggered_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AlertDeliveryView(BaseModel):
    id: UUID
    rule_id: UUID | None
    channel_id: UUID | None
    channel_name: str
    event_type: str
    severity: Literal["info", "warning", "critical"]
    subject: str
    summary: str
    status: Literal["sent", "failed", "suppressed"]
    error: str | None
    created_at: datetime


class AlertsOverview(BaseModel):
    channels: list[AlertChannelView]
    rules: list[AlertRuleView]
    deliveries: list[AlertDeliveryView]
    allowed_targets: list[str]
    allowed_smtp_hosts: list[str]
    vault_enabled: bool


class AlertEvaluationResult(BaseModel):
    triggered: int
    suppressed: int
    failed: int
    evaluated_at: datetime


def _dt(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, UTC) if ts is not None else None


def _channel_config(
    request: Request, payload: AlertChannelInput, previous: AlertChannel | None = None
) -> dict[str, object]:
    config: dict[str, object] = dict(payload.config)
    # These two fields are server-owned. Clients can replace a token but cannot
    # supply ciphertext or cause the server to echo an existing credential.
    config.pop("access_token_encrypted", None)
    config.pop("has_access_token", None)
    token = config.pop("access_token", None)
    if payload.kind == "dingtalk":
        vault = request.app.state.ai_vault
        if token is None and previous is not None:
            old = previous.config or {}
            if encrypted := old.get("access_token_encrypted"):
                config["access_token_encrypted"] = encrypted
            else:
                token = old.get("access_token")
        if token:
            if not isinstance(token, str) or len(token) > 4096:
                raise ApiProblem(422, "invalid_alert_token", "Invalid access token.")
            config["access_token_encrypted"] = vault.seal(token)
    return config


def _channel_view(row: AlertChannel, *, admin: bool = True) -> AlertChannelView:
    config = dict(row.config or {})
    legacy_token = config.pop("access_token", None)
    encrypted_token = config.pop("access_token_encrypted", None)
    if row.kind == "dingtalk":
        config["has_access_token"] = bool(encrypted_token or legacy_token)
    return AlertChannelView(
        id=UUID(row.id),
        name=row.name,
        kind=cast(ChannelKind, row.kind),
        target=row.target if admin else "",
        config=config if admin else {},
        has_secret=row.secret_encrypted is not None,
        enabled=row.enabled,
        created_at=datetime.fromtimestamp(row.created_at, UTC),
        updated_at=datetime.fromtimestamp(row.updated_at, UTC),
    )


def _rule_view(row: AlertRule, channel_name: str) -> AlertRuleView:
    return AlertRuleView(
        id=UUID(row.id),
        name=row.name,
        event_type=cast(AlertEventType, row.event_type),
        channel_id=UUID(row.channel_id),
        channel_name=channel_name,
        enabled=row.enabled,
        target_filter=row.target_filter,
        threshold=row.threshold,
        cooldown_seconds=row.cooldown_seconds,
        silence_during_maintenance=row.silence_during_maintenance,
        last_triggered_at=_dt(row.last_triggered_at),
        created_at=datetime.fromtimestamp(row.created_at, UTC),
        updated_at=datetime.fromtimestamp(row.updated_at, UTC),
    )


def _delivery_view(row: AlertDelivery) -> AlertDeliveryView:
    return AlertDeliveryView(
        id=UUID(row.id),
        rule_id=UUID(row.rule_id) if row.rule_id else None,
        channel_id=UUID(row.channel_id) if row.channel_id else None,
        channel_name=row.channel_name,
        event_type=row.event_type,
        severity=cast(Literal["info", "warning", "critical"], row.severity),
        subject=row.subject,
        summary=row.summary,
        status=cast(Literal["sent", "failed", "suppressed"], row.status),
        error=row.error,
        created_at=datetime.fromtimestamp(row.created_at, UTC),
    )


@router.get("", operation_id="getAlertsOverview")
def get_alerts_overview(
    request: Request,
    observer: Observe,
    limit: int = Query(default=50, ge=1, le=200),
) -> AlertsOverview:
    with Session(request.app.state.engine) as database:
        channels = list(
            database.scalars(
                select(AlertChannel).order_by(AlertChannel.name, AlertChannel.id)
            )
        )
        channel_names = {item.id: item.name for item in channels}
        rules = list(
            database.scalars(select(AlertRule).order_by(AlertRule.name, AlertRule.id))
        )
        deliveries = list(
            database.scalars(
                select(AlertDelivery)
                .order_by(AlertDelivery.created_at.desc(), AlertDelivery.id.desc())
                .limit(limit)
            )
        )
    settings = request.app.state.settings
    admin = observer.can(Capability.ADMIN)
    return AlertsOverview(
        channels=[_channel_view(item, admin=admin) for item in channels],
        rules=[
            _rule_view(item, channel_names.get(item.channel_id, "")) for item in rules
        ],
        deliveries=[_delivery_view(item) for item in deliveries],
        allowed_targets=sorted(settings.alert_targets) if admin else [],
        allowed_smtp_hosts=sorted(settings.alert_smtp_hosts) if admin else [],
        vault_enabled=request.app.state.ai_vault.enabled,
    )


@router.post(
    "/channels",
    status_code=201,
    operation_id="createAlertChannel",
    dependencies=WRITE,
)
def create_alert_channel(
    payload: AlertChannelInput, request: Request, admin: Admin
) -> AlertChannelView:
    target = request.app.state.notifications.verify_allowed(
        payload.kind, payload.target
    )
    encrypted = (
        request.app.state.ai_vault.seal(payload.secret) if payload.secret else None
    )
    now = int(time())
    row = AlertChannel(
        id=str(uuid4()),
        name=payload.name,
        kind=payload.kind,
        target=target,
        config=_channel_config(request, payload),
        secret_encrypted=encrypted,
        enabled=payload.enabled,
        created_at=now,
        updated_at=now,
    )
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        database.add(row)
        database.add(audit_event(admin.username, "alert.channel.create", row.id))
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            raise ApiProblem(
                409,
                "alert_channel_conflict",
                "An alert channel with that name already exists.",
            ) from None
    return _channel_view(row)


@router.put(
    "/channels/{channel_id}",
    operation_id="updateAlertChannel",
    dependencies=WRITE,
)
def update_alert_channel(
    channel_id: UUID, payload: AlertChannelInput, request: Request, admin: Admin
) -> AlertChannelView:
    target = request.app.state.notifications.verify_allowed(
        payload.kind, payload.target
    )
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        row = database.get(AlertChannel, str(channel_id))
        if row is None:
            raise ApiProblem(404, "alert_channel_not_found", "Alert channel not found.")
        same_target = (row.kind, row.target) == (payload.kind, target) and (
            payload.kind != "smtp"
            or (row.config or {}).get("username") == payload.config.get("username")
        )
        row.config = _channel_config(request, payload, row if same_target else None)
        row.name = payload.name
        row.kind = payload.kind
        row.target = target
        row.enabled = payload.enabled
        row.updated_at = now
        if payload.clear_secret or (not same_target and not payload.secret):
            row.secret_encrypted = None
        elif payload.secret:
            row.secret_encrypted = request.app.state.ai_vault.seal(payload.secret)
        database.add(audit_event(admin.username, "alert.channel.update", row.id))
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            raise ApiProblem(
                409,
                "alert_channel_conflict",
                "An alert channel with that name already exists.",
            ) from None
    return _channel_view(row)


@router.delete(
    "/channels/{channel_id}",
    status_code=204,
    operation_id="deleteAlertChannel",
    dependencies=WRITE,
)
def delete_alert_channel(channel_id: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        row = database.get(AlertChannel, str(channel_id))
        if row is None:
            raise ApiProblem(404, "alert_channel_not_found", "Alert channel not found.")
        database.delete(row)
        database.add(
            audit_event(admin.username, "alert.channel.delete", str(channel_id))
        )
        database.commit()
    return Response(status_code=204)


@router.post(
    "/channels/{channel_id}/test",
    operation_id="testAlertChannel",
    dependencies=WRITE,
)
def test_alert_channel(
    channel_id: UUID, request: Request, admin: Admin
) -> AlertDeliveryView:
    delivery = request.app.state.alerts.send_test(str(channel_id))
    with Session(request.app.state.engine) as database:
        database.add(
            audit_event(
                admin.username,
                "alert.channel.test",
                str(channel_id),
                outcome="success" if delivery.status == "sent" else "failed",
            )
        )
        database.commit()
    return _delivery_view(delivery)


@router.post(
    "/rules",
    status_code=201,
    operation_id="createAlertRule",
    dependencies=WRITE,
)
def create_alert_rule(
    payload: AlertRuleInput, request: Request, admin: Admin
) -> AlertRuleView:
    now = int(time())
    threshold = (
        payload.threshold
        if payload.threshold is not None
        else DEFAULT_THRESHOLDS[payload.event_type]
    )
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        channel = database.get(AlertChannel, str(payload.channel_id))
        if channel is None:
            raise ApiProblem(404, "alert_channel_not_found", "Alert channel not found.")
        row = AlertRule(
            id=str(uuid4()),
            name=payload.name,
            event_type=payload.event_type,
            channel_id=channel.id,
            enabled=payload.enabled,
            target_filter=payload.target_filter,
            threshold=threshold,
            cooldown_seconds=payload.cooldown_seconds,
            silence_during_maintenance=payload.silence_during_maintenance,
            last_triggered_at=None,
            created_at=now,
            updated_at=now,
        )
        database.add(row)
        database.add(audit_event(admin.username, "alert.rule.create", row.id))
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            raise ApiProblem(
                409,
                "alert_rule_conflict",
                "An alert rule with that name already exists.",
            ) from None
        channel_name = channel.name
    return _rule_view(row, channel_name)


@router.put(
    "/rules/{rule_id}",
    operation_id="updateAlertRule",
    dependencies=WRITE,
)
def update_alert_rule(
    rule_id: UUID, payload: AlertRuleInput, request: Request, admin: Admin
) -> AlertRuleView:
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as database:
        row = database.get(AlertRule, str(rule_id))
        if row is None:
            raise ApiProblem(404, "alert_rule_not_found", "Alert rule not found.")
        channel = database.get(AlertChannel, str(payload.channel_id))
        if channel is None:
            raise ApiProblem(404, "alert_channel_not_found", "Alert channel not found.")
        row.name = payload.name
        row.event_type = payload.event_type
        row.channel_id = channel.id
        row.enabled = payload.enabled
        row.target_filter = payload.target_filter
        row.threshold = payload.threshold
        row.cooldown_seconds = payload.cooldown_seconds
        row.silence_during_maintenance = payload.silence_during_maintenance
        row.updated_at = now
        database.add(audit_event(admin.username, "alert.rule.update", row.id))
        try:
            database.commit()
        except IntegrityError:
            database.rollback()
            raise ApiProblem(
                409,
                "alert_rule_conflict",
                "An alert rule with that name already exists.",
            ) from None
        channel_name = channel.name
    return _rule_view(row, channel_name)


@router.delete(
    "/rules/{rule_id}",
    status_code=204,
    operation_id="deleteAlertRule",
    dependencies=WRITE,
)
def delete_alert_rule(rule_id: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        row = database.get(AlertRule, str(rule_id))
        if row is None:
            raise ApiProblem(404, "alert_rule_not_found", "Alert rule not found.")
        database.delete(row)
        database.add(audit_event(admin.username, "alert.rule.delete", str(rule_id)))
        database.commit()
    return Response(status_code=204)


@router.post("/evaluate", operation_id="evaluateAlerts", dependencies=WRITE)
def evaluate_alerts(request: Request, admin: Admin) -> AlertEvaluationResult:
    now = int(time())
    stats = request.app.state.alerts.evaluate_system_state(now=now)
    with Session(request.app.state.engine) as database:
        database.add(
            audit_event(
                admin.username,
                "alert.evaluate",
                f"{stats.triggered}/{stats.suppressed}/{stats.failed}",
            )
        )
        database.commit()
    return AlertEvaluationResult(
        triggered=stats.triggered,
        suppressed=stats.suppressed,
        failed=stats.failed,
        evaluated_at=datetime.fromtimestamp(now, UTC),
    )


@router.get("/deliveries", operation_id="listAlertDeliveries")
def list_alert_deliveries(
    request: Request,
    _observer: Observe,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AlertDeliveryView]:
    with Session(request.app.state.engine) as database:
        rows = list(
            database.scalars(
                select(AlertDelivery)
                .order_by(AlertDelivery.created_at.desc(), AlertDelivery.id.desc())
                .limit(limit)
            )
        )
    return [_delivery_view(item) for item in rows]
