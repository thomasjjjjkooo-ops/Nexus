from pathlib import Path
from time import time
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import ComfyRun
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}
SAMPLE_GRAPH = {
    "1": {
        "class_type": "EmptyImage",
        "inputs": {
            "width": 256,
            "height": 160,
            "batch_size": 1,
            "prompt": "cyberpunk cat",
        },
    },
    "2": {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": "Nexus", "images": ["1", 0]},
    },
}


class FakeComfy:
    def __init__(self, allowed_base: str):
        self.allowed_base = allowed_base
        self.submitted: list[dict] = []

    def ensure(self, base: str) -> str:
        return base

    def call(self, base: str, path: str, payload: dict | None = None):
        if path == "/system_stats":
            return {"system": {"os": "linux"}}
        return {}

    def submit(self, base: str, workflow: dict, identity: str) -> str:
        self.submitted.append(workflow)
        return "prompt_1"


def test_comfy_parameters_and_gallery_flow(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'comfy_params.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")

    settings = Settings(
        database_url=url,
        ai_encryption_key=Fernet.generate_key().decode(),
        ai_targets=frozenset({"http://127.0.0.1:8188"}),
        login_per_minute=50,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://localhost") as client:
        create_admin(app.state.engine, "admin", "secret-pass-123")
        app.state.comfy = FakeComfy("http://127.0.0.1:8188")

        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "secret-pass-123"},
            headers=WRITE,
        )
        assert login.status_code == 200

        inst = client.post(
            "/api/v1/ai/comfy/instances",
            json={"name": "Studio Comfy", "base_url": "http://127.0.0.1:8188"},
            headers=WRITE,
        )
        assert inst.status_code == 201
        instance_id = inst.json()["id"]

        # Create workflow with parameter schema
        wf = client.post(
            "/api/v1/ai/comfy/workflows",
            json={
                "name": "Poster Generator",
                "graph": SAMPLE_GRAPH,
                "parameter_schema": [
                    {
                        "key": "prompt",
                        "label": "Prompt",
                        "node_id": "1",
                        "input_key": "prompt",
                        "kind": "textarea",
                        "default": "cyberpunk cat",
                    },
                    {
                        "key": "width",
                        "label": "Width",
                        "node_id": "1",
                        "input_key": "width",
                        "kind": "int",
                        "default": 256,
                        "min_value": 64,
                        "max_value": 1024,
                    },
                ],
            },
            headers=WRITE,
        )
        assert wf.status_code == 201
        workflow_id = wf.json()["id"]
        assert len(wf.json()["parameter_schema"]) == 2

        # Update parameter schema: reject link binding
        bad_update = client.put(
            f"/api/v1/ai/comfy/workflows/{workflow_id}",
            json={
                "parameter_schema": [
                    {
                        "key": "bad",
                        "label": "Bad",
                        "node_id": "2",
                        "input_key": "images",
                        "kind": "text",
                    }
                ]
            },
            headers=WRITE,
        )
        assert bad_update.status_code == 422
        assert bad_update.json()["error"]["code"] == "comfy_invalid_parameter"

        # Update parameter schema: add prefix parameter
        good_update = client.put(
            f"/api/v1/ai/comfy/workflows/{workflow_id}",
            json={
                "parameter_schema": [
                    {
                        "key": "prompt",
                        "label": "Prompt",
                        "node_id": "1",
                        "input_key": "prompt",
                        "kind": "textarea",
                        "default": "cyberpunk cat",
                    },
                    {
                        "key": "width",
                        "label": "Width",
                        "node_id": "1",
                        "input_key": "width",
                        "kind": "int",
                        "default": 256,
                        "min_value": 64,
                        "max_value": 1024,
                    },
                    {
                        "key": "prefix",
                        "label": "Filename prefix",
                        "node_id": "2",
                        "input_key": "filename_prefix",
                        "kind": "text",
                        "default": "Nexus",
                    },
                ]
            },
            headers=WRITE,
        )
        assert good_update.status_code == 200
        assert len(good_update.json()["parameter_schema"]) == 3

        # Reject out-of-range parameter at run submission time
        bad_run = client.post(
            "/api/v1/ai/comfy/runs",
            json={
                "instance_id": instance_id,
                "workflow_id": workflow_id,
                "parameters": {"width": 4096},
            },
            headers=WRITE,
        )
        assert bad_run.status_code == 422
        assert bad_run.json()["error"]["code"] == "comfy_invalid_parameter"

        # Valid parameterized run persists parameters
        ok_run = client.post(
            "/api/v1/ai/comfy/runs",
            json={
                "instance_id": instance_id,
                "workflow_id": workflow_id,
                "parameters": {"prompt": "neon forest", "width": 512},
            },
            headers=WRITE,
        )
        assert ok_run.status_code == 202
        assert ok_run.json()["parameters"] == {"prompt": "neon forest", "width": 512}

        # Seed two completed runs to verify Gallery listing, filtering, and search
        now = int(time())
        with Session(app.state.engine) as db:
            db.add(
                ComfyRun(
                    id=str(uuid4()),
                    instance_id=instance_id,
                    workflow_id=workflow_id,
                    state="succeeded",
                    event_count=4,
                    artifacts=[
                        {
                            "filename": "aurora_01.png",
                            "subfolder": "",
                            "type": "output",
                        }
                    ],
                    parameters={"prompt": "aurora borealis", "width": 768},
                    created_at=now - 10,
                    updated_at=now - 5,
                )
            )
            db.add(
                ComfyRun(
                    id=str(uuid4()),
                    instance_id=instance_id,
                    workflow_id=workflow_id,
                    state="succeeded",
                    event_count=4,
                    artifacts=[
                        {
                            "filename": "desert_02.png",
                            "subfolder": "",
                            "type": "output",
                        }
                    ],
                    parameters={"prompt": "red desert dunes", "width": 512},
                    created_at=now,
                    updated_at=now,
                )
            )
            db.commit()

        gallery = client.get("/api/v1/ai/comfy/gallery")
        assert gallery.status_code == 200
        payload = gallery.json()
        assert payload["total"] == 2
        assert payload["items"][0]["filename"] == "desert_02.png"
        assert payload["items"][0]["parameters"]["prompt"] == "red desert dunes"

        filtered = client.get(
            f"/api/v1/ai/comfy/gallery?workflow_id={workflow_id}&search=aurora"
        )
        assert filtered.status_code == 200
        assert filtered.json()["total"] == 1
        assert filtered.json()["items"][0]["filename"] == "aurora_01.png"
