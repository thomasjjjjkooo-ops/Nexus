from pathlib import Path

import httpx2 as httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.adapters.docker import DockerAdapter
from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import AuditEvent, build_engine
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}
CID = "d" * 64


def _frame(stream: int, text: str) -> bytes:
    raw = text.encode("utf-8")
    return bytes([stream, 0, 0, 0]) + len(raw).to_bytes(4, "big") + raw


def test_app_stats_and_sse_log_stream_endpoints(tmp_path, monkeypatch) -> None:
    url = f"sqlite:///{(tmp_path / 'docker_sse.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    admin_pw = "docker-sse-fixture-pw"
    try:
        create_admin(engine, "ops-admin", admin_pw)
    finally:
        engine.dispose()

    def fake_docker(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/containers/{CID}/json":
            return httpx.Response(
                200,
                json={
                    "Id": CID,
                    "Config": {"Labels": {"io.nexus.managed": "true"}, "Tty": False},
                    "HostConfig": {"LogConfig": {"Type": "json-file"}},
                    "State": {"Status": "running"},
                },
            )
        if request.url.path == f"/containers/{CID}/stats":
            return httpx.Response(
                200,
                json={
                    "cpu_stats": {
                        "cpu_usage": {"total_usage": 250},
                        "system_cpu_usage": 1000,
                        "online_cpus": 2,
                    },
                    "precpu_stats": {
                        "cpu_usage": {"total_usage": 150},
                        "system_cpu_usage": 500,
                    },
                    "memory_stats": {"usage": 102400, "limit": 204800, "stats": {}},
                    "networks": {"eth0": {"rx_bytes": 1234, "tx_bytes": 5678}},
                    "pids_stats": {"current": 7},
                },
            )
        if request.url.path == f"/containers/{CID}/logs":
            body = _frame(1, "line-alpha\n") + _frame(2, "line-beta\n")
            return httpx.Response(200, content=body)
        return httpx.Response(404)

    app = create_app(Settings(url))
    with TestClient(app, base_url="http://localhost") as client:
        app.state.docker = DockerAdapter(
            httpx.Client(
                transport=httpx.MockTransport(fake_docker), base_url="http://docker"
            ),
            app.state.external,
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "ops-admin", "password": admin_pw},
                headers=WRITE,
            ).status_code
            == 200
        )

        # Register Docker app
        created = client.post(
            "/api/v1/apps",
            json={
                "name": "Inference Worker",
                "kind": "docker",
                "ui_url": "http://127.0.0.1:8080/",
                "container_id": CID,
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        app_id = created.json()["id"]

        # Register External app (stats & log stream must return 409)
        ext = client.post(
            "/api/v1/apps",
            json={
                "name": "External Service",
                "kind": "external",
                "ui_url": "http://127.0.0.1:8081/",
            },
            headers=WRITE,
        )
        assert ext.status_code == 201
        ext_id = ext.json()["id"]
        assert client.get(f"/api/v1/apps/{ext_id}/stats").status_code == 409
        assert client.get(f"/api/v1/apps/{ext_id}/logs/stream").status_code == 409

        # Fetch stats for running Docker app
        stats_resp = client.get(f"/api/v1/apps/{app_id}/stats")
        assert stats_resp.status_code == 200
        stats = stats_resp.json()
        assert stats["cpu_percent"] == 40.0
        assert stats["memory_used"] == 102400
        assert stats["memory_percent"] == 50.0
        assert stats["network_rx_bytes"] == 1234
        assert stats["pids"] == 7

        # Stream logs over SSE
        sse = client.get(f"/api/v1/apps/{app_id}/logs/stream?tail=50&duration=5")
        assert sse.status_code == 200
        assert "text/event-stream" in sse.headers["content-type"]
        text = sse.text
        assert "event: log" in text
        assert '"line-alpha"' in text
        assert '"line-beta"' in text
        assert "event: end" in text

    engine = build_engine(url)
    try:
        with Session(engine) as db:
            actions = db.scalars(select(AuditEvent.action)).all()
            assert "app.logs.stream" in actions
    finally:
        engine.dispose()
