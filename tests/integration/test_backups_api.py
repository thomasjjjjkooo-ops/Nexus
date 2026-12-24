import base64
import os
from pathlib import Path
from time import time
from uuid import UUID

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.adapters.backup_storage import BackupStorageAdapter
from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import BackupRecord, BackupSchedule
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


@pytest.fixture
def backups_app(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'backups.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    bkey = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    ai_key = Fernet.generate_key().decode()
    bdir = tmp_path / "archives"
    settings = Settings(
        url,
        ai_encryption_key=ai_key,
        backup_key=bkey,
        backup_dir=bdir,
        backup_targets=frozenset({"https://dav.local/nexus"}),
        backup_check_interval_seconds=0,
    )
    app = create_app(settings)
    uploaded: list[str] = []

    def transport_handler(request: httpx2.Request) -> httpx2.Response:
        uploaded.append(str(request.url))
        return httpx2.Response(201)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        create_admin(app.state.engine, "admin", "correct horse battery staple")
        app.state.backups.storage = BackupStorageAdapter(
            httpx2.Client(transport=httpx2.MockTransport(transport_handler)),
            settings.backup_targets,
        )
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "correct horse battery staple"},
            headers=WRITE,
        )
        assert login.status_code == 200
        yield client, app, bdir, ai_key, uploaded


def test_backups_lifecycle_schedules_retention_and_rotation(backups_app):
    client, app, bdir, ai_key, uploaded = backups_app

    # 1) Status reports configured
    status = client.get("/api/v1/backups/status")
    assert status.status_code == 200
    assert status.json()["configured"] is True
    assert status.json()["allowed_targets"] == ["https://dav.local/nexus"]

    # 2) Create manual encrypted backup
    created = client.post("/api/v1/backups", headers=WRITE)
    assert created.status_code == 201
    record = created.json()
    assert record["trigger"] == "manual"
    assert record["status"] == "ready"
    assert (bdir / record["filename"]).is_file()

    # 3) Verify backup integrity
    verified = client.post(f"/api/v1/backups/{record['id']}/verify", headers=WRITE)
    assert verified.status_code == 200
    assert verified.json()["verify_status"] == "valid"

    # 4) Download encrypted archive
    dl = client.get(f"/api/v1/backups/{record['id']}/download")
    assert dl.status_code == 200
    assert dl.content.startswith(b"NEXUS-BACKUP\x01")

    # 5) Corrupted archive fails verify cleanly
    archive_file = bdir / record["filename"]
    raw = bytearray(archive_file.read_bytes())
    raw[-1] ^= 0xFF
    archive_file.write_bytes(bytes(raw))
    bad_verify = client.post(f"/api/v1/backups/{record['id']}/verify", headers=WRITE)
    assert bad_verify.status_code == 422
    assert bad_verify.json()["error"]["code"] == "backup_corrupted"

    # 6) Delete snapshot removes file
    deleted = client.delete(f"/api/v1/backups/{record['id']}", headers=WRITE)
    assert deleted.status_code == 204
    assert not archive_file.exists()

    # 7) Schedule rejects non-allowlisted URL
    denied = client.post(
        "/api/v1/backups/schedules",
        json={
            "name": "Bad Remote",
            "enabled": True,
            "interval_hours": 12,
            "retention_count": 2,
            "remote_kind": "webdav",
            "remote_url": "https://evil.local/upload",
        },
        headers=WRITE,
    )
    assert denied.status_code == 403

    # 8) Create schedule with retention_count=2 and allowlisted WebDAV sync
    sched_cred = "dav-fixture-cred"
    sched = client.post(
        "/api/v1/backups/schedules",
        json={
            "name": "Nightly Encrypted",
            "enabled": True,
            "interval_hours": 24,
            "retention_count": 2,
            "remote_kind": "webdav",
            "remote_url": "https://dav.local/nexus",
            "remote_username": "backup-bot",
            "remote_secret": sched_cred,
        },
        headers=WRITE,
    )
    assert sched.status_code == 201
    sched_id = sched.json()["id"]
    assert sched.json()["has_remote_secret"] is True

    # 9) Master key rotation rewraps BackupSchedule.remote_secret_encrypted
    new_ai_key = Fernet.generate_key().decode()
    with Session(app.state.engine) as db:
        rotated = rewrap(
            db,
            Vault(new_ai_key, ai_key),
            Vault(new_ai_key, ai_key, scope="password"),
        )
        db.commit()
    assert rotated >= 1
    app.state.ai_vault = Vault(new_ai_key)
    app.state.backups.vault = app.state.ai_vault

    # 10) Trigger schedule 3 times (2 manual runs + 1 due scheduler tick) -> retention=2 prunes oldest
    r1 = client.post(f"/api/v1/backups/schedules/{sched_id}/run", headers=WRITE)
    assert r1.status_code == 201
    assert r1.json()["remote_status"] == "synced"
    f1 = bdir / r1.json()["filename"]
    assert f1.is_file()

    r2 = client.post(f"/api/v1/backups/schedules/{sched_id}/run", headers=WRITE)
    assert r2.status_code == 201

    with Session(app.state.engine) as db:
        rec1 = db.get(BackupRecord, r1.json()["id"])
        rec2 = db.get(BackupRecord, r2.json()["id"])
        assert rec1 is not None and rec2 is not None
        rec1.created_at = int(time()) - 120
        rec2.created_at = int(time()) - 60
        row = db.get(BackupSchedule, sched_id)
        assert row is not None
        row.next_run_at = int(time()) - 5
        db.commit()
    assert app.state.backups.tick_schedules() == 1
    assert len(uploaded) == 3

    # Oldest archive was pruned from disk and marked pruned in DB
    assert not f1.exists()
    all_records = client.get("/api/v1/backups").json()
    by_id = {item["id"]: item for item in all_records}
    assert by_id[r1.json()["id"]]["status"] == "pruned"
    assert sum(1 for item in all_records if item["status"] == "ready") == 2


def test_retention_keeps_newest_and_last_good_remote(backups_app, monkeypatch):
    client, app, bdir, _, _ = backups_app
    schedule = client.post(
        "/api/v1/backups/schedules",
        json={
            "name": "Hourly",
            "retention_count": 1,
            "remote_kind": "webdav",
            "remote_url": "https://dav.local/nexus",
            "remote_prune": True,
        },
        headers=WRITE,
    ).json()
    run = f"/api/v1/backups/schedules/{schedule['id']}/run"
    # Make the newer snapshot sort before the previous UUID in the same second.
    ids = iter(UUID(int=n << 96) for n in (3, 2, 1))
    monkeypatch.setattr("nexus_server.backups_api.uuid4", lambda: next(ids))
    monkeypatch.setattr("nexus_server.backups_api.time", lambda: 1800000000)
    deleted = []
    attempts = iter([201, 503, 201])

    def remote(request):
        if request.method == "DELETE":
            deleted.append(request.url.path.rsplit("/", 1)[1])
            return httpx2.Response(204)
        return httpx2.Response(next(attempts))

    app.state.backups.storage.client = httpx2.Client(
        transport=httpx2.MockTransport(remote)
    )
    first = client.post(run, headers=WRITE).json()
    second = client.post(run, headers=WRITE).json()
    assert second["remote_status"] == "failed"
    assert (bdir / second["filename"]).is_file()
    assert not (bdir / first["filename"]).exists()
    assert not deleted
    third = client.post(run, headers=WRITE).json()
    assert third["remote_status"] == "synced"
    assert (bdir / third["filename"]).is_file()
    assert client.get("/api/v1/backups").json()[0]["id"] == third["id"]
    assert deleted == [first["filename"]]


def test_remote_credentials_stay_with_their_target(backups_app):
    client, app, _, _, _ = backups_app
    path = "/api/v1/backups/schedules"
    settings = {
        "name": "remote",
        "remote_kind": "webdav",
        "remote_url": "https://dav.local/nexus",
    }
    created = client.post(
        path,
        json={
            **settings,
            "remote_username": "backup-user",
            "remote_secret": "fixture-value",
        },
        headers=WRITE,
    ).json()
    schedule_id = created["id"]
    settings["remote_url"] = "https://other.local/backups"
    adapter = app.state.backups.storage
    adapter.allowed_targets = adapter.allowed_targets | {settings["remote_url"]}
    sent = []

    def remote(request):
        sent.append(request.headers.get("authorization"))
        return httpx2.Response(207)

    adapter.client = httpx2.Client(transport=httpx2.MockTransport(remote))
    result = client.post(
        "/api/v1/backups/remote/test",
        json={"schedule_id": schedule_id, "remote_url": settings["remote_url"]},
        headers=WRITE,
    )
    assert result.status_code == 200
    assert sent == [None]
    updated = client.put(f"{path}/{schedule_id}", json=settings, headers=WRITE)
    assert updated.json()["has_remote_secret"] is False


def test_remote_key_failure_keeps_local_archive_registered(backups_app):
    client, app, bdir, _, _ = backups_app
    schedule = client.post(
        "/api/v1/backups/schedules",
        json={
            "name": "scheduled",
            "remote_kind": "webdav",
            "remote_url": "https://dav.local/nexus",
            "remote_secret": "fixture-value",
            "remote_prune": True,
        },
        headers=WRITE,
    ).json()
    app.state.backups.vault = Vault(Fernet.generate_key().decode())
    result = client.post(
        f"/api/v1/backups/schedules/{schedule['id']}/run", headers=WRITE
    )
    assert result.status_code == 201
    record = result.json()
    assert record["status"] == "ready"
    assert record["remote_status"] == "failed"
    assert (bdir / record["filename"]).is_file()
    assert "fixture-value" not in result.text
    assert client.get("/api/v1/backups").json()[0]["id"] == record["id"]
