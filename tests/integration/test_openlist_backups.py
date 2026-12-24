import base64
import os
from pathlib import Path
from time import time

import httpx2
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.adapters.backup_storage import BackupStorageAdapter
from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import BackupRecord
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_webdav_openlist_streaming_mkcol_browse_pull_and_remote_prune(
    tmp_path, monkeypatch
):
    url = f"sqlite:///{(tmp_path / 'openlist_backups.db').as_posix()}"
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
        backup_targets=frozenset({"https://openlist.local/dav/nexus"}),
        backup_check_interval_seconds=0,
    )
    app = create_app(settings)

    collection_created = False
    remote_store: dict[str, bytes] = {}
    calls: list[tuple[str, str, str | None]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal collection_created
        method = request.method
        req_url = str(request.url)
        auth = request.headers.get("authorization")
        calls.append((method, req_url, auth))

        if method == "MKCOL":
            collection_created = True
            return httpx2.Response(201)

        if method == "PROPFIND":
            depth = request.headers.get("depth", "0")
            if depth == "0":
                return httpx2.Response(207 if collection_created else 404)
            responses = [
                "<D:response><D:href>/dav/nexus/</D:href>"
                "<D:propstat><D:prop><D:resourcetype><D:collection/></D:resourcetype></D:prop></D:propstat></D:response>"
            ]
            for name, payload in remote_store.items():
                responses.append(
                    f"<D:response><D:href>/dav/nexus/{name}</D:href>"
                    f"<D:propstat><D:prop>"
                    f"<D:getcontentlength>{len(payload)}</D:getcontentlength>"
                    f"<D:getlastmodified>Mon, 07 Dec 2026 00:00:00 GMT</D:getlastmodified>"
                    f"</D:prop></D:propstat></D:response>"
                )
            responses.append(
                "<D:response><D:href>/dav/nexus/ignored.txt</D:href>"
                "<D:propstat><D:prop><D:getcontentlength>5</D:getcontentlength></D:prop></D:propstat></D:response>"
            )
            xml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<D:multistatus xmlns:D="DAV:">'
                + "".join(responses)
                + "</D:multistatus>"
            )
            return httpx2.Response(207, text=xml)

        if method == "PUT":
            if not collection_created:
                return httpx2.Response(409)
            filename = req_url.rsplit("/", 1)[-1]
            body = request.read()
            assert int(request.headers["content-length"]) == len(body)
            remote_store[filename] = body
            return httpx2.Response(201)

        if method == "GET":
            filename = req_url.rsplit("/", 1)[-1]
            if filename not in remote_store:
                return httpx2.Response(404)
            return httpx2.Response(200, content=remote_store[filename])

        if method == "DELETE":
            filename = req_url.rsplit("/", 1)[-1]
            remote_store.pop(filename, None)
            return httpx2.Response(204)

        return httpx2.Response(405)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        create_admin(app.state.engine, "admin", "correct horse battery staple")
        app.state.backups.storage = BackupStorageAdapter(
            httpx2.Client(transport=httpx2.MockTransport(handler)),
            settings.backup_targets,
        )
        client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "correct horse battery staple"},
            headers=WRITE,
        )

        # Store OpenList WebDAV credential in Password Manager
        pw = client.post(
            "/api/v1/passwords",
            json={
                "application": "OpenList WebDAV",
                "username": "dav-admin",
                "password": "dav-super-secret",
            },
            headers=WRITE,
        )
        assert pw.status_code == 201
        pw_id = pw.json()["id"]

        # Test connection before collection exists -> ok=True, collection_exists=False
        test_res = client.post(
            "/api/v1/backups/remote/test",
            json={
                "remote_kind": "webdav",
                "remote_url": "https://openlist.local/dav/nexus",
                "remote_secret_ref": pw_id,
            },
            headers=WRITE,
        )
        assert test_res.status_code == 200
        assert test_res.json()["ok"] is True
        assert test_res.json()["collection_exists"] is False
        expected_basic = "Basic " + base64.b64encode(
            b"dav-admin:dav-super-secret"
        ).decode("ascii")
        assert calls[-1][2] == expected_basic

        # Create schedule referencing Password Manager with retention_count=1 and remote_prune=True
        sched = client.post(
            "/api/v1/backups/schedules",
            json={
                "name": "OpenList WebDAV Sync",
                "enabled": True,
                "interval_hours": 24,
                "retention_count": 1,
                "remote_kind": "webdav",
                "remote_url": "https://openlist.local/dav/nexus",
                "remote_secret_ref": pw_id,
                "remote_prune": True,
            },
            headers=WRITE,
        )
        assert sched.status_code == 201
        sched_data = sched.json()
        sched_id = sched_data["id"]
        assert sched_data["remote_username"] == "dav-admin"
        assert sched_data["has_remote_secret"] is True
        assert sched_data["remote_prune"] is True

        # First run hits 409, auto-creates collection via MKCOL, and retries PUT cleanly
        r1 = client.post(f"/api/v1/backups/schedules/{sched_id}/run", headers=WRITE)
        assert r1.status_code == 201
        f1 = r1.json()["filename"]
        assert r1.json()["remote_status"] == "synced"
        assert collection_created is True
        assert f1 in remote_store

        # List remote archives -> only .nxsbak appears
        listed = client.get(f"/api/v1/backups/schedules/{sched_id}/remote")
        assert listed.status_code == 200
        assert [item["filename"] for item in listed.json()] == [f1]

        # Delete local copy of f1, then pull & verify back from OpenList WebDAV
        del_local = client.delete(f"/api/v1/backups/{r1.json()['id']}", headers=WRITE)
        assert del_local.status_code == 204
        assert not (bdir / f1).exists()

        valid = remote_store[f1]
        remote_store[f1] = b"incomplete transfer"
        invalid = client.post(
            f"/api/v1/backups/schedules/{sched_id}/remote/{f1}/pull",
            headers=WRITE,
        )
        assert invalid.status_code == 422
        assert not list(bdir.iterdir())
        remote_store[f1] = valid

        pulled = client.post(
            f"/api/v1/backups/schedules/{sched_id}/remote/{f1}/pull",
            headers=WRITE,
        )
        assert pulled.status_code == 201
        assert pulled.json()["filename"] == f1
        assert pulled.json()["verify_status"] == "valid"
        assert (bdir / f1).is_file()

        # Make pulled record older, run schedule again -> retention=1 prunes f1 both locally AND remotely
        with Session(app.state.engine) as db:
            rec = db.get(BackupRecord, pulled.json()["id"])
            assert rec is not None
            rec.created_at = int(time()) - 120
            db.commit()

        r2 = client.post(f"/api/v1/backups/schedules/{sched_id}/run", headers=WRITE)
        assert r2.status_code == 201
        f2 = r2.json()["filename"]
        assert f1 not in remote_store
        assert f2 in remote_store

        # Manual remote delete removes f2 from WebDAV
        del_remote = client.delete(
            f"/api/v1/backups/schedules/{sched_id}/remote/{f2}",
            headers=WRITE,
        )
        assert del_remote.status_code == 204
        assert f2 not in remote_store
        assert client.get("/api/v1/backups").json()[0]["remote_status"] is None
