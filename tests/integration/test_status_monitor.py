from pathlib import Path
from secrets import token_urlsafe
from time import time
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus_server.accounts import enroll
from nexus_server.adapters.external import ExternalAdapter, HttpProbe
from nexus_server.admin import create_admin
from nexus_server.auth import COOKIE, token_digest
from nexus_server.config import Settings
from nexus_server.db import LoginSession, ServiceHeartbeat, User, build_engine
from nexus_server.main import create_app

API = "/api/v1"
WRITE = {"X-Nexus-Request": "1"}
ACCOUNT = {"username": "monitor-admin", "password": "monitor-test-password-123"}
PROBE_UP = "http://service.internal/up"
PROBE_FLAKY = "http://service.internal/flaky"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'monitor.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    config = Path(__file__).resolve().parents[2] / "apps/server/alembic.ini"
    command.upgrade(Config(str(config)), "head")
    return Settings(
        database_url=url,
        health_targets=frozenset({PROBE_UP, PROBE_FLAKY}),
        monitor_interval_seconds=0,
        monitor_retention_days=30,
    )


def login(client, username=ACCOUNT["username"], password=ACCOUNT["password"]):
    response = client.post(
        API + "/auth/login",
        json={"username": username, "password": password},
        headers=WRITE,
    )
    assert response.status_code == 200
    return response


def test_monitor_check_uptime_incidents_pruning_and_cascade(settings):
    engine = build_engine(settings.database_url)
    try:
        create_admin(engine, ACCOUNT["username"], ACCOUNT["password"])
    finally:
        engine.dispose()

    flaky_status = {"code": 200}

    def fake_probe(request):
        if str(request.url) == PROBE_UP:
            return Response(200)
        return Response(flaky_status["code"])

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get(API + "/monitors").status_code == 401
        with Client(transport=MockTransport(fake_probe)) as transport:
            app.state.external = ExternalAdapter(
                HttpProbe(transport, settings.health_targets)
            )
            login(client)

            up_response = client.post(
                API + "/apps",
                json={
                    "name": "Gateway",
                    "kind": "external",
                    "ui_url": "https://gateway.example/",
                    "health_url": PROBE_UP,
                },
                headers=WRITE,
            )
            assert up_response.status_code == 201
            flaky_app = client.post(
                API + "/apps",
                json={
                    "name": "Worker",
                    "kind": "external",
                    "ui_url": "https://worker.example/",
                    "health_url": PROBE_FLAKY,
                },
                headers=WRITE,
            ).json()

            # Missing write header rejected on POST /monitors/check
            assert client.post(API + "/monitors/check", json={}).status_code == 403

            # Trigger 1: both healthy
            first = client.post(API + "/monitors/check", json={}, headers=WRITE)
            assert first.status_code == 200
            assert first.json()["checked"] == 2

            # Seed deterministic historical timeline for Worker: up -> down -> down -> up -> down
            now = int(time())
            with Session(app.state.engine) as db:
                db.add_all(
                    [
                        ServiceHeartbeat(
                            application_id=flaky_app["id"],
                            checked_at=now - 40 * 86400,
                            status="down",
                            state="offline",
                            health="unreachable",
                            latency_ms=None,
                        ),
                        ServiceHeartbeat(
                            application_id=flaky_app["id"],
                            checked_at=now - 600,
                            status="up",
                            state="online",
                            health="healthy",
                            latency_ms=15,
                        ),
                        ServiceHeartbeat(
                            application_id=flaky_app["id"],
                            checked_at=now - 420,
                            status="down",
                            state="online",
                            health="unhealthy",
                            latency_ms=80,
                        ),
                        ServiceHeartbeat(
                            application_id=flaky_app["id"],
                            checked_at=now - 300,
                            status="up",
                            state="online",
                            health="healthy",
                            latency_ms=25,
                        ),
                    ]
                )
                db.commit()

            # Trigger 2: Worker goes down
            flaky_status["code"] = 503
            second = client.post(
                API + "/monitors/check",
                json={"app_id": flaky_app["id"]},
                headers=WRITE,
            )
            assert second.status_code == 200 and second.json()["checked"] == 1

            overview = client.get(API + "/monitors?window=24h&bars=20").json()
            assert overview["summary"]["total"] == 2
            assert overview["summary"]["up"] == 1
            assert overview["summary"]["down"] == 1
            by_name = {item["name"]: item for item in overview["monitors"]}
            assert by_name["Gateway"]["current_status"] == "up"
            assert by_name["Gateway"]["uptime_24h"] == 100.0
            assert by_name["Gateway"]["current_latency_ms"] is not None
            assert by_name["Worker"]["current_status"] == "down"
            assert by_name["Worker"]["uptime_24h"] == 60.0
            assert len(by_name["Worker"]["heartbeats"]) >= 4

            detail = client.get(
                API + f"/monitors/{flaky_app['id']}?window=24h&limit=50"
            ).json()
            assert detail["p95_latency_ms"] is not None
            assert len(detail["incidents"]) == 2
            assert detail["incidents"][0]["ongoing"] is True
            assert detail["incidents"][0]["status"] == "down"
            assert detail["incidents"][1]["ongoing"] is False
            assert detail["incidents"][1]["duration_seconds"] == 120

            # Unknown app returns 404
            missing = str(uuid4())
            assert client.get(API + f"/monitors/{missing}").status_code == 404
            assert (
                client.post(
                    API + "/monitors/check", json={"app_id": missing}, headers=WRITE
                ).status_code
                == 404
            )

            # Prune removes rows older than retention_days
            app.state.monitor_worker.last_prune = 0
            app.state.monitor_worker.prune_if_due(now)
            with Session(app.state.engine) as db:
                oldest = db.scalar(
                    select(func.min(ServiceHeartbeat.checked_at)).where(
                        ServiceHeartbeat.application_id == flaky_app["id"]
                    )
                )
                assert oldest is not None and oldest >= now - 30 * 86400

            # Deleting application cascades heartbeats
            assert (
                client.delete(
                    API + f"/apps/{flaky_app['id']}", headers=WRITE
                ).status_code
                == 204
            )
            with Session(app.state.engine) as db:
                remaining = db.scalar(
                    select(func.count(ServiceHeartbeat.id)).where(
                        ServiceHeartbeat.application_id == flaky_app["id"]
                    )
                )
                assert remaining == 0


def test_monitor_rbac_viewer_read_only(settings):
    engine = build_engine(settings.database_url)
    viewer_token = token_urlsafe(32)
    operator_token = token_urlsafe(32)
    try:
        create_admin(engine, ACCOUNT["username"], ACCOUNT["password"])
        with Session(engine) as db:
            enroll(db, "https://idp.example", "viewer-sub", "monitor-viewer", "viewer")
            enroll(
                db,
                "https://idp.example",
                "operator-sub",
                "monitor-operator",
                "operator",
            )
            viewer_id = db.scalar(
                select(User.id).where(User.username == "monitor-viewer")
            )
            operator_id = db.scalar(
                select(User.id).where(User.username == "monitor-operator")
            )
            expires = int(time()) + 3600
            db.add_all(
                [
                    LoginSession(
                        token_hash=token_digest(viewer_token),
                        user_id=viewer_id,
                        expires_at=expires,
                    ),
                    LoginSession(
                        token_hash=token_digest(operator_token),
                        user_id=operator_id,
                        expires_at=expires,
                    ),
                ]
            )
            db.commit()
    finally:
        engine.dispose()

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.cookies.set(COOKIE, viewer_token)
        assert client.get(API + "/monitors").status_code == 200
        denied = client.post(API + "/monitors/check", json={}, headers=WRITE)
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "permission_denied"

        client.cookies.set(COOKIE, operator_token)
        allowed = client.post(API + "/monitors/check", json={}, headers=WRITE)
        assert allowed.status_code == 200
        assert allowed.json()["checked"] == 0
