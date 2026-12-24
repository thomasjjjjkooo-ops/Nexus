import base64
import json
import os
from pathlib import Path
from secrets import token_urlsafe
from time import time

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.accounts import enroll
from nexus_server.admin import create_admin
from nexus_server.auth import COOKIE, token_digest
from nexus_server.backup import create as create_backup
from nexus_server.backup import restore as restore_backup
from nexus_server.config import Settings
from nexus_server.db import (
    AlertChannel,
    Application,
    AuditEvent,
    GpuDevice,
    LoginSession,
    RemoteNode,
    ServiceHeartbeat,
    User,
    build_engine,
)
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

API = "/api/v1"
WRITE = {"X-Nexus-Request": "1"}
ADMIN_ACCOUNT = {"username": "alerts-admin", "password": "alerts-test-password-123"}


def _setup_db(tmp_path: Path, monkeypatch, name: str = "alerts.db") -> tuple[str, str]:
    url = f"sqlite:///{(tmp_path / name).as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    alembic_cfg = Path(__file__).resolve().parents[2] / "apps/server/alembic.ini"
    command.upgrade(Config(str(alembic_cfg)), "head")
    engine = build_engine(url)
    try:
        create_admin(engine, ADMIN_ACCOUNT["username"], ADMIN_ACCOUNT["password"])
    finally:
        engine.dispose()
    return url, Fernet.generate_key().decode()


def _login_admin(client: TestClient) -> None:
    res = client.post(API + "/auth/login", json=ADMIN_ACCOUNT, headers=WRITE)
    assert res.status_code == 200


def test_alerts_crud_test_push_maintenance_silence_and_cooldown(tmp_path, monkeypatch):
    base_url = "http://hooks.local"
    received: list[dict] = []

    def handler(request):
        assert app.state.engine.pool.checkedout() == 0
        received.append(
            {
                "path": request.url.path,
                "headers": dict(request.headers.items()),
                "body": json.loads(request.content.decode("utf-8"))
                if request.content
                else {},
            }
        )
        return Response(200)

    db_url, enc_key = _setup_db(tmp_path, monkeypatch)
    settings = Settings(
        database_url=db_url,
        ai_encryption_key=enc_key,
        monitor_interval_seconds=0,
        alert_targets=frozenset({base_url}),
    )
    app = create_app(settings)
    with (
        TestClient(app, base_url="http://127.0.0.1") as client,
        Client(transport=MockTransport(handler)) as mock_http,
    ):
        app.state.notifications.client = mock_http
        assert client.get(API + "/alerts").status_code == 401
        _login_admin(client)

        denied = client.post(
            API + "/alerts/channels",
            json={
                "name": "Bad Hook",
                "kind": "webhook",
                "target": "http://outside.local/evil",
            },
            headers=WRITE,
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "alert_target_not_allowed"

        created = client.post(
            API + "/alerts/channels",
            json={
                "name": "Ops Webhook",
                "kind": "webhook",
                "target": f"{base_url}/ops",
                "config": {"auth_mode": "hmac"},
                "secret": "webhook-signing-secret",
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        channel = created.json()
        assert channel["has_secret"] is True
        assert "webhook-signing-secret" not in json.dumps(channel)
        with Session(app.state.engine) as db:
            event = db.scalar(
                select(AuditEvent).where(AuditEvent.action == "alert.channel.create")
            )
            assert (event.subject, event.outcome) == (channel["id"], "success")

        dup = client.post(
            API + "/alerts/channels",
            json={
                "name": "Ops Webhook",
                "kind": "webhook",
                "target": f"{base_url}/ops",
            },
            headers=WRITE,
        )
        assert dup.status_code == 409

        tested = client.post(
            f"{API}/alerts/channels/{channel['id']}/test", headers=WRITE
        )
        assert tested.status_code == 200
        assert tested.json()["status"] == "sent"
        assert len(received) == 1
        assert received[0]["path"] == "/ops"
        assert "x-nexus-signature" in received[0]["headers"]

        r_service = client.post(
            API + "/alerts/rules",
            json={
                "name": "Critical Service Down",
                "event_type": "service_down",
                "channel_id": channel["id"],
                "threshold": 2,
                "cooldown_seconds": 600,
            },
            headers=WRITE,
        )
        assert r_service.status_code == 201

        r_node = client.post(
            API + "/alerts/rules",
            json={
                "name": "Node Offline",
                "event_type": "node_offline",
                "channel_id": channel["id"],
                "cooldown_seconds": 600,
                "silence_during_maintenance": True,
            },
            headers=WRITE,
        )
        assert r_node.status_code == 201

        r_gpu = client.post(
            API + "/alerts/rules",
            json={
                "name": "GPU Overheat",
                "event_type": "gpu_temp_high",
                "channel_id": channel["id"],
                "threshold": 80,
                "cooldown_seconds": 600,
                "silence_during_maintenance": True,
            },
            headers=WRITE,
        )
        assert r_gpu.status_code == 201

        now = int(time())
        with Session(app.state.engine) as db:
            db.add(
                Application(
                    id="11111111-1111-1111-1111-111111111111",
                    name="Ollama API",
                    kind="external",
                    ui_url="http://127.0.0.1:11434/",
                    health_url="http://127.0.0.1:11434/",
                )
            )
            db.add_all(
                [
                    ServiceHeartbeat(
                        application_id="11111111-1111-1111-1111-111111111111",
                        checked_at=now - 30,
                        status="down",
                        state="offline",
                        health="unreachable",
                        latency_ms=None,
                    ),
                    ServiceHeartbeat(
                        application_id="11111111-1111-1111-1111-111111111111",
                        checked_at=now - 5,
                        status="down",
                        state="offline",
                        health="unreachable",
                        latency_ms=None,
                    ),
                ]
            )
            db.add(
                RemoteNode(
                    id="a" * 64,
                    public_key="P" * 43,
                    name="Maint Node",
                    grants=["inventory"],
                    registered_at=now - 1000,
                    last_seen=now - 500,
                    maintenance_at=now - 60,
                    maintenance_reason="GPU driver upgrade",
                    tags=[],
                )
            )
            db.add(
                RemoteNode(
                    id="b" * 64,
                    public_key="Q" * 43,
                    name="Active GPU Node",
                    grants=["inventory"],
                    registered_at=now - 1000,
                    last_seen=now - 5,
                    tags=[],
                )
            )
            db.flush()
            db.add(
                GpuDevice(
                    node_id="b" * 64,
                    identity="gpu-0",
                    sampled_at=now - 5,
                    metrics={"name": "RTX 4090", "temperature_c": 88.5},
                )
            )
            db.commit()

        ev1 = client.post(API + "/alerts/evaluate", headers=WRITE)
        assert ev1.status_code == 200
        body1 = ev1.json()
        assert body1["triggered"] == 2
        assert body1["suppressed"] == 1
        assert body1["failed"] == 0
        assert len(received) == 3

        ev2 = client.post(API + "/alerts/evaluate", headers=WRITE)
        assert ev2.status_code == 200
        assert ev2.json()["triggered"] == 0
        assert ev2.json()["suppressed"] == 0

        overview = client.get(API + "/alerts").json()
        statuses = [item["status"] for item in overview["deliveries"]]
        assert "suppressed" in statuses
        assert "sent" in statuses
        suppressed_entry = next(
            item for item in overview["deliveries"] if item["status"] == "suppressed"
        )
        assert suppressed_entry["error"] == "node_maintenance"


def test_inflight_alert_reserves_cooldown_and_failure_allows_retry(
    tmp_path, monkeypatch
):
    url, key = _setup_db(tmp_path, monkeypatch)
    target = "https://hooks.example"
    app = create_app(
        Settings(
            database_url=url, ai_encryption_key=key, alert_targets=frozenset({target})
        )
    )
    attempts = []

    def trigger():
        return app.state.alerts.dispatch_event(
            "backup_failed", subject="Backup failed", summary="Test", now=1000
        )

    def handler(request):
        assert app.state.engine.pool.checkedout() == 0
        attempts.append(request)
        assert len(attempts) <= 2
        assert trigger().triggered == 0
        return Response(500 if len(attempts) == 1 else 200)

    with (
        TestClient(app, base_url="http://127.0.0.1") as client,
        Client(transport=MockTransport(handler)) as mock,
    ):
        app.state.notifications.client = mock
        _login_admin(client)
        channel = client.post(
            API + "/alerts/channels",
            json={"name": "Ops", "kind": "webhook", "target": target},
            headers=WRITE,
        ).json()
        result = client.post(
            API + "/alerts/rules",
            json={
                "name": "Backup",
                "channel_id": channel["id"],
                "event_type": "backup_failed",
                "cooldown_seconds": 60,
            },
            headers=WRITE,
        )
        assert result.status_code == 201
        assert trigger().failed == 1
        assert trigger().triggered == 1
        assert trigger().triggered == 0
        assert len(attempts) == 2


def test_notification_tokens_are_private_bound_to_target_and_rotatable(
    tmp_path, monkeypatch
):
    url, key = _setup_db(tmp_path, monkeypatch)
    target = "https://hooks.example"
    app = create_app(
        Settings(
            database_url=url, ai_encryption_key=key, alert_targets=frozenset({target})
        )
    )
    received = []

    def handler(request):
        assert app.state.engine.pool.checkedout() == 0
        received.append(request)
        if len(received) == 2:
            return Response(200, json={"errcode": 310000, "errmsg": str(request.url)})
        return Response(200, json={"errcode": 0})

    with (
        TestClient(app, base_url="http://127.0.0.1") as client,
        Client(transport=MockTransport(handler)) as mock,
    ):
        app.state.notifications.client = mock
        _login_admin(client)
        data = {"name": "DingTalk", "kind": "dingtalk", "target": target + "/ops"}
        token = token_urlsafe(24)
        created = client.post(
            API + "/alerts/channels",
            headers=WRITE,
            json={**data, "config": {"access_token": token}, "secret": "sign-key"},
        )
        assert created.status_code == 201
        assert (
            token not in created.text and token not in client.get(API + "/alerts").text
        )
        channel_id = created.json()["id"]
        endpoint = API + "/alerts/channels/" + channel_id
        assert created.json()["config"]["has_access_token"] is True
        with Session(app.state.engine) as db:
            row = db.get(AlertChannel, channel_id)
            assert token not in json.dumps(row.config)
            next_key = Fernet.generate_key().decode()
            rewrap(db, Vault(next_key, key), Vault(next_key, key, scope="password"))
            db.commit()
        app.state.ai_vault = app.state.alerts.vault = Vault(next_key)
        renamed = client.put(endpoint, json={**data, "name": "Renamed"}, headers=WRITE)
        assert renamed.json()["config"]["has_access_token"] is True
        assert client.post(endpoint + "/test", headers=WRITE).json()["status"] == "sent"
        assert (
            received[-1].url.params["access_token"] == token
            and "sign" in received[-1].url.params
        )
        rejected = client.post(endpoint + "/test", headers=WRITE)
        assert rejected.json()["status"] == "failed"
        assert token not in rejected.text
        assert token not in client.get(API + "/alerts").text
        changed = client.put(
            endpoint, json={**data, "target": target + "/new"}, headers=WRITE
        ).json()
        assert not changed["has_secret"]
        assert not changed["config"].get("has_access_token")


def test_alerts_rbac_secret_rotation_and_backup_restore(tmp_path, monkeypatch):
    base_url = "http://hooks.local"
    db_url, old_key = _setup_db(tmp_path, monkeypatch, "alerts-rot.db")
    new_key = Fernet.generate_key().decode()
    settings = Settings(
        database_url=db_url,
        ai_encryption_key=old_key,
        monitor_interval_seconds=0,
        alert_targets=frozenset({base_url}),
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _login_admin(client)
        res = client.post(
            API + "/alerts/channels",
            json={
                "name": "Rotation Hook",
                "kind": "webhook",
                "target": f"{base_url}/rot",
                "secret": "rotate-me-secret",
            },
            headers=WRITE,
        )
        assert res.status_code == 201
        channel_id = res.json()["id"]

        with Session(app.state.engine) as db:
            enroll(db, "https://idp.example", "viewer-1", "viewer-user", "viewer")
            viewer = db.scalar(select(User).where(User.username == "viewer-user"))
            raw_token = token_urlsafe(32)
            db.add(
                LoginSession(
                    token_hash=token_digest(raw_token),
                    user_id=viewer.id,
                    expires_at=int(time()) + 3600,
                )
            )
            db.commit()

        client.cookies.clear()
        client.cookies.set(COOKIE, raw_token)
        overview = client.get(API + "/alerts")
        assert overview.status_code == 200
        assert overview.json()["allowed_targets"] == []
        assert base_url not in overview.text
        assert overview.json()["channels"][0]["config"] == {}
        assert (
            client.post(
                API + "/alerts/channels",
                json={
                    "name": "Viewer Hook",
                    "kind": "webhook",
                    "target": f"{base_url}/v",
                },
                headers=WRITE,
            ).status_code
            == 403
        )

    engine = build_engine(db_url)
    try:
        with Session(engine) as db:
            count = rewrap(
                db,
                Vault(new_key, old_key),
                Vault(new_key, old_key, scope="password"),
            )
            db.commit()
            assert count == 1
        with Session(engine) as db:
            saved = db.get(AlertChannel, channel_id)
            assert saved is not None
            assert Vault(new_key).open(saved.secret_encrypted) == "rotate-me-secret"
    finally:
        engine.dispose()

    bkey = base64.urlsafe_b64encode(os.urandom(32))
    archive = tmp_path / "alerts.nxbackup"
    restored = tmp_path / "restored.db"
    alembic_cfg = Config(
        str(Path(__file__).resolve().parents[2] / "apps/server/alembic.ini")
    )
    create_backup(tmp_path / "alerts-rot.db", archive, base64.urlsafe_b64decode(bkey))
    restore_backup(
        archive, restored, base64.urlsafe_b64decode(bkey), config=alembic_cfg
    )
    restored_engine = build_engine(f"sqlite:///{restored.as_posix()}")
    try:
        with Session(restored_engine) as db:
            saved = db.get(AlertChannel, channel_id)
            assert saved is not None
            assert saved.name == "Rotation Hook"
            assert Vault(new_key).open(saved.secret_encrypted) == "rotate-me-secret"
    finally:
        restored_engine.dispose()
