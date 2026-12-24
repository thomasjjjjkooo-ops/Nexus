import logging
import math
from datetime import UTC, datetime
from threading import Event, Lock, Thread
from time import time
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import case, delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.datastructures import State

from nexus_server.adapters.base import Health, Runtime, ServiceAdapter, ServiceStatus
from nexus_server.applications import Kind, get_app
from nexus_server.auth import AUTH_ERRORS, Observe, Operate, require_write_header
from nexus_server.db import Application, Deployment, ServiceHeartbeat
from nexus_server.metrics_api import record_host_metric_sample
from nexus_server.problem import ErrorResponse

logger = logging.getLogger(__name__)

MonitorStatus = Literal["up", "degraded", "down", "unknown"]
MonitorWindow = Literal["1h", "24h", "7d", "30d"]

WINDOWS: dict[MonitorWindow, int] = {
    "1h": 3600,
    "24h": 86400,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}
SEVERITY: dict[str, int] = {"down": 3, "degraded": 2, "unknown": 1, "up": 0}
WRITE = [Depends(require_write_header)]
MONITOR_ERRORS = AUTH_ERRORS | {
    404: {"model": ErrorResponse, "description": "Application not found"},
}

router = APIRouter(prefix="/api/v1/monitors", responses=MONITOR_ERRORS)


class HeartbeatPoint(BaseModel):
    checked_at: datetime
    status: MonitorStatus
    state: Runtime
    health: Health
    latency_ms: int | None


class MonitorIncident(BaseModel):
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int
    status: Literal["down", "degraded"]
    state: Runtime
    health: Health
    ongoing: bool


class ServiceMonitor(BaseModel):
    app_id: UUID
    name: str
    kind: Kind
    ui_url: str
    web_ui: bool
    health_url: str | None
    current_status: MonitorStatus
    current_state: Runtime
    current_health: Health
    current_latency_ms: int | None
    last_checked_at: datetime | None
    uptime_24h: float | None
    uptime_30d: float | None
    uptime_window: float | None
    avg_latency_ms: float | None
    checks_in_window: int
    heartbeats: list[HeartbeatPoint]


class MonitorSummary(BaseModel):
    total: int
    up: int
    degraded: int
    down: int
    unknown: int
    overall_uptime_percent: float | None
    avg_latency_ms: float | None


class MonitorOverview(BaseModel):
    generated_at: datetime
    interval_seconds: int
    window: MonitorWindow
    summary: MonitorSummary
    monitors: list[ServiceMonitor]


class ServiceMonitorDetail(BaseModel):
    generated_at: datetime
    window: MonitorWindow
    monitor: ServiceMonitor
    p95_latency_ms: int | None
    series: list[HeartbeatPoint]
    incidents: list[MonitorIncident]


class MonitorCheckInput(BaseModel):
    app_id: UUID | None = None


class MonitorCheckResult(BaseModel):
    checked: int
    checked_at: datetime


def classify_status(state: Runtime, health: Health) -> MonitorStatus:
    if state in ("offline", "stopped", "missing") or health in (
        "unhealthy",
        "unreachable",
    ):
        return "down"
    if health == "starting" or state in ("restarting", "paused"):
        return "degraded"
    if state in ("online", "running") and health in ("healthy", "unknown"):
        return "up"
    return "unknown"


def to_datetime(epoch_seconds: int) -> datetime:
    return datetime.fromtimestamp(epoch_seconds, UTC)


def compute_uptime(up_count: int, known_count: int) -> float | None:
    if known_count <= 0:
        return None
    return round((up_count / known_count) * 100.0, 2)


def compute_p95(latencies: list[int]) -> int | None:
    if not latencies:
        return None
    ordered = sorted(latencies)
    index = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return ordered[index]


def build_incidents(rows: list[ServiceHeartbeat], now: int) -> list[MonitorIncident]:
    incidents: list[MonitorIncident] = []
    active: dict[str, object] | None = None
    for row in rows:
        status = cast(MonitorStatus, row.status)
        if status in ("down", "degraded"):
            if active is None:
                active = {
                    "started_at": row.checked_at,
                    "status": status,
                    "state": cast(Runtime, row.state),
                    "health": cast(Health, row.health),
                }
            elif status == "down" and active["status"] != "down":
                active["status"] = "down"
                active["state"] = cast(Runtime, row.state)
                active["health"] = cast(Health, row.health)
        elif status == "up" and active is not None:
            started = int(cast(int, active["started_at"]))
            incidents.append(
                MonitorIncident(
                    started_at=to_datetime(started),
                    ended_at=to_datetime(row.checked_at),
                    duration_seconds=max(0, row.checked_at - started),
                    status=cast(Literal["down", "degraded"], active["status"]),
                    state=cast(Runtime, active["state"]),
                    health=cast(Health, active["health"]),
                    ongoing=False,
                )
            )
            active = None
    if active is not None:
        started = int(cast(int, active["started_at"]))
        incidents.append(
            MonitorIncident(
                started_at=to_datetime(started),
                ended_at=None,
                duration_seconds=max(0, now - started),
                status=cast(Literal["down", "degraded"], active["status"]),
                state=cast(Runtime, active["state"]),
                health=cast(Health, active["health"]),
                ongoing=True,
            )
        )
    incidents.reverse()
    return incidents[:50]


def downsample_series(rows: list[ServiceHeartbeat], limit: int) -> list[HeartbeatPoint]:
    if len(rows) <= limit:
        return [
            HeartbeatPoint(
                checked_at=to_datetime(row.checked_at),
                status=cast(MonitorStatus, row.status),
                state=cast(Runtime, row.state),
                health=cast(Health, row.health),
                latency_ms=row.latency_ms,
            )
            for row in rows
        ]
    points: list[HeartbeatPoint] = []
    step = len(rows) / limit
    for index in range(limit):
        start = int(index * step)
        end = max(start + 1, int((index + 1) * step))
        bucket = rows[start:end]
        if not bucket:
            continue
        chosen = bucket[-1]
        for candidate in bucket:
            if SEVERITY.get(candidate.status, 0) > SEVERITY.get(chosen.status, 0):
                chosen = candidate
        latencies = [item.latency_ms for item in bucket if item.latency_ms is not None]
        avg_latency = (
            round(sum(latencies) / len(latencies)) if latencies else chosen.latency_ms
        )
        points.append(
            HeartbeatPoint(
                checked_at=to_datetime(chosen.checked_at),
                status=cast(MonitorStatus, chosen.status),
                state=cast(Runtime, chosen.state),
                health=cast(Health, chosen.health),
                latency_ms=avg_latency,
            )
        )
    return points


class ServiceMonitorWorker:
    def __init__(
        self,
        engine: Engine,
        state: State,
        interval_seconds: int = 30,
        retention_days: int = 30,
    ) -> None:
        self.engine = engine
        self.state = state
        self.interval_seconds = interval_seconds
        self.retention_days = retention_days
        self.stop_event = Event()
        self.sweep_lock = Lock()
        self.last_prune = 0
        self.thread: Thread | None = None

    def start(self) -> None:
        if self.interval_seconds <= 0:
            return
        self.thread = Thread(target=self.loop, name="nexus-monitor", daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=4)

    def loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.check_now()
            except SQLAlchemyError:
                logger.debug("Monitor sweep skipped while database is unavailable.")
            except Exception:
                logger.warning("Monitor sweep encountered an unexpected error.")
            if self.stop_event.wait(timeout=self.interval_seconds):
                break

    def adapter_for(self, app: Application) -> ServiceAdapter:
        if app.kind == "docker":
            return cast(ServiceAdapter, self.state.docker)
        return cast(ServiceAdapter, self.state.external)

    def record(
        self, app_id: str, status: ServiceStatus, *, min_gap_seconds: int = 0
    ) -> bool:
        checked_at = int(status.checked_at.timestamp())
        normalized = classify_status(status.state, status.health)
        try:
            with Session(self.engine) as database:
                if min_gap_seconds > 0:
                    latest = database.scalar(
                        select(func.max(ServiceHeartbeat.checked_at)).where(
                            ServiceHeartbeat.application_id == app_id
                        )
                    )
                    if latest is not None and checked_at - latest < min_gap_seconds:
                        return False
                database.add(
                    ServiceHeartbeat(
                        application_id=app_id,
                        checked_at=checked_at,
                        status=normalized,
                        state=status.state,
                        health=status.health,
                        latency_ms=status.latency_ms,
                    )
                )
                database.commit()
                return True
        except IntegrityError:
            return False

    def prune_if_due(self, now: int) -> None:
        if now - self.last_prune < 3600:
            return
        cutoff = now - self.retention_days * 86400
        with Session(self.engine) as database:
            database.execute(
                delete(ServiceHeartbeat).where(ServiceHeartbeat.checked_at < cutoff)
            )
            database.commit()
        self.last_prune = now

    def check_now(self, app_id: UUID | None = None) -> tuple[int, datetime]:
        with self.sweep_lock:
            with Session(self.engine, expire_on_commit=False) as database:
                if app_id is not None:
                    apps = [get_app(database, app_id)]
                else:
                    apps = list(
                        database.scalars(
                            select(Application).order_by(
                                Application.name, Application.id
                            )
                        )
                    )
            results: list[tuple[str, ServiceStatus]] = []
            for app in apps:
                if self.stop_event.is_set():
                    break
                results.append((app.id, self.adapter_for(app).status(app)))
            now = int(time())
            if results:
                with Session(self.engine) as database:
                    for target_id, status in results:
                        row = ServiceHeartbeat(
                            application_id=target_id,
                            checked_at=int(status.checked_at.timestamp()),
                            status=classify_status(status.state, status.health),
                            state=status.state,
                            health=status.health,
                            latency_ms=status.latency_ms,
                        )
                        try:
                            with database.begin_nested():
                                database.add(row)
                                database.flush()
                        except IntegrityError:
                            continue
                    database.commit()
            self.prune_if_due(now)
            settings = getattr(self.state, "settings", None)
            if settings is not None:
                try:
                    record_host_metric_sample(
                        self.engine,
                        settings.database_url,
                        now=now,
                        min_gap_seconds=30,
                    )
                except Exception:
                    logger.debug("Host metric sampling skipped during monitor sweep.")
            alert_manager = getattr(self.state, "alerts", None)
            if alert_manager is not None:
                try:
                    alert_manager.evaluate_system_state(now=now)
                except Exception:
                    logger.warning("Alert evaluation after monitor sweep failed.")
            return len(results), to_datetime(now)


def _window_stats(
    database: Session, cutoff: int, app_id: str | None = None
) -> dict[str, tuple[int, int, float | None, int]]:
    query = select(
        ServiceHeartbeat.application_id,
        func.sum(case((ServiceHeartbeat.status == "up", 1), else_=0)).label("up_count"),
        func.sum(case((ServiceHeartbeat.status != "unknown", 1), else_=0)).label(
            "known_count"
        ),
        func.avg(ServiceHeartbeat.latency_ms).label("avg_latency"),
        func.count(ServiceHeartbeat.id).label("total_count"),
    ).where(ServiceHeartbeat.checked_at >= cutoff)
    if app_id is not None:
        query = query.where(ServiceHeartbeat.application_id == app_id)
    query = query.group_by(ServiceHeartbeat.application_id)
    stats: dict[str, tuple[int, int, float | None, int]] = {}
    for row in database.execute(query):
        avg_val = (
            round(float(row.avg_latency), 1) if row.avg_latency is not None else None
        )
        stats[row.application_id] = (
            int(row.up_count or 0),
            int(row.known_count or 0),
            avg_val,
            int(row.total_count or 0),
        )
    return stats


def _recent_heartbeats(
    database: Session, bars: int, app_id: str | None = None
) -> dict[str, list[HeartbeatPoint]]:
    base = select(
        ServiceHeartbeat.id,
        ServiceHeartbeat.application_id,
        ServiceHeartbeat.checked_at,
        ServiceHeartbeat.status,
        ServiceHeartbeat.state,
        ServiceHeartbeat.health,
        ServiceHeartbeat.latency_ms,
        func.row_number()
        .over(
            partition_by=ServiceHeartbeat.application_id,
            order_by=(ServiceHeartbeat.checked_at.desc(), ServiceHeartbeat.id.desc()),
        )
        .label("rn"),
    )
    if app_id is not None:
        base = base.where(ServiceHeartbeat.application_id == app_id)
    ranked = base.subquery()
    rows = database.execute(
        select(ranked)
        .where(ranked.c.rn <= bars)
        .order_by(ranked.c.application_id, ranked.c.checked_at.asc(), ranked.c.id.asc())
    )
    grouped: dict[str, list[HeartbeatPoint]] = {}
    for row in rows:
        grouped.setdefault(row.application_id, []).append(
            HeartbeatPoint(
                checked_at=to_datetime(row.checked_at),
                status=cast(MonitorStatus, row.status),
                state=cast(Runtime, row.state),
                health=cast(Health, row.health),
                latency_ms=row.latency_ms,
            )
        )
    return grouped


def _build_monitor(
    app: Application,
    deployment: Deployment | None,
    heartbeats: list[HeartbeatPoint],
    stats_window: tuple[int, int, float | None, int] | None,
    stats_24h: tuple[int, int, float | None, int] | None,
    stats_30d: tuple[int, int, float | None, int] | None,
) -> ServiceMonitor:
    latest = heartbeats[-1] if heartbeats else None
    return ServiceMonitor(
        app_id=UUID(app.id),
        name=app.name,
        kind=cast(Kind, app.kind),
        ui_url=app.ui_url,
        web_ui=deployment.plan["web_ui"] if deployment else True,
        health_url=app.health_url,
        current_status=latest.status if latest else "unknown",
        current_state=latest.state if latest else "unknown",
        current_health=latest.health if latest else "unknown",
        current_latency_ms=latest.latency_ms if latest else None,
        last_checked_at=latest.checked_at if latest else None,
        uptime_24h=compute_uptime(stats_24h[0], stats_24h[1]) if stats_24h else None,
        uptime_30d=compute_uptime(stats_30d[0], stats_30d[1]) if stats_30d else None,
        uptime_window=(
            compute_uptime(stats_window[0], stats_window[1]) if stats_window else None
        ),
        avg_latency_ms=stats_window[2] if stats_window else None,
        checks_in_window=stats_window[3] if stats_window else 0,
        heartbeats=heartbeats,
    )


@router.get("", operation_id="listMonitors")
def list_monitors(
    request: Request,
    _observer: Observe,
    window: MonitorWindow = "24h",
    bars: int = Query(default=48, ge=10, le=90),
) -> MonitorOverview:
    now = int(time())
    cutoff_window = now - WINDOWS[window]
    cutoff_24h = now - WINDOWS["24h"]
    cutoff_30d = now - WINDOWS["30d"]
    with Session(request.app.state.engine) as database:
        entries = list(
            database.execute(
                select(Application, Deployment)
                .outerjoin(Deployment, Application.id == Deployment.id)
                .order_by(Application.name, Application.id)
            )
        )
        stats_window = _window_stats(database, cutoff_window)
        stats_24h = (
            stats_window if window == "24h" else _window_stats(database, cutoff_24h)
        )
        stats_30d = (
            stats_window if window == "30d" else _window_stats(database, cutoff_30d)
        )
        bars_by_app = _recent_heartbeats(database, bars)

    monitors = [
        _build_monitor(
            app,
            deployment,
            bars_by_app.get(app.id, []),
            stats_window.get(app.id),
            stats_24h.get(app.id),
            stats_30d.get(app.id),
        )
        for app, deployment in entries
    ]
    counts = {"up": 0, "degraded": 0, "down": 0, "unknown": 0}
    uptimes: list[float] = []
    latencies: list[float] = []
    for item in monitors:
        counts[item.current_status] += 1
        if item.uptime_window is not None:
            uptimes.append(item.uptime_window)
        if item.avg_latency_ms is not None:
            latencies.append(item.avg_latency_ms)

    summary = MonitorSummary(
        total=len(monitors),
        up=counts["up"],
        degraded=counts["degraded"],
        down=counts["down"],
        unknown=counts["unknown"],
        overall_uptime_percent=(
            round(sum(uptimes) / len(uptimes), 2) if uptimes else None
        ),
        avg_latency_ms=(
            round(sum(latencies) / len(latencies), 1) if latencies else None
        ),
    )
    return MonitorOverview(
        generated_at=to_datetime(now),
        interval_seconds=request.app.state.settings.monitor_interval_seconds,
        window=window,
        summary=summary,
        monitors=monitors,
    )


@router.get("/{app_id}", operation_id="getMonitorDetail")
def monitor_detail(
    app_id: UUID,
    request: Request,
    _observer: Observe,
    window: MonitorWindow = "24h",
    bars: int = Query(default=48, ge=10, le=90),
    limit: int = Query(default=120, ge=10, le=500),
) -> ServiceMonitorDetail:
    now = int(time())
    cutoff_window = now - WINDOWS[window]
    cutoff_24h = now - WINDOWS["24h"]
    cutoff_30d = now - WINDOWS["30d"]
    target_id = str(app_id)
    with Session(request.app.state.engine) as database:
        app = get_app(database, app_id)
        deployment = database.get(Deployment, app.id)
        stats_window = _window_stats(database, cutoff_window, target_id)
        stats_24h = (
            stats_window
            if window == "24h"
            else _window_stats(database, cutoff_24h, target_id)
        )
        stats_30d = (
            stats_window
            if window == "30d"
            else _window_stats(database, cutoff_30d, target_id)
        )
        bars_by_app = _recent_heartbeats(database, bars, target_id)
        window_rows = list(
            database.scalars(
                select(ServiceHeartbeat)
                .where(
                    ServiceHeartbeat.application_id == target_id,
                    ServiceHeartbeat.checked_at >= cutoff_window,
                )
                .order_by(ServiceHeartbeat.checked_at.asc(), ServiceHeartbeat.id.asc())
            )
        )

    monitor = _build_monitor(
        app,
        deployment,
        bars_by_app.get(target_id, []),
        stats_window.get(target_id),
        stats_24h.get(target_id),
        stats_30d.get(target_id),
    )
    latencies = [row.latency_ms for row in window_rows if row.latency_ms is not None]
    return ServiceMonitorDetail(
        generated_at=to_datetime(now),
        window=window,
        monitor=monitor,
        p95_latency_ms=compute_p95(latencies),
        series=downsample_series(window_rows, limit),
        incidents=build_incidents(window_rows, now),
    )


@router.post("/check", operation_id="triggerMonitorCheck", dependencies=WRITE)
def trigger_monitor_check(
    request: Request,
    _operator: Operate,
    payload: MonitorCheckInput | None = None,
) -> MonitorCheckResult:
    target = payload.app_id if payload else None
    checked, checked_at = request.app.state.monitor_worker.check_now(target)
    return MonitorCheckResult(checked=checked, checked_at=checked_at)
