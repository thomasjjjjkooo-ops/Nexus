"""Alert rule evaluation, cooldown/maintenance suppression, and dispatch engine."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import time
from typing import Literal, cast
from uuid import uuid4

import psutil
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from nexus_server.adapters.notifications import (
    AlertSeverity,
    ChannelKind,
    NotificationAdapter,
    NotificationPayload,
)
from nexus_server.db import (
    AlertChannel,
    AlertDelivery,
    AlertRule,
    Application,
    GpuDevice,
    RemoteNode,
    ServiceHeartbeat,
)
from nexus_server.node_protocol import OFFLINE_SECONDS
from nexus_server.problem import ApiProblem
from nexus_server.secrets import Vault

logger = logging.getLogger(__name__)

AlertEventType = Literal[
    "service_down",
    "service_recovered",
    "node_offline",
    "cpu_high",
    "memory_high",
    "disk_high",
    "gpu_temp_high",
    "gpu_vram_high",
    "deployment_failed",
    "backup_failed",
    "storage_unhealthy",
    "storage_recovered",
]

ALERT_EVENT_TYPES: tuple[AlertEventType, ...] = (
    "service_down",
    "service_recovered",
    "node_offline",
    "cpu_high",
    "memory_high",
    "disk_high",
    "gpu_temp_high",
    "gpu_vram_high",
    "deployment_failed",
    "backup_failed",
    "storage_unhealthy",
    "storage_recovered",
)

DEFAULT_THRESHOLDS: dict[AlertEventType, float | None] = {
    "service_down": 2.0,
    "service_recovered": None,
    "node_offline": None,
    "cpu_high": 90.0,
    "memory_high": 90.0,
    "disk_high": 90.0,
    "gpu_temp_high": 85.0,
    "gpu_vram_high": 90.0,
    "deployment_failed": None,
    "backup_failed": None,
    "storage_unhealthy": None,
    "storage_recovered": None,
}

MAX_DELIVERY_HISTORY = 500


@dataclass(frozen=True)
class EvaluationStats:
    triggered: int = 0
    suppressed: int = 0
    failed: int = 0


def _matches_filter(
    target_filter: str | None,
    *,
    target_id: str | None = None,
    target_name: str | None = None,
) -> bool:
    if not target_filter:
        return True
    needle = target_filter.strip().lower()
    if not needle:
        return True
    haystacks = [
        value.lower() for value in (target_id, target_name) if value is not None
    ]
    return any(needle in item for item in haystacks)


class AlertManager:
    def __init__(
        self,
        engine: Engine,
        adapter: NotificationAdapter,
        vault: Vault,
        database_url: str,
    ) -> None:
        self.engine = engine
        self.adapter = adapter
        self.vault = vault
        self.database_url = database_url
        self._lock = Lock()

    def send_test(self, channel_id: str) -> AlertDelivery:
        now = int(time())
        with Session(self.engine, expire_on_commit=False) as database:
            channel = database.get(AlertChannel, channel_id)
            if channel is None:
                raise ApiProblem(
                    404, "alert_channel_not_found", "Alert channel not found."
                )
            secret_value = (
                self.vault.open(channel.secret_encrypted)
                if channel.secret_encrypted
                else None
            )
            payload = NotificationPayload(
                event_type="channel_test",
                severity="info",
                subject=f"Test notification · {channel.name}",
                summary="Nexus alert notification channel verified successfully.",
                occurred_at=datetime.fromtimestamp(now, UTC),
                metadata={"channel_id": channel.id, "kind": channel.kind},
            )
            status = "sent"
            error_msg: str | None = None
            try:
                self.adapter.send(
                    kind=cast(ChannelKind, channel.kind),
                    target=channel.target,
                    config=channel.config or {},
                    secret_value=secret_value,
                    payload=payload,
                )
            except ApiProblem as problem:
                status = "failed"
                error_msg = problem.message[:240]
            delivery = AlertDelivery(
                id=str(uuid4()),
                rule_id=None,
                channel_id=channel.id,
                channel_name=channel.name,
                event_type="channel_test",
                severity="info",
                subject=payload.subject[:200],
                summary=payload.summary[:500],
                status=status,
                error=error_msg,
                created_at=now,
            )
            database.add(delivery)
            self._prune_deliveries(database)
            database.commit()
            return delivery

    def dispatch_event(
        self,
        event_type: AlertEventType,
        *,
        subject: str,
        summary: str,
        severity: AlertSeverity = "warning",
        target_id: str | None = None,
        target_name: str | None = None,
        metric_value: float | None = None,
        node_in_maintenance: bool = False,
        metadata: dict[str, object] | None = None,
        now: int | None = None,
    ) -> EvaluationStats:
        timestamp = int(time()) if now is None else now
        triggered = 0
        suppressed = 0
        failed = 0
        with Session(self.engine) as database:
            rows = database.execute(
                select(AlertRule, AlertChannel)
                .join(AlertChannel, AlertRule.channel_id == AlertChannel.id)
                .where(
                    AlertRule.event_type == event_type,
                    AlertRule.enabled.is_(True),
                    AlertChannel.enabled.is_(True),
                )
                .order_by(AlertRule.name, AlertRule.id)
            ).all()
            if not rows:
                return EvaluationStats()

            for rule, channel in rows:
                if not _matches_filter(
                    rule.target_filter, target_id=target_id, target_name=target_name
                ):
                    continue
                if metric_value is not None and rule.threshold is not None:
                    if metric_value < rule.threshold:
                        continue
                if (
                    rule.last_triggered_at is not None
                    and rule.cooldown_seconds > 0
                    and timestamp - rule.last_triggered_at < rule.cooldown_seconds
                ):
                    continue
                if node_in_maintenance and rule.silence_during_maintenance:
                    database.add(
                        AlertDelivery(
                            id=str(uuid4()),
                            rule_id=rule.id,
                            channel_id=channel.id,
                            channel_name=channel.name,
                            event_type=event_type,
                            severity=severity,
                            subject=subject[:200],
                            summary=summary[:500],
                            status="suppressed",
                            error="node_maintenance",
                            created_at=timestamp,
                        )
                    )
                    rule.last_triggered_at = timestamp
                    suppressed += 1
                    continue

                payload = NotificationPayload(
                    event_type=event_type,
                    severity=severity,
                    subject=subject[:200],
                    summary=summary[:500],
                    occurred_at=datetime.fromtimestamp(timestamp, UTC),
                    metadata=metadata or {},
                )
                status = "sent"
                error_msg: str | None = None
                try:
                    secret_value = (
                        self.vault.open(channel.secret_encrypted)
                        if channel.secret_encrypted
                        else None
                    )
                    self.adapter.send(
                        kind=cast(ChannelKind, channel.kind),
                        target=channel.target,
                        config=channel.config or {},
                        secret_value=secret_value,
                        payload=payload,
                    )
                except ApiProblem as problem:
                    status = "failed"
                    error_msg = problem.message[:240]

                database.add(
                    AlertDelivery(
                        id=str(uuid4()),
                        rule_id=rule.id,
                        channel_id=channel.id,
                        channel_name=channel.name,
                        event_type=event_type,
                        severity=severity,
                        subject=payload.subject,
                        summary=payload.summary,
                        status=status,
                        error=error_msg,
                        created_at=timestamp,
                    )
                )
                if status == "sent":
                    rule.last_triggered_at = timestamp
                    triggered += 1
                else:
                    failed += 1

            self._prune_deliveries(database)
            database.commit()
        return EvaluationStats(
            triggered=triggered, suppressed=suppressed, failed=failed
        )

    def evaluate_system_state(self, *, now: int | None = None) -> EvaluationStats:
        with self._lock:
            timestamp = int(time()) if now is None else now
            pending: list[tuple[AlertEventType, dict[str, object]]] = []

            with Session(self.engine) as database:
                active_types = set(
                    database.scalars(
                        select(AlertRule.event_type)
                        .join(AlertChannel, AlertRule.channel_id == AlertChannel.id)
                        .where(
                            AlertRule.enabled.is_(True),
                            AlertChannel.enabled.is_(True),
                        )
                        .distinct()
                    )
                )
                if not active_types:
                    return EvaluationStats()

                if active_types & {"service_down", "service_recovered"}:
                    apps = list(database.scalars(select(Application)))
                    for app in apps:
                        recent = list(
                            database.scalars(
                                select(ServiceHeartbeat)
                                .where(ServiceHeartbeat.application_id == app.id)
                                .order_by(
                                    ServiceHeartbeat.checked_at.desc(),
                                    ServiceHeartbeat.id.desc(),
                                )
                                .limit(10)
                            )
                        )
                        if not recent:
                            continue
                        latest = recent[0]
                        if "service_down" in active_types and latest.status == "down":
                            consecutive = 0
                            for hb in recent:
                                if hb.status == "down":
                                    consecutive += 1
                                else:
                                    break
                            pending.append(
                                (
                                    "service_down",
                                    {
                                        "subject": f"Service down: {app.name}",
                                        "summary": (
                                            f"{app.name} failed {consecutive} consecutive "
                                            f"health check(s) (state={latest.state}, health={latest.health})."
                                        ),
                                        "severity": "critical",
                                        "target_id": app.id,
                                        "target_name": app.name,
                                        "metric_value": float(consecutive),
                                        "metadata": {
                                            "app_id": app.id,
                                            "consecutive_failures": consecutive,
                                        },
                                    },
                                )
                            )
                        elif (
                            "service_recovered" in active_types
                            and len(recent) >= 2
                            and latest.status == "up"
                            and recent[1].status in ("down", "degraded")
                        ):
                            pending.append(
                                (
                                    "service_recovered",
                                    {
                                        "subject": f"Service recovered: {app.name}",
                                        "summary": f"{app.name} is back online (latency={latest.latency_ms or 0} ms).",
                                        "severity": "info",
                                        "target_id": app.id,
                                        "target_name": app.name,
                                        "metadata": {"app_id": app.id},
                                    },
                                )
                            )

                if active_types & {"node_offline", "gpu_temp_high", "gpu_vram_high"}:
                    nodes = list(
                        database.scalars(
                            select(RemoteNode).where(RemoteNode.revoked_at.is_(None))
                        )
                    )
                    nodes_by_id = {node.id: node for node in nodes}
                    if "node_offline" in active_types:
                        for node in nodes:
                            if (
                                node.last_seen is not None
                                and timestamp - node.last_seen > OFFLINE_SECONDS
                            ):
                                pending.append(
                                    (
                                        "node_offline",
                                        {
                                            "subject": f"Node offline: {node.name}",
                                            "summary": (
                                                f"Node {node.name} has not sent a heartbeat "
                                                f"for {timestamp - node.last_seen}s."
                                            ),
                                            "severity": "critical",
                                            "target_id": node.id,
                                            "target_name": node.name,
                                            "node_in_maintenance": node.maintenance_at
                                            is not None,
                                            "metadata": {"node_id": node.id},
                                        },
                                    )
                                )
                    if active_types & {"gpu_temp_high", "gpu_vram_high"}:
                        devices = list(database.scalars(select(GpuDevice)))
                        for device in devices:
                            node = nodes_by_id.get(device.node_id)
                            if node is None:
                                continue
                            metrics = device.metrics or {}
                            gpu_name = str(metrics.get("name") or device.identity)
                            in_maint = node.maintenance_at is not None
                            temp = metrics.get("temperature_c")
                            if "gpu_temp_high" in active_types and isinstance(
                                temp, (int, float)
                            ):
                                pending.append(
                                    (
                                        "gpu_temp_high",
                                        {
                                            "subject": f"High GPU temperature: {node.name} / {gpu_name}",
                                            "summary": f"GPU temperature reached {temp:.1f}°C on {node.name}.",
                                            "severity": "warning",
                                            "target_id": node.id,
                                            "target_name": f"{node.name} {gpu_name}",
                                            "metric_value": float(temp),
                                            "node_in_maintenance": in_maint,
                                            "metadata": {
                                                "node_id": node.id,
                                                "device": device.identity,
                                                "temperature_c": temp,
                                            },
                                        },
                                    )
                                )
                            vram_used = metrics.get("memory_used_bytes")
                            vram_total = metrics.get("memory_total_bytes")
                            if (
                                "gpu_vram_high" in active_types
                                and isinstance(vram_used, (int, float))
                                and isinstance(vram_total, (int, float))
                                and vram_total > 0
                            ):
                                pct = (float(vram_used) / float(vram_total)) * 100.0
                                pending.append(
                                    (
                                        "gpu_vram_high",
                                        {
                                            "subject": f"High GPU VRAM usage: {node.name} / {gpu_name}",
                                            "summary": f"GPU VRAM utilization reached {pct:.1f}% on {node.name}.",
                                            "severity": "warning",
                                            "target_id": node.id,
                                            "target_name": f"{node.name} {gpu_name}",
                                            "metric_value": pct,
                                            "node_in_maintenance": in_maint,
                                            "metadata": {
                                                "node_id": node.id,
                                                "device": device.identity,
                                                "vram_percent": round(pct, 1),
                                            },
                                        },
                                    )
                                )

            if active_types & {"cpu_high", "memory_high", "disk_high"}:
                if "cpu_high" in active_types:
                    cpu_pct = float(psutil.cpu_percent(interval=None))
                    pending.append(
                        (
                            "cpu_high",
                            {
                                "subject": "High host CPU usage",
                                "summary": f"Host CPU usage reached {cpu_pct:.1f}%.",
                                "severity": "warning",
                                "target_name": "host",
                                "metric_value": cpu_pct,
                                "metadata": {"cpu_percent": round(cpu_pct, 1)},
                            },
                        )
                    )
                if "memory_high" in active_types:
                    mem = psutil.virtual_memory()
                    mem_pct = (
                        ((mem.total - mem.available) / mem.total) * 100.0
                        if mem.total > 0
                        else 0.0
                    )
                    pending.append(
                        (
                            "memory_high",
                            {
                                "subject": "High host memory usage",
                                "summary": f"Host memory usage reached {mem_pct:.1f}%.",
                                "severity": "warning",
                                "target_name": "host",
                                "metric_value": mem_pct,
                                "metadata": {"memory_percent": round(mem_pct, 1)},
                            },
                        )
                    )
                if "disk_high" in active_types:
                    url = make_url(self.database_url)
                    disk_path = Path.cwd()
                    if url.get_backend_name() == "sqlite" and url.database not in (
                        "",
                        None,
                        ":memory:",
                    ):
                        disk_path = Path(url.database).resolve().parent
                    disk = psutil.disk_usage(str(disk_path))
                    disk_pct = (
                        (disk.used / disk.total) * 100.0 if disk.total > 0 else 0.0
                    )
                    pending.append(
                        (
                            "disk_high",
                            {
                                "subject": "High host disk usage",
                                "summary": f"Host disk usage reached {disk_pct:.1f}%.",
                                "severity": "critical",
                                "target_name": "host",
                                "metric_value": disk_pct,
                                "metadata": {"disk_percent": round(disk_pct, 1)},
                            },
                        )
                    )

            totals = [0, 0, 0]
            for event_type, kwargs in pending:
                stats = self.dispatch_event(event_type, now=timestamp, **kwargs)
                totals[0] += stats.triggered
                totals[1] += stats.suppressed
                totals[2] += stats.failed

            return EvaluationStats(
                triggered=totals[0], suppressed=totals[1], failed=totals[2]
            )

    def _prune_deliveries(self, database: Session) -> None:
        cutoff_ids = list(
            database.scalars(
                select(AlertDelivery.id)
                .order_by(AlertDelivery.created_at.desc(), AlertDelivery.id.desc())
                .offset(MAX_DELIVERY_HISTORY)
            )
        )
        if cutoff_ids:
            database.execute(
                delete(AlertDelivery).where(AlertDelivery.id.in_(cutoff_ids))
            )
