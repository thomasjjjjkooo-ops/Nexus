import base64
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import time

import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.db import (
    ComfyInstance,
    ComfyRun,
    ComfyWorkflow,
    GpuDevice,
    MetricSample,
    ModelAsset,
    RemoteNode,
    build_engine,
)

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2S8AAAAASUVORK5CYII="
)


class HealthFixture(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200 if self.path == "/ready" else 503)
        self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        self.send_response(200 if self.path == "/hook" else 404)
        self.end_headers()

    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        self.send_response(201 if self.path.startswith("/dav/") else 404)
        self.end_headers()

    def log_message(self, _format, *_args) -> None:
        pass


LMS_MODELS = {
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
    }
}
LMS_DOWNLOADS: dict[str, dict] = {}
OLLAMA_TAGS: list[dict] = [
    {
        "name": "qwen3:8b",
        "size": 4_900_000_000,
        "digest": "sha256:e2e1",
        "modified_at": "2026-12-06T00:00:00Z",
        "details": {
            "family": "qwen3",
            "parameter_size": "8B",
            "quantization_level": "Q4_K_M",
            "format": "gguf",
        },
    }
]
OLLAMA_RUNNING: dict[str, dict] = {}


class LmStudioFixture(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

    def do_GET(self) -> None:
        if self.path == "/api/v1/models":
            self._send(200, {"models": list(LMS_MODELS.values())})
            return
        if self.path == "/api/version":
            self._send(200, {"version": "0.6.5"})
            return
        if self.path == "/api/tags":
            self._send(200, {"models": OLLAMA_TAGS})
            return
        if self.path == "/api/ps":
            self._send(200, {"models": list(OLLAMA_RUNNING.values())})
            return
        if self.path == "/system_stats":
            self._send(200, {"system": {"os": "linux"}})
            return
        if self.path.startswith("/view"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(TINY_PNG)))
            self.end_headers()
            self.wfile.write(TINY_PNG)
            return
        if self.path.startswith("/api/v1/models/download/status/"):
            job_id = self.path.rsplit("/", 1)[-1]
            job = LMS_DOWNLOADS.get(job_id)
            if not job:
                self._send(404, {"error": "missing"})
                return
            job["downloaded_bytes"] = job["total_size_bytes"]
            job["status"] = "completed"
            self._send(200, job)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        body = self._body()
        if self.path == "/api/v1/models/load":
            model_key = body["model"]
            entry = LMS_MODELS[model_key]
            instance_id = f"{model_key}#1"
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
            entry["loaded_instances"] = [{"id": instance_id, "config": config}]
            self._send(
                200,
                {
                    "instance_id": instance_id,
                    "status": "loaded",
                    "load_time_seconds": 0.92,
                    "load_config": config,
                },
            )
            return
        if self.path == "/api/v1/models/unload":
            for entry in LMS_MODELS.values():
                entry["loaded_instances"] = [
                    row
                    for row in entry["loaded_instances"]
                    if row["id"] != body["instance_id"]
                ]
            self._send(200, {"instance_id": body["instance_id"]})
            return
        if self.path == "/api/v1/models/download":
            job_id = f"dl-{len(LMS_DOWNLOADS) + 1}"
            job = {
                "job_id": job_id,
                "status": "downloading",
                "total_size_bytes": 1_500_000_000,
                "downloaded_bytes": 750_000_000,
                "bytes_per_second": 50_000_000.0,
            }
            LMS_DOWNLOADS[job_id] = job
            self._send(200, job)
            return
        if self.path == "/api/v1/chat":
            self._send(
                200,
                {
                    "model_instance_id": f"{body['model']}#1",
                    "response_id": "resp_e2e_thread_1",
                    "output": [
                        {"type": "reasoning", "content": "Checked local inference."},
                        {"type": "message", "content": "Local LM Studio is ready."},
                    ],
                    "stats": {
                        "input_tokens": 16,
                        "total_output_tokens": 24,
                        "reasoning_output_tokens": 8,
                        "tokens_per_second": 72.5,
                        "time_to_first_token_seconds": 0.11,
                        "model_load_time_seconds": 0.0,
                    },
                },
            )
            return
        if self.path == "/api/generate":
            model = body["model"]
            if body.get("keep_alive") == 0:
                OLLAMA_RUNNING.pop(model, None)
            else:
                OLLAMA_RUNNING[model] = {
                    "name": model,
                    "size": 4_900_000_000,
                    "size_vram": 4_600_000_000,
                }
            self._send(200, {"done": True})
            return
        if self.path == "/api/pull":
            OLLAMA_TAGS.append(
                {
                    "name": body["model"],
                    "size": 1_800_000_000,
                    "details": {"family": "llama", "parameter_size": "3B"},
                }
            )
            self._send(200, {"status": "success"})
            return
        if self.path == "/mcp":
            method = body.get("method")
            req_id = body.get("id", 1)
            if method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if method == "initialize":
                self._send(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": "2025-03-26",
                            "serverInfo": {
                                "name": "E2E MCP Server",
                                "version": "1.0.0",
                            },
                        },
                    },
                )
                return
            if method == "tools/list":
                self._send(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [
                                {
                                    "name": "query_docs",
                                    "description": "Search local documentation",
                                },
                                {
                                    "name": "list_projects",
                                    "description": "List active projects",
                                },
                            ]
                        },
                    },
                )
                return
            self._send(
                200,
                {"jsonrpc": "2.0", "id": req_id, "result": {"ok": True}},
            )
            return
        self._send(404, {"error": "not found"})

    def do_DELETE(self) -> None:
        body = self._body()
        if self.path == "/api/delete":
            OLLAMA_TAGS[:] = [m for m in OLLAMA_TAGS if m["name"] != body.get("model")]
            self._send(200, {})
            return
        self._send(404, {"error": "not found"})

    def log_message(self, _format, *_args) -> None:
        pass


with TemporaryDirectory(prefix="nexus-e2e-") as directory:
    database = (Path(directory) / "e2e.db").as_posix()
    os.environ["NEXUS_DATABASE_URL"] = f"sqlite:///{database}"
    os.environ["NEXUS_AI_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    os.environ["NEXUS_HEALTH_TARGETS"] = (
        "http://127.0.0.1:18001/ready,http://127.0.0.1:18001/down"
    )
    os.environ["NEXUS_AI_ALLOWED_BASES"] = "http://127.0.0.1:18002"
    os.environ["NEXUS_MCP_TARGETS"] = "http://127.0.0.1:18002/mcp"
    os.environ["NEXUS_ALERT_TARGETS"] = "http://127.0.0.1:18001/hook"
    os.environ["NEXUS_BACKUP_KEY"] = base64.urlsafe_b64encode(os.urandom(32)).decode(
        "ascii"
    )
    os.environ["NEXUS_BACKUP_DIR"] = (Path(directory) / "backups").as_posix()
    os.environ["NEXUS_BACKUP_TARGETS"] = "http://127.0.0.1:18001/dav"
    os.environ["NEXUS_BACKUP_CHECK_INTERVAL_SECONDS"] = "0"
    local_models_dir = Path(directory) / "local-models"
    local_models_dir.mkdir(parents=True, exist_ok=True)
    shared_weight = b"E2E-SHARED-GGUF-WEIGHT"
    (local_models_dir / "qwen3-8b.gguf").write_bytes(shared_weight)
    os.environ["NEXUS_MODEL_DIRS"] = local_models_dir.as_posix()
    os.environ["NEXUS_NODES_ENABLED"] = "1"
    os.environ["NEXUS_LOGIN_PER_MINUTE"] = "60"
    command.upgrade(Config("alembic.ini"), "head")
    engine = build_engine(os.environ["NEXUS_DATABASE_URL"])
    try:
        create_admin(engine, "nexus-e2e", "browser-fixture-password")
        now = int(time())
        with Session(engine) as db:
            db.add(
                RemoteNode(
                    id="1" * 64,
                    public_key="A" * 43,
                    name="GPU Edge Node",
                    group_name="lab",
                    tags=["gpu", "linux"],
                    grants=["inventory", "logs", "lifecycle"],
                    registered_at=now,
                    last_seen=now + 3600,
                    report={
                        "hostname": "gpu-edge-01",
                        "os": "linux",
                        "arch": "amd64",
                        "version": "1.0.0",
                        "scope": "host",
                        "addresses": ["10.0.0.12"],
                        "resources": {
                            "cpu_count": 8,
                            "cpu_percent": 12.5,
                            "memory_total": 16 * 1024**3,
                            "memory_used": 4 * 1024**3,
                            "memory_available": 12 * 1024**3,
                            "disk_total": 256 * 1024**3,
                            "disk_used": 64 * 1024**3,
                        },
                        "capabilities": ["inventory", "logs", "lifecycle"],
                        "containers": [
                            {
                                "id": "a" * 64,
                                "name": "worker-running",
                                "image": "nexus/worker:1",
                                "state": "running",
                                "stats": {
                                    "cpu_percent": 34.5,
                                    "memory_used": 512 * 1024 * 1024,
                                    "memory_limit": 2 * 1024 * 1024 * 1024,
                                    "network_rx_bytes": 1024 * 1024,
                                    "network_tx_bytes": 512 * 1024,
                                    "pids": 14,
                                },
                            },
                            {
                                "id": "b" * 64,
                                "name": "worker-paused",
                                "image": "nexus/worker:1",
                                "state": "paused",
                            },
                        ],
                        "gpus": [],
                    },
                )
            )
            comfy_inst_id = "11111111-1111-4111-8111-111111111111"
            comfy_wf_id = "22222222-2222-4222-8222-222222222222"
            comfy_run_id = "33333333-3333-4333-8333-333333333333"
            db.add(
                ComfyInstance(
                    id=comfy_inst_id,
                    name="Studio Comfy",
                    base_url="http://127.0.0.1:18002",
                )
            )
            db.add(
                ComfyWorkflow(
                    id=comfy_wf_id,
                    name="Flux Poster",
                    graph={
                        "1": {
                            "class_type": "EmptyImage",
                            "inputs": {
                                "width": 512,
                                "height": 512,
                                "prompt": "misty mountain",
                            },
                        },
                        "2": {
                            "class_type": "SaveImage",
                            "inputs": {"filename_prefix": "Nexus", "images": ["1", 0]},
                        },
                    },
                    parameter_schema=[
                        {
                            "key": "prompt",
                            "label": "Prompt",
                            "node_id": "1",
                            "input_key": "prompt",
                            "kind": "textarea",
                            "default": "misty mountain",
                            "min_value": None,
                            "max_value": None,
                            "options": [],
                        },
                        {
                            "key": "width",
                            "label": "Width",
                            "node_id": "1",
                            "input_key": "width",
                            "kind": "int",
                            "default": 512,
                            "min_value": 64,
                            "max_value": 2048,
                            "options": [],
                        },
                    ],
                )
            )
            db.flush()
            db.add(
                ComfyRun(
                    id=comfy_run_id,
                    instance_id=comfy_inst_id,
                    workflow_id=comfy_wf_id,
                    state="succeeded",
                    event_count=3,
                    artifacts=[
                        {
                            "filename": "mountain_01.png",
                            "subfolder": "",
                            "type": "output",
                        }
                    ],
                    parameters={"prompt": "golden sunrise peak", "width": 768},
                    created_at=now,
                    updated_at=now,
                )
            )
            shared_fp = hashlib.sha256(
                shared_weight + f":{len(shared_weight)}".encode()
            ).hexdigest()
            db.add(
                ModelAsset(
                    id="44444444-4444-4444-8444-444444444444",
                    source="node",
                    node_id="1" * 64,
                    node_name="GPU Edge Node",
                    root_label="edge-models",
                    rel_path="llm/qwen3-8b.gguf",
                    name="qwen3-8b.gguf",
                    extension=".gguf",
                    category="llm",
                    size_bytes=len(shared_weight),
                    modified_at=now,
                    fingerprint=shared_fp,
                    scanned_at=now,
                )
            )
            db.add(
                GpuDevice(
                    node_id="1" * 64,
                    identity="GPU-e2e-0",
                    sampled_at=now,
                    metrics={
                        "id": "GPU-e2e-0",
                        "name": "RTX 4090 E2E",
                        "backend": "cuda",
                        "memory_kind": "dedicated",
                        "total_mib": 24576.0,
                        "used_mib": 10240.0,
                        "free_mib": 14336.0,
                        "utilization": 64.0,
                        "temperature_c": 59.0,
                        "power_watts": 220.0,
                        "sampled_at": now,
                    },
                )
            )
            db.add(
                GpuDevice(
                    node_id="1" * 64,
                    identity="rocm-card0",
                    sampled_at=now,
                    metrics={
                        "id": "rocm-card0",
                        "name": "Radeon RX 7900 XTX",
                        "backend": "rocm",
                        "memory_kind": "dedicated",
                        "total_mib": 24576.0,
                        "used_mib": 4096.0,
                        "free_mib": 20480.0,
                        "utilization": 33.0,
                        "temperature_c": 58.0,
                        "power_watts": 190.0,
                        "sampled_at": now,
                    },
                )
            )
            for idx, (cpu_v, mem_v, gpu_v, vram_v, temp_v) in enumerate(
                [
                    (18.0, 42.0, 40.0, 35.0, 52.0),
                    (27.5, 45.0, 58.0, 41.5, 57.0),
                    (31.0, 46.5, 64.0, 42.0, 59.0),
                ]
            ):
                stamp = now - (3 - idx) * 300
                db.add(
                    MetricSample(
                        scope="host",
                        sampled_at=stamp,
                        cpu_percent=cpu_v,
                        memory_percent=mem_v,
                        disk_percent=51.0,
                    )
                )
                db.add(
                    MetricSample(
                        scope=f"gpu:{'1' * 64}:GPU-e2e-0",
                        sampled_at=stamp,
                        gpu_util=gpu_v,
                        gpu_vram_percent=vram_v,
                        gpu_temp_c=temp_v,
                        gpu_power_w=220.0,
                    )
                )
            db.commit()
    finally:
        engine.dispose()
    with (
        ThreadingHTTPServer(("127.0.0.1", 18001), HealthFixture) as fixture,
        ThreadingHTTPServer(("127.0.0.1", 18002), LmStudioFixture) as lms_fixture,
    ):
        thread = Thread(target=fixture.serve_forever, daemon=True)
        lms_thread = Thread(target=lms_fixture.serve_forever, daemon=True)
        thread.start()
        lms_thread.start()
        try:
            uvicorn.run(
                "nexus_server.main:app",
                host="127.0.0.1",
                port=18000,
                proxy_headers=False,
            )
        finally:
            fixture.shutdown()
            lms_fixture.shutdown()
            thread.join()
            lms_thread.join()
