import platform
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

import psutil
from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from nexus_server.auth import AUTH_ERRORS, Admin, Observe
from nexus_server.db import AuditEvent
from nexus_server.metrics_api import record_host_metric_sample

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
def audit_events(request: Request, _admin: Admin) -> list[AuditEntry]:
    with Session(request.app.state.engine) as database:
        events = database.scalars(
            select(AuditEvent).order_by(AuditEvent.id.desc()).limit(100)
        )
        return [
            AuditEntry(
                id=event.id,
                at=datetime.fromtimestamp(event.at, UTC),
                actor=event.actor,
                action=event.action,
                subject=event.subject,
                outcome=event.outcome,
            )
            for event in events
        ]
