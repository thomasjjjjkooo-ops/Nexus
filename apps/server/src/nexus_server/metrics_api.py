"""Host, remote node, and GPU historical time-series metrics."""

from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Annotated, Literal

import psutil
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from nexus_server.auth import AUTH_ERRORS, Observe
from nexus_server.db import GpuDevice, MetricSample, RemoteNode

router = APIRouter(prefix="/api/v1/metrics", responses=AUTH_ERRORS)

MetricWindow = Literal["1h", "24h", "7d"]
WINDOW_SECONDS: dict[MetricWindow, int] = {
    "1h": 3600,
    "24h": 86400,
    "7d": 7 * 86400,
}
RETENTION_SECONDS = 7 * 86400
MAX_POINTS = 120


class MetricPoint(BaseModel):
    sampled_at: datetime
    cpu_percent: float | None = None
    memory_percent: float | None = None
    disk_percent: float | None = None
    net_rx_bytes: int | None = None
    net_tx_bytes: int | None = None
    gpu_util: float | None = None
    gpu_vram_percent: float | None = None
    gpu_temp_c: float | None = None
    gpu_power_w: float | None = None


class MetricHistoryView(BaseModel):
    scope: str
    window: MetricWindow
    points: list[MetricPoint]


class MetricScopeOption(BaseModel):
    scope: str
    kind: Literal["host", "node", "gpu"]
    label: str


def _avg_float(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return round(sum(present) / len(present), 2) if present else None


def _avg_int(values: list[int | None]) -> int | None:
    present = [v for v in values if v is not None]
    return round(sum(present) / len(present)) if present else None


def _downsample(rows: list[MetricSample], limit: int = MAX_POINTS) -> list[MetricPoint]:
    if len(rows) <= limit:
        return [
            MetricPoint(
                sampled_at=datetime.fromtimestamp(row.sampled_at, UTC),
                cpu_percent=row.cpu_percent,
                memory_percent=row.memory_percent,
                disk_percent=row.disk_percent,
                net_rx_bytes=row.net_rx_bytes,
                net_tx_bytes=row.net_tx_bytes,
                gpu_util=row.gpu_util,
                gpu_vram_percent=row.gpu_vram_percent,
                gpu_temp_c=row.gpu_temp_c,
                gpu_power_w=row.gpu_power_w,
            )
            for row in rows
        ]
    points: list[MetricPoint] = []
    step = len(rows) / limit
    for index in range(limit):
        start = int(index * step)
        end = max(start + 1, int((index + 1) * step))
        bucket = rows[start:end]
        if not bucket:
            continue
        points.append(
            MetricPoint(
                sampled_at=datetime.fromtimestamp(bucket[-1].sampled_at, UTC),
                cpu_percent=_avg_float([r.cpu_percent for r in bucket]),
                memory_percent=_avg_float([r.memory_percent for r in bucket]),
                disk_percent=_avg_float([r.disk_percent for r in bucket]),
                net_rx_bytes=_avg_int([r.net_rx_bytes for r in bucket]),
                net_tx_bytes=_avg_int([r.net_tx_bytes for r in bucket]),
                gpu_util=_avg_float([r.gpu_util for r in bucket]),
                gpu_vram_percent=_avg_float([r.gpu_vram_percent for r in bucket]),
                gpu_temp_c=_avg_float([r.gpu_temp_c for r in bucket]),
                gpu_power_w=_avg_float([r.gpu_power_w for r in bucket]),
            )
        )
    return points


def prune_metric_samples(db: Session, now: int) -> None:
    cutoff = now - RETENTION_SECONDS
    db.execute(delete(MetricSample).where(MetricSample.sampled_at < cutoff))


def record_host_metric_sample(
    engine: Engine,
    database_url: str,
    *,
    now: int | None = None,
    min_gap_seconds: int = 30,
    cpu_percent: float | None = None,
    memory_percent: float | None = None,
    disk_percent: float | None = None,
    net_rx_bytes: int | None = None,
    net_tx_bytes: int | None = None,
) -> bool:
    stamp = now if now is not None else int(time())
    if min_gap_seconds > 0:
        with Session(engine) as db:
            latest = db.scalar(
                select(func.max(MetricSample.sampled_at)).where(
                    MetricSample.scope == "host"
                )
            )
            if latest is not None and stamp - latest < min_gap_seconds:
                return False

    if cpu_percent is None or memory_percent is None or disk_percent is None:
        url = make_url(database_url)
        disk_path = Path.cwd()
        if url.get_backend_name() == "sqlite" and url.database not in (
            "",
            None,
            ":memory:",
        ):
            disk_path = Path(url.database).resolve().parent
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage(str(disk_path))
        if cpu_percent is None:
            cpu_percent = round(float(psutil.cpu_percent(interval=None)), 2)
        if memory_percent is None and mem.total > 0:
            memory_percent = round(((mem.total - mem.available) / mem.total) * 100.0, 2)
        if disk_percent is None and disk.total > 0:
            disk_percent = round((disk.used / disk.total) * 100.0, 2)

    with Session(engine) as db:
        if min_gap_seconds > 0:
            latest = db.scalar(
                select(func.max(MetricSample.sampled_at)).where(
                    MetricSample.scope == "host"
                )
            )
            if latest is not None and stamp - latest < min_gap_seconds:
                return False
        db.add(
            MetricSample(
                scope="host",
                sampled_at=stamp,
                cpu_percent=cpu_percent,
                memory_percent=memory_percent,
                disk_percent=disk_percent,
                net_rx_bytes=net_rx_bytes,
                net_tx_bytes=net_tx_bytes,
            )
        )
        prune_metric_samples(db, stamp)
        db.commit()
        return True


def record_node_metric_samples(
    db: Session,
    node_id: str,
    report,
    now: int,
    *,
    min_gap_seconds: int = 30,
) -> None:
    node_scope = f"node:{node_id}"
    latest_node = db.scalar(
        select(func.max(MetricSample.sampled_at)).where(
            MetricSample.scope == node_scope
        )
    )
    if latest_node is None or now - latest_node >= min_gap_seconds:
        res = report.resources
        mem_pct = (
            round((res.memory_used / res.memory_total) * 100.0, 2)
            if res.memory_used is not None
            and res.memory_total is not None
            and res.memory_total > 0
            else None
        )
        disk_pct = (
            round((res.disk_used / res.disk_total) * 100.0, 2)
            if res.disk_used is not None
            and res.disk_total is not None
            and res.disk_total > 0
            else None
        )
        db.add(
            MetricSample(
                scope=node_scope,
                sampled_at=now,
                cpu_percent=res.cpu_percent,
                memory_percent=mem_pct,
                disk_percent=disk_pct,
            )
        )

    for gpu in report.gpus:
        gpu_scope = f"gpu:{node_id}:{gpu.id}"[:128]
        latest_gpu = db.scalar(
            select(func.max(MetricSample.sampled_at)).where(
                MetricSample.scope == gpu_scope
            )
        )
        if latest_gpu is not None and now - latest_gpu < min_gap_seconds:
            continue
        vram_pct = (
            round((gpu.used_mib / gpu.total_mib) * 100.0, 2)
            if gpu.used_mib is not None
            and gpu.total_mib is not None
            and gpu.total_mib > 0
            else None
        )
        db.add(
            MetricSample(
                scope=gpu_scope,
                sampled_at=now,
                gpu_util=gpu.utilization,
                gpu_vram_percent=vram_pct,
                gpu_temp_c=gpu.temperature_c,
                gpu_power_w=gpu.power_watts,
            )
        )


@router.get("/scopes", operation_id="listMetricScopes")
def list_metric_scopes(request: Request, _user: Observe) -> list[MetricScopeOption]:
    options: list[MetricScopeOption] = [
        MetricScopeOption(scope="host", kind="host", label="Control Plane Host")
    ]
    with Session(request.app.state.engine) as db:
        nodes = {
            row.id: row.name
            for row in db.scalars(
                select(RemoteNode).where(RemoteNode.revoked_at.is_(None))
            )
        }
        for nid, name in sorted(nodes.items(), key=lambda kv: kv[1]):
            options.append(
                MetricScopeOption(scope=f"node:{nid}", kind="node", label=name)
            )
        gpus = db.scalars(
            select(GpuDevice).order_by(GpuDevice.node_id, GpuDevice.identity)
        ).all()
        for gpu in gpus:
            node_name = nodes.get(gpu.node_id, gpu.node_id[:8])
            gpu_name = (
                gpu.metrics.get("name")
                if isinstance(gpu.metrics, dict) and gpu.metrics.get("name")
                else gpu.identity
            )
            options.append(
                MetricScopeOption(
                    scope=f"gpu:{gpu.node_id}:{gpu.identity}"[:128],
                    kind="gpu",
                    label=f"{node_name} · {gpu_name}",
                )
            )
    return options


@router.get("/history", operation_id="getMetricHistory")
def get_metric_history(
    request: Request,
    _user: Observe,
    scope: Annotated[str, Query(min_length=1, max_length=128)] = "host",
    window: MetricWindow = "1h",
) -> MetricHistoryView:
    since = int(time()) - WINDOW_SECONDS[window]
    with Session(request.app.state.engine) as db:
        rows = list(
            db.scalars(
                select(MetricSample)
                .where(
                    MetricSample.scope == scope,
                    MetricSample.sampled_at >= since,
                )
                .order_by(MetricSample.sampled_at.asc())
            )
        )
    return MetricHistoryView(
        scope=scope,
        window=window,
        points=_downsample(rows, MAX_POINTS),
    )
