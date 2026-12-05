from pathlib import Path
from time import time

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import GpuDevice, MetricSample, RemoteNode, build_engine
from nexus_server.main import create_app
from nexus_server.metrics_api import (
    record_host_metric_sample,
    record_node_metric_samples,
)
from nexus_server.node_protocol import AgentReport

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_metrics_history_recording_pruning_downsampling_and_api(
    tmp_path, monkeypatch
) -> None:
    url = f"sqlite:///{(tmp_path / 'metrics.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    admin_pw = "metrics-fixture-pw"
    now = int(time())
    node_id = "2" * 64
    try:
        create_admin(engine, "metrics-admin", admin_pw)

        # Insert an expired row (>7d old) and verify pruning removes it
        with Session(engine) as db:
            db.add(
                MetricSample(
                    scope="host",
                    sampled_at=now - 8 * 86400,
                    cpu_percent=10.0,
                    memory_percent=20.0,
                    disk_percent=30.0,
                )
            )
            db.add(
                RemoteNode(
                    id=node_id,
                    public_key="B" * 43,
                    name="Render Box",
                    grants=["inventory"],
                    tags=[],
                    registered_at=now,
                    last_seen=now,
                )
            )
            db.flush()
            db.add(
                GpuDevice(
                    node_id=node_id,
                    identity="GPU-0",
                    sampled_at=now,
                    metrics={
                        "id": "GPU-0",
                        "name": "RTX 4090",
                        "backend": "cuda",
                        "memory_kind": "dedicated",
                        "total_mib": 24576.0,
                        "used_mib": 12288.0,
                        "free_mib": 12288.0,
                        "utilization": 65.0,
                        "temperature_c": 58.0,
                        "power_watts": 240.0,
                        "sampled_at": now,
                    },
                )
            )
            db.commit()

        assert (
            record_host_metric_sample(
                engine,
                url,
                now=now - 120,
                min_gap_seconds=30,
                cpu_percent=22.5,
                memory_percent=48.0,
                disk_percent=55.0,
            )
            is True
        )
        # Throttled within 30s
        assert (
            record_host_metric_sample(
                engine,
                url,
                now=now - 110,
                min_gap_seconds=30,
                cpu_percent=99.0,
                memory_percent=99.0,
                disk_percent=99.0,
            )
            is False
        )
        assert (
            record_host_metric_sample(
                engine,
                url,
                now=now - 30,
                min_gap_seconds=30,
                cpu_percent=35.0,
                memory_percent=50.0,
                disk_percent=55.5,
            )
            is True
        )

        # Record remote node + GPU samples and verify >120 point downsampling
        report = AgentReport.model_validate(
            {
                "hostname": "render-01",
                "os": "linux",
                "arch": "amd64",
                "version": "1.1.0",
                "scope": "host",
                "addresses": ["10.0.0.20"],
                "resources": {
                    "cpu_count": 16,
                    "cpu_percent": 41.2,
                    "memory_total": 32 * 1024**3,
                    "memory_used": 16 * 1024**3,
                    "memory_available": 16 * 1024**3,
                    "disk_total": 1000 * 1024**3,
                    "disk_used": 400 * 1024**3,
                },
                "capabilities": ["inventory"],
                "containers": [],
                "gpus": [
                    {
                        "id": "GPU-0",
                        "name": "RTX 4090",
                        "backend": "cuda",
                        "memory_kind": "dedicated",
                        "total_mib": 24576.0,
                        "used_mib": 12288.0,
                        "free_mib": 12288.0,
                        "utilization": 72.0,
                        "temperature_c": 61.0,
                        "power_watts": 265.0,
                        "sampled_at": now,
                    }
                ],
            }
        )
        with Session(engine) as db:
            record_node_metric_samples(db, node_id, report, now)
            # Add 150 synthetic samples for node to exercise downsampling
            for offset in range(150):
                db.add(
                    MetricSample(
                        scope=f"node:{node_id}",
                        sampled_at=now - 3000 + offset * 15,
                        cpu_percent=float(offset % 100),
                        memory_percent=50.0,
                        disk_percent=40.0,
                    )
                )
            db.commit()
            host_rows = db.scalars(
                select(MetricSample).where(MetricSample.scope == "host")
            ).all()
            assert len(host_rows) == 2  # expired row was pruned
    finally:
        engine.dispose()

    app = create_app(Settings(url))
    with TestClient(app, base_url="http://localhost") as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "metrics-admin", "password": admin_pw},
                headers=WRITE,
            ).status_code
            == 200
        )
        scopes = client.get("/api/v1/metrics/scopes")
        assert scopes.status_code == 200
        scope_ids = {item["scope"] for item in scopes.json()}
        assert {"host", f"node:{node_id}", f"gpu:{node_id}:GPU-0"} <= scope_ids

        host_hist = client.get("/api/v1/metrics/history?scope=host&window=1h")
        assert host_hist.status_code == 200
        host_pts = host_hist.json()["points"]
        assert len(host_pts) >= 2
        assert host_pts[0]["cpu_percent"] == 22.5
        assert host_pts[1]["cpu_percent"] == 35.0

        gpu_hist = client.get(
            f"/api/v1/metrics/history?scope=gpu:{node_id}:GPU-0&window=24h"
        )
        assert gpu_hist.status_code == 200
        gpu_pts = gpu_hist.json()["points"]
        assert len(gpu_pts) == 1
        assert gpu_pts[0]["gpu_util"] == 72.0
        assert gpu_pts[0]["gpu_vram_percent"] == 50.0
        assert gpu_pts[0]["gpu_temp_c"] == 61.0

        node_hist = client.get(
            f"/api/v1/metrics/history?scope=node:{node_id}&window=7d"
        )
        assert node_hist.status_code == 200
        assert len(node_hist.json()["points"]) == 120
