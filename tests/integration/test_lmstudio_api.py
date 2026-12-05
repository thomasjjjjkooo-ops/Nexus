import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe
from threading import Thread
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import AsyncClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_database_and_api import SERVER_DIR

from nexus_server.admin import create_admin
from nexus_server.backup import quarantine_restored_work
from nexus_server.compute_scheduler import ComputeScheduler
from nexus_server.config import Settings
from nexus_server.db import (
    AiModel,
    AiProvider,
    AuditEvent,
    LmStudioDownload,
    LmStudioInstance,
    build_engine,
)
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

WRITE = {"X-Nexus-Request": "1"}


class FakeLmStudioState:
    def __init__(self, expected_bearer: str):
        self.expected_bearer = expected_bearer
        self.models = {
            "qwen/qwen3-8b": {
                "key": "qwen/qwen3-8b",
                "display_name": "Qwen3 8B Instruct",
                "type": "llm",
                "publisher": "qwen",
                "format": "gguf",
                "architecture": "qwen3",
                "params_string": "8B",
                "quantization": {"name": "Q4_K_M", "bits_per_weight": 4.5},
                "size_bytes": 4_900_000_000,
                "max_context_length": 32768,
                "capabilities": {"vision": False, "trained_for_tool_use": True},
                "loaded_instances": [],
            },
            "nomic-ai/nomic-embed-text": {
                "key": "nomic-ai/nomic-embed-text",
                "display_name": "Nomic Embed Text",
                "type": "embedding",
                "publisher": "nomic-ai",
                "format": "gguf",
                "architecture": "nomic-bert",
                "params_string": "137M",
                "quantization": {"name": "F16", "bits_per_weight": 16},
                "size_bytes": 274_000_000,
                "max_context_length": 8192,
                "capabilities": {"vision": False, "trained_for_tool_use": False},
                "loaded_instances": [],
            },
        }
        self.downloads = {}
        self.litellm_models = []
        self.chat_requests = []


def start_mock_servers(state: FakeLmStudioState):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        def _auth_ok(self) -> bool:
            if not state.expected_bearer:
                return True
            return (
                self.headers.get("Authorization") == f"Bearer {state.expected_bearer}"
            )

        def do_GET(self):
            if not self._auth_ok():
                self._send(401, {"error": "unauthorized"})
                return
            if self.path == "/api/v1/models":
                self._send(200, {"models": list(state.models.values())})
                return
            if self.path.startswith("/api/v1/models/download/status/"):
                job_id = self.path.rsplit("/", 1)[-1]
                job = state.downloads.get(job_id)
                if not job:
                    self._send(404, {"error": "missing"})
                    return
                # Progress to completed on first status check
                job["downloaded_bytes"] = job["total_size_bytes"]
                job["status"] = "completed"
                job["bytes_per_second"] = 48_000_000.0
                self._send(200, job)
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):
            body = self._body()
            if self.path == "/model/new":
                state.litellm_models.append(body)
                self._send(200, {"model_info": {"id": body["model_info"]["id"]}})
                return
            if self.path == "/model/delete":
                self._send(200, {"deleted": body.get("id")})
                return
            if not self._auth_ok():
                self._send(401, {"error": "unauthorized"})
                return
            if self.path == "/api/v1/models/load":
                model_key = body["model"]
                entry = state.models.get(model_key)
                if not entry:
                    self._send(404, {"error": "model not found"})
                    return
                instance_id = f"{model_key}#{len(entry['loaded_instances']) + 1}"
                config = {
                    k: body[k]
                    for k in (
                        "context_length",
                        "eval_batch_size",
                        "flash_attention",
                        "offload_kv_cache_to_gpu",
                        "num_experts",
                    )
                    if k in body
                }
                entry["loaded_instances"].append({"id": instance_id, "config": config})
                self._send(
                    200,
                    {
                        "instance_id": instance_id,
                        "status": "loaded",
                        "load_time_seconds": 1.25,
                        "load_config": config,
                    },
                )
                return
            if self.path == "/api/v1/models/unload":
                target = body["instance_id"]
                for entry in state.models.values():
                    entry["loaded_instances"] = [
                        row for row in entry["loaded_instances"] if row["id"] != target
                    ]
                self._send(200, {"instance_id": target})
                return
            if self.path == "/api/v1/models/download":
                job_id = f"job-{len(state.downloads) + 1}"
                job = {
                    "job_id": job_id,
                    "status": "downloading",
                    "total_size_bytes": 2_000_000_000,
                    "downloaded_bytes": 500_000_000,
                    "bytes_per_second": 42_000_000.0,
                }
                state.downloads[job_id] = job
                self._send(200, job)
                return
            if self.path == "/api/v1/chat":
                state.chat_requests.append(body)
                turn = len(state.chat_requests)
                self._send(
                    200,
                    {
                        "model_instance_id": f"{body['model']}#1",
                        "response_id": f"resp_turn_{turn}",
                        "output": [
                            {
                                "type": "reasoning",
                                "content": f"Reasoning for turn {turn}",
                            },
                            {
                                "type": "message",
                                "content": f"Reply {turn}: prev={body.get('previous_response_id')}",
                            },
                        ],
                        "stats": {
                            "input_tokens": 24,
                            "total_output_tokens": 36,
                            "reasoning_output_tokens": 10,
                            "tokens_per_second": 58.4,
                            "time_to_first_token_seconds": 0.14,
                            "model_load_time_seconds": 0.0,
                        },
                    },
                )
                return
            self._send(404, {"error": "not found"})

        def log_message(self, _format, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_file = tmp_path / "lmstudio.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    try:
        create_admin(engine, "admin", "strong-admin-password")
    finally:
        engine.dispose()
    key = Fernet.generate_key().decode()
    return url, db_file, key


def test_lmstudio_full_lifecycle_gateway_sync_and_secret_rotation(env):
    url, db_file, key1 = env
    lms_bearer = token_urlsafe(12)
    state = FakeLmStudioState(lms_bearer)
    server, thread, base_url = start_mock_servers(state)
    try:
        settings = Settings(
            database_url=url,
            ai_targets=frozenset({base_url}),
            litellm_url=base_url,
            litellm_key="litellm-admin-secret",
            ai_encryption_key=key1,
        )
        with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "strong-admin-password"},
                headers=WRITE,
            )
            assert login.status_code == 200

            # Disallowed URL is rejected before probing.
            denied = client.post(
                "/api/v1/ai/lmstudio/instances",
                json={"name": "Blocked", "base_url": "http://127.0.0.1:9999"},
                headers=WRITE,
            )
            assert denied.status_code == 403
            assert denied.json()["error"]["code"] == "ai_target_not_allowed"

            # Register instance with token and default load preset.
            created = client.post(
                "/api/v1/ai/lmstudio/instances",
                json={
                    "name": "Workstation LM Studio",
                    "base_url": base_url,
                    "api_key": lms_bearer,
                    "default_load_config": {
                        "context_length": 16384,
                        "eval_batch_size": 512,
                        "flash_attention": True,
                        "offload_kv_cache_to_gpu": True,
                    },
                },
                headers=WRITE,
            )
            assert created.status_code == 201
            instance = created.json()
            instance_id = instance["id"]
            assert instance["has_api_key"] is True
            assert instance["default_load_config"]["context_length"] == 16384

            # Live status reports v1 capabilities & models.
            status = client.get(f"/api/v1/ai/lmstudio/instances/{instance_id}/status")
            assert status.status_code == 200
            status_body = status.json()
            assert status_body["online"] is True
            assert status_body["api_version"] == "v1"
            assert status_body["total_models"] == 2
            assert status_body["loaded_count"] == 0
            assert "download_model" in status_body["capabilities"]

            # Load model inheriting instance default load preset.
            loaded = client.post(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/models/load",
                json={"model": "qwen/qwen3-8b"},
                headers=WRITE,
            )
            assert loaded.status_code == 200
            load_data = loaded.json()
            assert load_data["instance_id"] == "qwen/qwen3-8b#1"
            assert load_data["load_config"]["context_length"] == 16384
            assert load_data["load_config"]["flash_attention"] is True

            # Unload by instance_id.
            unloaded = client.post(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/models/unload",
                json={"instance_id": "qwen/qwen3-8b#1"},
                headers=WRITE,
            )
            assert unloaded.status_code == 200
            assert unloaded.json()["instance_id"] == "qwen/qwen3-8b#1"

            # Start download and poll live status.
            dl = client.post(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/downloads",
                json={"model": "ibm/granite-4-micro", "quantization": "Q4_K_M"},
                headers=WRITE,
            )
            assert dl.status_code == 201
            assert dl.json()["status"] == "downloading"

            listed_dl = client.get(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/downloads"
            )
            assert listed_dl.status_code == 200
            assert listed_dl.json()[0]["status"] == "completed"
            assert listed_dl.json()[0]["downloaded_bytes"] == 2_000_000_000

            # Native stateful chat with reasoning + MCP plugins.
            turn1 = client.post(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/chat",
                json={
                    "model": "qwen/qwen3-8b",
                    "prompt": "SECRET_PROMPT_MARKER_123",
                    "system_prompt": "Be concise",
                    "reasoning": "high",
                    "temperature": 0.4,
                    "mcp_plugins": ["mcp/filesystem"],
                    "store": True,
                },
                headers=WRITE,
            )
            assert turn1.status_code == 200
            t1 = turn1.json()
            assert t1["response_id"] == "resp_turn_1"
            assert t1["reasoning"] == "Reasoning for turn 1"
            assert t1["stats"]["tokens_per_second"] == 58.4
            assert state.chat_requests[0]["integrations"] == [
                {"type": "plugin", "id": "mcp/filesystem"}
            ]

            turn2 = client.post(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/chat",
                json={
                    "model": "qwen/qwen3-8b",
                    "prompt": "Follow up",
                    "previous_response_id": t1["response_id"],
                    "store": True,
                },
                headers=WRITE,
            )
            assert turn2.status_code == 200
            assert "prev=resp_turn_1" in turn2.json()["content"]

            # Sync model to LiteLLM Model Gateway (auto-creates LM Studio provider with /v1).
            synced = client.post(
                f"/api/v1/ai/lmstudio/instances/{instance_id}/sync-gateway",
                json={"model_key": "qwen/qwen3-8b", "alias": "qwen3-local"},
                headers=WRITE,
            )
            assert synced.status_code == 201
            assert synced.json()["name"] == "qwen3-local"
            assert len(state.litellm_models) == 1
            params = state.litellm_models[0]["litellm_params"]
            assert params["model"] == "openai/qwen/qwen3-8b"
            assert params["api_base"] == f"{base_url}/v1"
            assert params["api_key"] == lms_bearer

            # Update instance metadata without clearing key.
            updated = client.put(
                f"/api/v1/ai/lmstudio/instances/{instance_id}",
                json={
                    "name": "Renamed LM Studio",
                    "base_url": base_url,
                    "default_load_config": {"context_length": 8192},
                },
                headers=WRITE,
            )
            assert updated.status_code == 200
            assert updated.json()["name"] == "Renamed LM Studio"
            assert updated.json()["has_api_key"] is True

            # Verify audit events, secret rotation, and backup restore quarantine.
            engine = build_engine(url)
            try:
                with Session(engine) as db:
                    events = db.scalars(select(AuditEvent)).all()
                    assert any(e.action == "ai.lmstudio.chat" for e in events)
                    assert all(
                        "SECRET_PROMPT_MARKER_123" not in (e.subject or "")
                        for e in events
                    )
                    assert db.scalar(
                        select(AiProvider).where(AiProvider.kind == "lmstudio")
                    )
                    assert db.scalar(
                        select(AiModel).where(AiModel.name == "qwen3-local")
                    )

                    # Test secret rotation rewraps LmStudioInstance.credential.
                    key2 = Fernet.generate_key().decode()
                    before = db.get(LmStudioInstance, instance_id).credential
                    count = rewrap(
                        db, Vault(key2, key1), Vault(key2, key1, scope="password")
                    )
                    db.commit()
                    assert count >= 2
                    after = db.get(LmStudioInstance, instance_id).credential
                    assert after != before
                    assert Vault(key2).open(after) == lms_bearer

                    # Verify backup quarantine marks active downloads as failed.
                    db.add(
                        LmStudioDownload(
                            id="active-dl-id",
                            instance_id=instance_id,
                            job_id="job-active",
                            model="test/active",
                            quantization=None,
                            status="downloading",
                            total_size_bytes=100,
                            downloaded_bytes=20,
                            bytes_per_second=5.0,
                            created_at=1,
                            updated_at=1,
                        )
                    )
                    db.commit()
                quarantine_restored_work(db_file)
                with Session(engine) as db:
                    assert db.get(LmStudioDownload, "active-dl-id").status == "failed"
            finally:
                engine.dispose()

            # Re-authenticate after backup quarantine revoked sessions, then delete.
            relogin = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "strong-admin-password"},
                headers=WRITE,
            )
            assert relogin.status_code == 200
            removed = client.delete(
                f"/api/v1/ai/lmstudio/instances/{instance_id}", headers=WRITE
            )
            assert removed.status_code == 204
    finally:
        server.shutdown()
        thread.join()


def test_compute_scheduler_accepts_lmstudio_executor(env, monkeypatch):
    url, _, _ = env
    monkeypatch.setenv(
        "NEXUS_GPU_EXECUTORS",
        '[{"id":"lms-cpu","kind":"lmstudio","compute":"cpu",'
        '"base_url":"http://127.0.0.1:1234","cpu_memory_mib":512,'
        '"models":[{"name":"qwen/qwen3-8b"}]}]',
    )
    engine = build_engine(url)
    try:
        scheduler = ComputeScheduler(
            engine, SimpleNamespace(allowed=frozenset()), None, AsyncClient()
        )
        assert "lms-cpu" in scheduler.executors
        assert scheduler.executors["lms-cpu"].kind == "lmstudio"
        assert "lms-cpu" in scheduler.routers
    finally:
        engine.dispose()
