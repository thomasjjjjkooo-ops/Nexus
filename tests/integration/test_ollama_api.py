import base64
import json
import os
from pathlib import Path
from time import time

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Response
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.backup import create as create_backup
from nexus_server.backup import restore as restore_backup
from nexus_server.config import Settings
from nexus_server.db import OllamaInstance, OllamaPull, build_engine
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

API = "/api/v1"
WRITE = {"X-Nexus-Request": "1"}
ADMIN_ACCOUNT = {"username": "ollama-admin", "password": "ollama-test-password-123"}


def test_ollama_api_lifecycle_sync_rotation_and_backup(tmp_path, monkeypatch):
    db_path = tmp_path / "ollama.db"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    alembic_cfg = Config(
        str(Path(__file__).resolve().parents[2] / "apps/server/alembic.ini")
    )
    command.upgrade(alembic_cfg, "head")
    engine = build_engine(url)
    try:
        create_admin(engine, ADMIN_ACCOUNT["username"], ADMIN_ACCOUNT["password"])
    finally:
        engine.dispose()

    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    base = "http://ollama.local:11434"
    running: dict[str, dict] = {}
    tags: list[dict] = [
        {
            "name": "qwen3:8b",
            "size": 4_900_000_000,
            "details": {"family": "qwen3", "parameter_size": "8B"},
        }
    ]

    def handler(request):
        if request.url.path == "/api/version":
            return Response(200, json={"version": "0.6.5"})
        if request.url.path == "/api/tags":
            return Response(200, json={"models": tags})
        if request.url.path == "/api/ps":
            return Response(200, json={"models": list(running.values())})
        body = json.loads(request.content.decode()) if request.content else {}
        if request.url.path == "/api/generate":
            if body.get("keep_alive") == 0:
                running.pop(body["model"], None)
            else:
                running[body["model"]] = {
                    "name": body["model"],
                    "size": 4_900_000_000,
                    "size_vram": 4_600_000_000,
                }
            return Response(200, json={"done": True})
        if request.url.path == "/api/pull":
            tags.append({"name": body["model"], "size": 1_800_000_000, "details": {}})
            return Response(200, json={"status": "success"})
        if request.url.path == "/api/delete":
            tags[:] = [m for m in tags if m["name"] != body["model"]]
            return Response(200)
        return Response(404)

    settings = Settings(
        database_url=url,
        ai_encryption_key=old_key,
        ai_targets=frozenset({base}),
        monitor_interval_seconds=0,
    )
    app = create_app(settings)
    with (
        TestClient(app, base_url="http://127.0.0.1") as client,
        Client(transport=MockTransport(handler)) as mock_http,
    ):
        app.state.ollama.client = mock_http
        assert (
            client.post(
                API + "/auth/login", json=ADMIN_ACCOUNT, headers=WRITE
            ).status_code
            == 200
        )

        # Reject non-allowlisted URL
        denied = client.post(
            API + "/ai/ollama/instances",
            json={"name": "Outside", "base_url": "http://outside.local:11434"},
            headers=WRITE,
        )
        assert denied.status_code == 403

        # Create allowlisted instance with encrypted token
        created = client.post(
            API + "/ai/ollama/instances",
            json={
                "name": "Local Ollama",
                "base_url": base,
                "api_token": "ollama-secret-tok",
                "default_keep_alive": "10m",
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        inst = created.json()
        assert inst["has_token"] is True

        # Inspect, load, unload, pull, delete
        inspected = client.get(f"{API}/ai/ollama/instances/{inst['id']}/inspect")
        assert inspected.status_code == 200
        assert inspected.json()["version"] == "0.6.5"
        assert inspected.json()["running_count"] == 0

        loaded = client.post(
            f"{API}/ai/ollama/instances/{inst['id']}/models/load",
            json={"model": "qwen3:8b"},
            headers=WRITE,
        )
        assert loaded.status_code == 200
        assert loaded.json()["keep_alive"] == "10m"
        assert (
            client.get(f"{API}/ai/ollama/instances/{inst['id']}/inspect").json()[
                "running_count"
            ]
            == 1
        )

        unloaded = client.post(
            f"{API}/ai/ollama/instances/{inst['id']}/models/unload",
            json={"model": "qwen3:8b"},
            headers=WRITE,
        )
        assert unloaded.status_code == 200
        assert (
            client.get(f"{API}/ai/ollama/instances/{inst['id']}/inspect").json()[
                "running_count"
            ]
            == 0
        )

        pulled = client.post(
            f"{API}/ai/ollama/instances/{inst['id']}/models/pull",
            json={"model": "llama3.2:latest"},
            headers=WRITE,
        )
        assert pulled.status_code == 201
        assert pulled.json()["status"] == "completed"
        assert (
            len(client.get(f"{API}/ai/ollama/instances/{inst['id']}/pulls").json()) == 1
        )

        deleted = client.post(
            f"{API}/ai/ollama/instances/{inst['id']}/models/delete",
            json={"model": "llama3.2:latest"},
            headers=WRITE,
        )
        assert deleted.status_code == 204

        # Sync to LiteLLM gateway with mocked broker register
        monkeypatch.setattr(
            app.state.litellm, "register", lambda *_args: "remote-ollama-1"
        )
        synced = client.post(
            f"{API}/ai/ollama/instances/{inst['id']}/sync-gateway",
            json={"model": "qwen3:8b", "alias": "local-qwen3"},
            headers=WRITE,
        )
        assert synced.status_code == 201
        assert synced.json()["name"] == "local-qwen3"

        # Seed an in-progress pull to verify backup restore quarantine
        with Session(app.state.engine) as db:
            db.add(
                OllamaPull(
                    id="22222222-2222-2222-2222-222222222222",
                    instance_id=inst["id"],
                    model="deepseek-r1:8b",
                    status="pulling",
                    detail=None,
                    total_bytes=None,
                    completed_bytes=None,
                    created_at=int(time()),
                    updated_at=int(time()),
                )
            )
            db.commit()

    # Rotate master key
    rot_engine = build_engine(url)
    try:
        with Session(rot_engine) as db:
            assert (
                rewrap(
                    db,
                    Vault(new_key, old_key),
                    Vault(new_key, old_key, scope="password"),
                )
                >= 1
            )
            db.commit()
        with Session(rot_engine) as db:
            saved = db.get(OllamaInstance, inst["id"])
            assert saved is not None
            assert Vault(new_key).open(saved.credential) == "ollama-secret-tok"
    finally:
        rot_engine.dispose()

    # Backup & restore quarantines active pulls
    bkey = base64.urlsafe_b64decode(base64.urlsafe_b64encode(os.urandom(32)))
    archive = tmp_path / "ollama.nxbackup"
    restored = tmp_path / "restored.db"
    create_backup(db_path, archive, bkey)
    restore_backup(archive, restored, bkey, config=alembic_cfg)
    check_engine = build_engine(f"sqlite:///{restored.as_posix()}")
    try:
        with Session(check_engine) as db:
            pull_row = db.get(OllamaPull, "22222222-2222-2222-2222-222222222222")
            assert pull_row is not None
            assert pull_row.status == "failed"
    finally:
        check_engine.dispose()
