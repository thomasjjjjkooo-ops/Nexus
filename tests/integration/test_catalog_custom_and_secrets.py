from pathlib import Path

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from nexus_server.admin import create_admin
from nexus_server.catalog import DeploymentPlan
from nexus_server.config import Settings
from nexus_server.db import build_engine
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}
TEST_KEY = Fernet.generate_key().decode()

CUSTOM_YAML = """
id: custom-echo
name: Custom Echo
category: development
source: https://example.com/echo
versions:
  - version: "1.0.0"
    image: ghcr.io/example/echo:1.0.0@sha256:abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789
    download_bytes: { amd64: 2048000, arm64: 2048000 }
ports: [{ key: http, container: 8080, default: 18095 }]
volumes: [{ key: data, path: /data }]
environment:
  - key: ECHO_API_SECRET
    secret: true
healthcheck: { type: process }
requirements: { cpu_cores: 1, memory_mib: 128 }
"""


def test_custom_catalog_import_and_password_vault_secret_binding(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'catalog_custom.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    create_admin(engine, "admin", "catalog-admin-pass-123")
    engine.dispose()

    settings = Settings(database_url=url, ai_encryption_key=TEST_KEY)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "catalog-admin-pass-123"},
            headers=WRITE,
        )
        assert login.status_code == 200

        # All 16 built-in templates are available.
        templates = client.get("/api/v1/catalog/templates")
        assert templates.status_code == 200
        ids = {item["id"] for item in templates.json()}
        assert {"vllm", "n8n", "qdrant", "speaches", "kokoro-tts", "searxng"} <= ids

        # Unsafe custom template is rejected.
        bad = client.post(
            "/api/v1/catalog/custom",
            json={"yaml_text": CUSTOM_YAML.replace("/data", "/var/run/docker.sock")},
            headers=WRITE,
        )
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "unsafe_template"

        # Valid custom template imports cleanly and appears in list.
        imported = client.post(
            "/api/v1/catalog/custom",
            json={"yaml_text": CUSTOM_YAML},
            headers=WRITE,
        )
        assert imported.status_code == 201
        assert imported.json()["id"] == "custom-echo"
        assert imported.json()["custom"] is True

        # Duplicate custom template id is rejected.
        dup = client.post(
            "/api/v1/catalog/custom",
            json={"yaml_text": CUSTOM_YAML},
            headers=WRITE,
        )
        assert dup.status_code == 409

        # Create a vault password entry and bind it to the custom template preview.
        vault_value = "super-sensitive-qdrant-api-credential"
        pw = client.post(
            "/api/v1/passwords",
            json={
                "application": "Custom Echo",
                "username": "api",
                "password": vault_value,
            },
            headers=WRITE,
        )
        assert pw.status_code == 201
        password_id = pw.json()["id"]

        preview = client.post(
            "/api/v1/catalog/preview",
            json={
                "template_id": "custom-echo",
                "name": "Echo Instance",
                "version": "1.0.0",
                "ports": {"http": 18095},
                "environment": {"ECHO_API_SECRET": f"secret:{password_id}"},
            },
            headers=WRITE,
        )
        assert preview.status_code == 200
        body = preview.json()
        plan = DeploymentPlan.model_validate(body["plan"])
        assert plan.secret_bindings == {"ECHO_API_SECRET": password_id}
        assert "${NEXUS_SECRET_ECHO_API_SECRET}" in plan.compose_yaml
        assert vault_value not in plan.compose_yaml

        # DeploymentWorker resolves the exact encrypted secret at runtime without leaking it in preview.
        worker = client.app.state.deployment_worker
        assert worker.resolve_secrets(plan) == {"ECHO_API_SECRET": vault_value}

        # Missing secret UUID produces a preflight blocker.
        missing_preview = client.post(
            "/api/v1/catalog/preview",
            json={
                "template_id": "custom-echo",
                "name": "Echo Instance",
                "version": "1.0.0",
                "ports": {"http": 18095},
                "environment": {
                    "ECHO_API_SECRET": "secret:00000000-0000-0000-0000-000000000000"
                },
            },
            headers=WRITE,
        )
        assert missing_preview.status_code == 200
        assert any(
            "does not exist" in reason for reason in missing_preview.json()["blockers"]
        )

        # Delete custom template and verify audit events.
        deleted = client.delete("/api/v1/catalog/custom/custom-echo", headers=WRITE)
        assert deleted.status_code == 204
        after_ids = {
            item["id"] for item in client.get("/api/v1/catalog/templates").json()
        }
        assert "custom-echo" not in after_ids

        audit_actions = [item["action"] for item in client.get("/api/v1/audit").json()]
        assert "catalog.custom.import" in audit_actions
        assert "catalog.custom.delete" in audit_actions
