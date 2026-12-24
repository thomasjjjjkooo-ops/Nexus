import json
from pathlib import Path

import httpx2
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.adapters.notifications import NotificationAdapter
from nexus_server.adapters.openlist import OpenListAdapter
from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_openlist_full_lifecycle_alerts_tasks_files_and_rotation(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'openlist_api.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    ai_key = Fernet.generate_key().decode()
    settings = Settings(
        database_url=url,
        ai_encryption_key=ai_key,
        openlist_targets=frozenset(
            {"http://openlist.local:5244", "https://other.local"}
        ),
        openlist_poll_interval_seconds=0,
        alert_targets=frozenset({"https://hooks.local/alerts"}),
    )
    app = create_app(settings)

    storages_state = [
        {
            "id": 1,
            "mount_path": "/onedrive",
            "driver": "Onedrive",
            "status": "work",
            "disabled": False,
            "remark": "Main cloud",
            "order": 0,
            "addition": json.dumps(
                {
                    "root_folder_path": "/Files",
                    "refresh_token": "super-secret-oauth-refresh-token",
                    "client_secret": "super-secret-client-secret",
                }
            ),
        },
        {
            "id": 2,
            "mount_path": "/gdrive",
            "driver": "GoogleDrive",
            "status": "token expired: invalid_grant",
            "disabled": False,
            "remark": "Needs reauth",
            "order": 1,
            "addition": json.dumps({"access_token": "secret-gdrive-token"}),
        },
    ]
    tasks_state = {
        "offline_download": {
            "undone": [
                {
                    "id": "dl-1",
                    "name": "model.gguf",
                    "state": 5,
                    "status": "retrying",
                    "progress": 42.5,
                    "error": "connection reset",
                }
            ],
            "done": [
                {
                    "id": "dl-0",
                    "name": "finished.zip",
                    "state": 2,
                    "status": "done",
                    "progress": 100.0,
                    "error": "",
                }
            ],
        }
    }
    actions_seen: list[str] = []
    webhook_events: list[dict] = []

    def openlist_handler(request: httpx2.Request) -> httpx2.Response:
        # All sessions use BEGIN IMMEDIATE. A slow server must not block local writes.
        assert app.state.engine.pool.checkedout() == 0
        path = request.url.path
        query = str(
            request.url.query.decode()
            if isinstance(request.url.query, bytes)
            else request.url.query
        )
        if path == "/ping":
            return httpx2.Response(200, text="pong")
        if path == "/api/auth/login":
            body = json.loads(request.read())
            if (
                body.get("username") == "admin"
                and body.get("password") == "ol-admin-pass"
            ):
                return httpx2.Response(
                    200,
                    json={
                        "code": 200,
                        "message": "success",
                        "data": {"token": "jwt-tok-1"},
                    },
                )
            return httpx2.Response(
                200, json={"code": 401, "message": "invalid credentials", "data": None}
            )
        auth = request.headers.get("authorization")
        if auth not in ("ol-permanent-token", "jwt-tok-1"):
            return httpx2.Response(
                200, json={"code": 401, "message": "unauthorized", "data": None}
            )
        if path == "/api/admin/storage/list":
            return httpx2.Response(
                200,
                json={
                    "code": 200,
                    "message": "success",
                    "data": {"content": storages_state, "total": len(storages_state)},
                },
            )
        if path in ("/api/admin/storage/enable", "/api/admin/storage/disable"):
            actions_seen.append(f"{path}?{query}")
            sid = int(query.split("=")[-1])
            for item in storages_state:
                if item["id"] == sid:
                    item["disabled"] = path.endswith("/disable")
            return httpx2.Response(200, json={"code": 200, "message": "success"})
        if path == "/api/admin/storage/load_all":
            actions_seen.append(path)
            return httpx2.Response(200, json={"code": 200, "message": "success"})
        if path.startswith("/api/admin/task/"):
            parts = path.split("/")
            kind, op = parts[4], parts[5]
            if op in ("undone", "done"):
                data = tasks_state.get(kind, {}).get(op, [])
                return httpx2.Response(
                    200, json={"code": 200, "message": "success", "data": data}
                )
            actions_seen.append(f"{path}?{query}" if query else path)
            if op == "clear_done" and kind in tasks_state:
                tasks_state[kind]["done"] = []
            return httpx2.Response(200, json={"code": 200, "message": "success"})
        if path == "/api/fs/list":
            body = json.loads(request.read())
            req_path = body.get("path", "/")
            if req_path == "/":
                entries = [
                    {
                        "name": "models",
                        "size": 0,
                        "is_dir": True,
                        "modified": "2026-12-06T00:00:00Z",
                        "type": 1,
                    },
                    {
                        "name": "readme.md",
                        "size": 1024,
                        "is_dir": False,
                        "modified": "2026-12-06T00:00:00Z",
                        "type": 4,
                    },
                ]
            else:
                entries = [
                    {
                        "name": "llama.gguf",
                        "size": 4096,
                        "is_dir": False,
                        "modified": "2026-12-06T00:00:00Z",
                        "type": 0,
                    }
                ]
            return httpx2.Response(
                200,
                json={"code": 200, "message": "success", "data": {"content": entries}},
            )
        if path == "/api/public/settings":
            return httpx2.Response(
                200,
                json={
                    "code": 200,
                    "message": "success",
                    "data": {"site_title": "Home OpenList", "api_secret": "hidden"},
                },
            )
        return httpx2.Response(404)

    def alert_handler(request: httpx2.Request) -> httpx2.Response:
        webhook_events.append(json.loads(request.read()))
        return httpx2.Response(200)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        create_admin(app.state.engine, "admin", "correct horse battery staple")
        app.state.openlist.adapter = OpenListAdapter(
            httpx2.Client(transport=httpx2.MockTransport(openlist_handler)),
            settings.openlist_targets,
        )
        app.state.notifications = NotificationAdapter(
            httpx2.Client(transport=httpx2.MockTransport(alert_handler)),
            settings.alert_targets,
            settings.alert_smtp_hosts,
        )
        app.state.alerts.adapter = app.state.notifications

        client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "correct horse battery staple"},
            headers=WRITE,
        )

        # Configure alert channel + rules for storage_unhealthy & storage_recovered
        ch = client.post(
            "/api/v1/alerts/channels",
            json={
                "name": "Ops Hook",
                "kind": "webhook",
                "target": "https://hooks.local/alerts",
                "enabled": True,
            },
            headers=WRITE,
        )
        assert ch.status_code == 201
        ch_id = ch.json()["id"]
        for evt in ("storage_unhealthy", "storage_recovered"):
            rule = client.post(
                "/api/v1/alerts/rules",
                json={
                    "name": f"Rule {evt}",
                    "event_type": evt,
                    "channel_id": ch_id,
                    "enabled": True,
                    "cooldown_seconds": 0,
                },
                headers=WRITE,
            )
            assert rule.status_code == 201

        # Reject non-allowlisted OpenList URL
        denied = client.post(
            "/api/v1/openlist/instances",
            json={"name": "Bad", "base_url": "http://evil.local:5244"},
            headers=WRITE,
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "openlist_target_not_allowed"

        # Save token in Password Manager and register OpenList instance via secret_ref
        pw = client.post(
            "/api/v1/passwords",
            json={
                "application": "OpenList Token",
                "username": "admin",
                "password": "ol-permanent-token",
            },
            headers=WRITE,
        )
        pw_id = pw.json()["id"]

        created = client.post(
            "/api/v1/openlist/instances",
            json={
                "name": "Home OpenList",
                "base_url": "http://openlist.local:5244",
                "auth_mode": "token",
                "secret_ref": pw_id,
                "poll_enabled": True,
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        inst_id = created.json()["id"]
        assert created.json()["has_secret"] is True
        assert created.json()["webdav_url"] == "http://openlist.local:5244/dav"

        # Rewrap master key and verify OpenList token survives rotation
        new_key = Fernet.generate_key().decode()
        with Session(app.state.engine) as db:
            rotated = rewrap(
                db,
                Vault(new_key, ai_key),
                Vault(new_key, ai_key, scope="password"),
            )
            db.commit()
        assert rotated >= 1
        app.state.ai_vault = Vault(new_key)
        app.state.openlist.vault = app.state.ai_vault
        app.state.alerts.vault = app.state.ai_vault

        # Immediate health check detects unhealthy /gdrive and dispatches storage_unhealthy alert
        checked = client.post(
            f"/api/v1/openlist/instances/{inst_id}/check", headers=WRITE
        )
        assert checked.status_code == 200
        body = checked.json()
        assert body["reachable"] is True
        assert body["instance"]["last_status"] == "degraded"
        assert body["instance"]["storage_healthy"] == 1
        assert body["instance"]["storage_unhealthy"] == 1
        assert body["instance"]["unhealthy_mounts"] == ["/gdrive"]
        assert body["alerts_triggered"] == 1
        assert webhook_events[-1]["event_type"] == "storage_unhealthy"
        assert "/gdrive" in webhook_events[-1]["summary"]

        # Recover /gdrive -> next poll dispatches storage_recovered alert
        storages_state[1]["status"] = "work"
        assert app.state.openlist.poll_all() == 1
        assert webhook_events[-1]["event_type"] == "storage_recovered"

        # Toggle storage & reload all
        assert (
            client.post(
                f"/api/v1/openlist/instances/{inst_id}/storages/2/disable",
                headers=WRITE,
            ).status_code
            == 204
        )
        assert (
            client.post(
                f"/api/v1/openlist/instances/{inst_id}/storages/2/enable",
                headers=WRITE,
            ).status_code
            == 204
        )
        assert (
            client.post(
                f"/api/v1/openlist/instances/{inst_id}/storages/reload",
                headers=WRITE,
            ).status_code
            == 204
        )

        # Tasks list, retry, cancel, clear_done
        tasks = client.get(
            f"/api/v1/openlist/instances/{inst_id}/tasks?kind=offline_download"
        )
        assert tasks.status_code == 200
        assert len(tasks.json()) == 2
        assert (
            client.post(
                f"/api/v1/openlist/instances/{inst_id}/tasks/offline_download/dl-1/retry",
                headers=WRITE,
            ).status_code
            == 204
        )
        assert (
            client.post(
                f"/api/v1/openlist/instances/{inst_id}/tasks/offline_download/dl-1/cancel",
                headers=WRITE,
            ).status_code
            == 204
        )
        assert (
            client.post(
                f"/api/v1/openlist/instances/{inst_id}/tasks/offline_download/clear-done",
                headers=WRITE,
            ).status_code
            == 204
        )

        # WebDAV quick-connect guide
        guide = client.get(f"/api/v1/openlist/instances/{inst_id}/webdav")
        assert guide.status_code == 200
        assert guide.json()["webdav_url"] == "http://openlist.local:5244/dav"
        assert len(guide.json()["guides"]) == 4
        assert "ol-permanent-token" not in guide.text

        # Read-only file browser + traversal protection
        root_files = client.get(f"/api/v1/openlist/instances/{inst_id}/files?path=/")
        assert root_files.status_code == 200
        assert [f["name"] for f in root_files.json()] == ["models", "readme.md"]
        bad_path = client.get(
            f"/api/v1/openlist/instances/{inst_id}/files?path=/../../etc"
        )
        assert bad_path.status_code == 400

        # Sanitized config export redacts secrets
        exported = client.post(
            f"/api/v1/openlist/instances/{inst_id}/export-config", headers=WRITE
        )
        assert exported.status_code == 200
        snap_text = json.dumps(exported.json()["snapshot"])
        assert "super-secret-oauth-refresh-token" not in snap_text
        assert "super-secret-client-secret" not in snap_text
        assert "secret-gdrive-token" not in snap_text
        assert '"refresh_token": "[redacted]"' in snap_text
        assert '"api_secret": "[redacted]"' in snap_text

        # Update to password login mode and verify /api/auth/login path works
        upd = client.put(
            f"/api/v1/openlist/instances/{inst_id}",
            json={
                "name": "Home OpenList",
                "base_url": "http://openlist.local:5244",
                "auth_mode": "password",
                "username": "admin",
                "secret": "ol-admin-pass",
                "poll_enabled": True,
            },
            headers=WRITE,
        )
        assert upd.status_code == 200
        storages_after = client.get(f"/api/v1/openlist/instances/{inst_id}/storages")
        assert storages_after.status_code == 200
        assert len(storages_after.json()) == 2

        changed = client.put(
            f"/api/v1/openlist/instances/{inst_id}",
            json={
                "name": "Home OpenList",
                "base_url": "https://other.local",
                "auth_mode": "password",
                "username": "admin",
            },
            headers=WRITE,
        )
        assert changed.status_code == 200
        assert changed.json()["has_secret"] is False
        assert changed.json()["last_checked_at"] is None
        assert changed.json()["storage_total"] == 0
        assert (
            client.get(f"/api/v1/openlist/instances/{inst_id}/storages").status_code
            == 422
        )
