from dataclasses import replace
from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.agent_gateway import record_model_assets
from nexus_server.config import Settings
from nexus_server.db import ModelAsset, RemoteNode
from nexus_server.main import create_app
from nexus_server.node_protocol import AgentReport, NodeModelAsset

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_node_model_asset_rejects_path_traversal():
    with pytest.raises(ValidationError):
        NodeModelAsset(
            root_label="models",
            rel_path="../etc/passwd.gguf",
            name="passwd.gguf",
            extension=".gguf",
            category="llm",
            size_bytes=123,
            modified_at=1700000000,
            fingerprint="a" * 64,
        )


def test_same_named_model_roots_have_distinct_stable_labels(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'inventory.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    a = tmp_path / "a" / "models"
    b = tmp_path / "b" / "models"
    for folder in (a, b):
        folder.mkdir(parents=True)
        (folder / "base.gguf").write_bytes(b"shared")
    settings = Settings(database_url=url, model_dirs=(a, a, b))
    app = create_app(settings)
    with TestClient(app, base_url="http://localhost") as client:
        create_admin(app.state.engine, "admin", "secret-pass-123")
        login = {"username": "admin", "password": "secret-pass-123"}
        assert client.post("/api/v1/auth/login", json=login, headers=WRITE).is_success
        before = client.get("/api/v1/models/inventory").json()
        assert before["configured_local_dirs"] == ["models", "models (2)"]
        assert before["total_files"] == 2
        assert before["duplicate_groups"] == 1
        assert (
            client.post("/api/v1/models/rescan", headers=WRITE).json()["scanned_files"]
            == 2
        )
        after = client.get("/api/v1/models/inventory").json()
        assert {item["id"] for item in after["items"]} == {
            item["id"] for item in before["items"]
        }

    with TestClient(
        create_app(replace(settings, model_dirs=())), base_url="http://localhost"
    ) as client:
        assert client.post("/api/v1/auth/login", json=login, headers=WRITE).is_success
        assert client.get("/api/v1/models/inventory").json()["total_files"] == 0


def test_model_inventory_local_scan_node_sync_and_duplicates(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'models.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")

    model_root = tmp_path / "weights"
    lora_dir = model_root / "loras"
    lora_dir.mkdir(parents=True)
    shared_payload = b"GGUF-SHARED-WEIGHT-CONTENT-001"
    (model_root / "qwen3-8b.gguf").write_bytes(shared_payload)
    (lora_dir / "cyberpunk.safetensors").write_bytes(b"SAFETENSORS-LORA-DATA")
    (model_root / "readme.txt").write_text("ignored")

    settings = Settings(
        database_url=url,
        ai_encryption_key=Fernet.generate_key().decode(),
        model_dirs=(model_root,),
        login_per_minute=50,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://localhost") as client:
        create_admin(app.state.engine, "admin", "secret-pass-123")
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "secret-pass-123"},
                headers=WRITE,
            ).status_code
            == 200
        )

        # Initial startup scan discovered 2 model files
        inv = client.get("/api/v1/models/inventory")
        assert inv.status_code == 200
        body = inv.json()
        assert body["total_files"] == 2
        assert body["configured_local_dirs"] == ["weights"]
        assert body["duplicate_groups"] == 0

        gguf_item = next(
            item for item in body["items"] if item["name"] == "qwen3-8b.gguf"
        )
        assert gguf_item["category"] == "llm"
        assert gguf_item["source"] == "local"
        fp = gguf_item["fingerprint"]

        # Simulate remote node heartbeat reporting an identical GGUF copy + another file
        now = int(time())
        report = AgentReport(
            hostname="gpu-worker-1",
            os="linux",
            arch="amd64",
            version="1.1.0",
            scope="host",
            resources={"cpu_count": 8},
            models=[
                NodeModelAsset(
                    root_label="remote-models",
                    rel_path="qwen3-8b.gguf",
                    name="qwen3-8b.gguf",
                    extension=".gguf",
                    category="llm",
                    size_bytes=len(shared_payload),
                    modified_at=now,
                    fingerprint=fp,
                ),
                NodeModelAsset(
                    root_label="remote-models",
                    rel_path="checkpoints/flux.safetensors",
                    name="flux.safetensors",
                    extension=".safetensors",
                    category="checkpoint",
                    size_bytes=2048,
                    modified_at=now,
                    fingerprint="b" * 64,
                ),
            ],
        )
        with Session(app.state.engine) as db:
            record_model_assets(db, "1" * 64, "GPU Worker 1", report, now)
            db.commit()

        # Verify cross-node aggregation & duplicate detection
        merged = client.get("/api/v1/models/inventory").json()
        assert merged["total_files"] == 4
        assert merged["duplicate_groups"] == 1
        assert merged["duplicate_reclaimable_bytes"] == len(shared_payload)
        assert len(merged["by_node"]) == 2

        dup_only = client.get("/api/v1/models/inventory?duplicates_only=true").json()
        assert len(dup_only["items"]) == 2
        assert all(item["duplicate_count"] == 2 for item in dup_only["items"])

        cat_only = client.get("/api/v1/models/inventory?category=checkpoint").json()
        assert len(cat_only["items"]) == 1
        assert cat_only["items"][0]["name"] == "flux.safetensors"

        # Add a new local file and trigger rescan
        (model_root / "embed.onnx").write_bytes(b"ONNX-MODEL-BYTES")
        rescan = client.post("/api/v1/models/rescan", headers=WRITE)
        assert rescan.status_code == 200
        assert rescan.json()["scanned_files"] == 3

        # Remove remote model on subsequent heartbeat -> pruned from DB
        empty_report = report.model_copy(update={"models": []})
        with Session(app.state.engine) as db:
            record_model_assets(db, "1" * 64, "GPU Worker 1", empty_report, now + 60)
            db.commit()
            remaining_remote = db.query(ModelAsset).filter_by(node_id="1" * 64).count()
            assert remaining_remote == 0

        # A revoked node retains its last report, but its storage is no longer
        # available to reclaim and cannot contribute to inventory totals.
        with Session(app.state.engine) as db:
            db.add(
                RemoteNode(
                    id="1" * 64,
                    public_key="A" * 43,
                    name="GPU Worker 1",
                    registered_at=now,
                    tags=[],
                    grants=[],
                )
            )
            record_model_assets(db, "1" * 64, "GPU Worker 1", report, now + 90)
            db.commit()
        assert client.get("/api/v1/models/inventory").json()["total_files"] == 5
        assert (
            client.delete("/api/v1/nodes/" + "1" * 64, headers=WRITE).status_code == 204
        )
        active = client.get("/api/v1/models/inventory").json()
        assert active["total_files"] == 3
        assert active["duplicate_groups"] == active["duplicate_reclaimable_bytes"] == 0
        assert len(active["by_node"]) == 1
        with Session(app.state.engine) as db:
            assert db.query(ModelAsset).filter_by(node_id="1" * 64).count() == 2
