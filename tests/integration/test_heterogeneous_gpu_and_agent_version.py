from pathlib import Path
from time import time

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server import __version__
from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import GpuDevice, RemoteNode, build_engine
from nexus_server.main import create_app
from nexus_server.node_protocol import AgentReport

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_heterogeneous_gpu_protocol_and_agent_version_detection(
    tmp_path, monkeypatch
) -> None:
    now = int(time())
    # Verify rocm and intel backends pass AgentReport protocol validation
    report = AgentReport.model_validate(
        {
            "hostname": "hetero-node",
            "os": "linux",
            "arch": "amd64",
            "version": "1.0.0",
            "scope": "host",
            "addresses": ["10.0.0.55"],
            "resources": {
                "cpu_count": 16,
                "cpu_percent": 15.0,
                "memory_total": 32 * 1024**3,
                "memory_used": 8 * 1024**3,
                "memory_available": 24 * 1024**3,
                "disk_total": 512 * 1024**3,
                "disk_used": 128 * 1024**3,
            },
            "capabilities": ["inventory"],
            "containers": [],
            "gpus": [
                {
                    "id": "rocm-card0",
                    "name": "Radeon RX 7900 XTX",
                    "backend": "rocm",
                    "memory_kind": "dedicated",
                    "total_mib": 24576.0,
                    "used_mib": 4096.0,
                    "free_mib": 20480.0,
                    "utilization": 33.0,
                    "temperature_c": 60.0,
                    "power_watts": 195.0,
                    "sampled_at": now,
                },
                {
                    "id": "intel-xpu-0",
                    "name": "Intel Arc A770",
                    "backend": "intel",
                    "memory_kind": "dedicated",
                    "total_mib": 16384.0,
                    "used_mib": 1024.0,
                    "free_mib": 15360.0,
                    "utilization": 18.0,
                    "temperature_c": 49.0,
                    "power_watts": 85.0,
                    "sampled_at": now,
                },
            ],
        }
    )
    assert [g.backend for g in report.gpus] == ["rocm", "intel"]

    url = f"sqlite:///{(tmp_path / 'hetero.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    admin_pw = "hetero-fixture-pw"
    node_id = "3" * 64
    try:
        create_admin(engine, "hetero-admin", admin_pw)
        with Session(engine) as db:
            db.add(
                RemoteNode(
                    id=node_id,
                    public_key="C" * 43,
                    name="Hetero Lab",
                    grants=["inventory", "logs", "lifecycle"],
                    tags=["rocm", "intel"],
                    report=report.model_dump(mode="json"),
                    registered_at=now,
                    last_seen=now + 600,
                )
            )
            db.flush()
            for gpu in report.gpus:
                db.add(
                    GpuDevice(
                        node_id=node_id,
                        identity=gpu.id,
                        sampled_at=now,
                        metrics=gpu.model_dump(mode="json"),
                    )
                )
            db.commit()
    finally:
        engine.dispose()

    app = create_app(Settings(url, nodes_enabled=True))
    with TestClient(app, base_url="http://localhost") as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "hetero-admin", "password": admin_pw},
                headers=WRITE,
            ).status_code
            == 200
        )

        nodes_resp = client.get("/api/v1/nodes")
        assert nodes_resp.status_code == 200
        payload = nodes_resp.json()
        assert payload["recommended_agent_version"] == __version__
        node = payload["nodes"][0]
        assert node["agent_version"] == "1.0.0"
        assert node["recommended_version"] == __version__
        assert node["version_outdated"] is True
        assert set(node["missing_capabilities"]) == {"logs", "lifecycle"}

        gpu_resp = client.get("/api/v1/gpu")
        assert gpu_resp.status_code == 200
        backends = {d["metrics"]["backend"] for d in gpu_resp.json()["devices"]}
        assert backends == {"rocm", "intel"}
