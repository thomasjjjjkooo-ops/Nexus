import csv
import io
import json
import platform
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, time
from typing import Annotated, Literal

import psutil
from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from nexus_server.auth import AUTH_ERRORS, Admin, Observe
from nexus_server.db import AuditEvent
from nexus_server.metrics_api import record_host_metric_sample
from nexus_server.problem import NO_CACHE

router = APIRouter(prefix="/api/v1", responses=AUTH_ERRORS)


class Capacity(BaseModel):
    used_bytes: int
    total_bytes: int


class NetworkRate(BaseModel):
    rx_bytes_per_second: int
    tx_bytes_per_second: int


class SystemMetrics(BaseModel):
    sampled_at: datetime
    scope: str
    operating_system: str
    cpu_percent: float | None
    memory: Capacity
    disk: Capacity
    network: NetworkRate | None


class AuditEntry(BaseModel):
    id: int
    at: datetime
    actor: str | None
    action: str
    subject: str | None
    outcome: str


class AuditSearchResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[AuditEntry]


CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
MAX_EXPORT_ROWS = 10_000


def csv_safe_cell(value: str | None) -> str:
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in CSV_FORMULA_PREFIXES:
        return "'" + text
    return text


def _audit_entry(event: AuditEvent) -> AuditEntry:
    return AuditEntry(
        id=event.id,
        at=datetime.fromtimestamp(event.at, UTC),
        actor=event.actor,
        action=event.action,
        subject=event.subject,
        outcome=event.outcome,
    )


def _audit_conditions(
    *,
    actor: str | None = None,
    action_prefix: str | None = None,
    outcome: str | None = None,
    q: str | None = None,
    since: int | None = None,
    until: int | None = None,
) -> list:
    conditions = []
    if actor:
        conditions.append(AuditEvent.actor.ilike(f"%{actor.strip()}%"))
    if action_prefix:
        conditions.append(AuditEvent.action.startswith(action_prefix.strip()))
    if outcome:
        conditions.append(AuditEvent.outcome == outcome.strip())
    if since is not None:
        conditions.append(AuditEvent.at >= since)
    if until is not None:
        conditions.append(AuditEvent.at <= until)
    if q:
        needle = f"%{q.strip()}%"
        conditions.append(
            or_(
                AuditEvent.actor.ilike(needle),
                AuditEvent.action.ilike(needle),
                AuditEvent.subject.ilike(needle),
                AuditEvent.outcome.ilike(needle),
            )
        )
    return conditions


@router.get("/system/status", operation_id="getSystemStatus")
def system_status(request: Request, _admin: Observe) -> SystemMetrics:
    settings = request.app.state.settings
    url = make_url(settings.database_url)
    disk_path = Path.cwd()
    if url.get_backend_name() == "sqlite" and url.database not in (
        "",
        None,
        ":memory:",
    ):
        disk_path = Path(url.database).resolve().parent
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage(str(disk_path))
    network_before = psutil.net_io_counters()
    started = monotonic()
    cpu = psutil.cpu_percent(interval=0.15)
    network_after = psutil.net_io_counters()
    elapsed = monotonic() - started
    network = None
    if network_before is not None and network_after is not None:
        network = NetworkRate(
            rx_bytes_per_second=round(
                max(0, network_after.bytes_recv - network_before.bytes_recv) / elapsed
            ),
            tx_bytes_per_second=round(
                max(0, network_after.bytes_sent - network_before.bytes_sent) / elapsed
            ),
        )
    metrics = SystemMetrics(
        sampled_at=datetime.now(UTC),
        scope=settings.runtime_scope,
        operating_system=platform.system(),
        cpu_percent=cpu,
        memory=Capacity(
            used_bytes=memory.total - memory.available, total_bytes=memory.total
        ),
        disk=Capacity(used_bytes=disk.used, total_bytes=disk.total),
        network=network,
    )
    mem_pct = (
        round(((memory.total - memory.available) / memory.total) * 100.0, 2)
        if memory.total > 0
        else None
    )
    disk_pct = round((disk.used / disk.total) * 100.0, 2) if disk.total > 0 else None
    with suppress(Exception):
        record_host_metric_sample(
            request.app.state.engine,
            settings.database_url,
            min_gap_seconds=30,
            cpu_percent=cpu,
            memory_percent=mem_pct,
            disk_percent=disk_pct,
            net_rx_bytes=network.rx_bytes_per_second if network else None,
            net_tx_bytes=network.tx_bytes_per_second if network else None,
        )
    return metrics


@router.get("/audit", operation_id="listAuditEvents")
def audit_events(
    request: Request,
    _admin: Admin,
    actor: Annotated[str | None, Query(max_length=64)] = None,
    action_prefix: Annotated[str | None, Query(max_length=48)] = None,
    outcome: Annotated[
        Literal["success", "failed", "denied", "pending"] | None, Query()
    ] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    since: Annotated[int | None, Query(ge=0)] = None,
    until: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[AuditEntry]:
    conditions = _audit_conditions(
        actor=actor,
        action_prefix=action_prefix,
        outcome=outcome,
        q=q,
        since=since,
        until=until,
    )
    with Session(request.app.state.engine) as database:
        stmt = (
            select(AuditEvent)
            .where(*conditions)
            .order_by(AuditEvent.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return [_audit_entry(event) for event in database.scalars(stmt)]


@router.get("/audit/search", operation_id="searchAuditEvents")
def search_audit_events(
    request: Request,
    _admin: Admin,
    actor: Annotated[str | None, Query(max_length=64)] = None,
    action_prefix: Annotated[str | None, Query(max_length=48)] = None,
    outcome: Annotated[
        Literal["success", "failed", "denied", "pending"] | None, Query()
    ] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    since: Annotated[int | None, Query(ge=0)] = None,
    until: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditSearchResponse:
    conditions = _audit_conditions(
        actor=actor,
        action_prefix=action_prefix,
        outcome=outcome,
        q=q,
        since=since,
        until=until,
    )
    with Session(request.app.state.engine) as database:
        total = (
            database.scalar(select(func.count(AuditEvent.id)).where(*conditions)) or 0
        )
        rows = database.scalars(
            select(AuditEvent)
            .where(*conditions)
            .order_by(AuditEvent.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return AuditSearchResponse(
            total=int(total),
            limit=limit,
            offset=offset,
            items=[_audit_entry(event) for event in rows],
        )


@router.get("/audit/export", operation_id="exportAuditEvents")
def export_audit_events(
    request: Request,
    admin: Admin,
    export_format: Annotated[Literal["json", "csv"], Query(alias="format")] = "csv",
    actor: Annotated[str | None, Query(max_length=64)] = None,
    action_prefix: Annotated[str | None, Query(max_length=48)] = None,
    outcome: Annotated[
        Literal["success", "failed", "denied", "pending"] | None, Query()
    ] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    since: Annotated[int | None, Query(ge=0)] = None,
    until: Annotated[int | None, Query(ge=0)] = None,
) -> Response:
    conditions = _audit_conditions(
        actor=actor,
        action_prefix=action_prefix,
        outcome=outcome,
        q=q,
        since=since,
        until=until,
    )
    with Session(request.app.state.engine) as database:
        rows = database.scalars(
            select(AuditEvent)
            .where(*conditions)
            .order_by(AuditEvent.id.desc())
            .limit(MAX_EXPORT_ROWS)
        ).all()
        entries = [_audit_entry(event) for event in rows]
        database.add(
            AuditEvent(
                at=int(time()),
                actor=admin.username,
                action="audit.export",
                subject=export_format,
                outcome="success",
            )
        )
        database.commit()

    headers = {
        **NO_CACHE,
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'attachment; filename="nexus-audit.{export_format}"',
    }
    if export_format == "json":
        payload = json.dumps(
            [entry.model_dump(mode="json") for entry in entries],
            ensure_ascii=False,
            indent=2,
        )
        return Response(
            content=payload,
            media_type="application/json; charset=utf-8",
            headers=headers,
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["id", "at", "actor", "action", "subject", "outcome"])
    for entry in entries:
        writer.writerow(
            [
                entry.id,
                entry.at.isoformat(),
                csv_safe_cell(entry.actor),
                csv_safe_cell(entry.action),
                csv_safe_cell(entry.subject),
                csv_safe_cell(entry.outcome),
            ]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )
