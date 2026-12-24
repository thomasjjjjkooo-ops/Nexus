from pathlib import Path
from time import time
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.catalog import DeploymentPlan
from nexus_server.config import Settings
from nexus_server.db import Application, Deployment, DeploymentOperation, build_engine
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}
TEST_KEY = Fernet.generate_key().decode()


def _setup_db(tmp_path: Path, monkeypatch) -> str:
    url = f"sqlite:///{(tmp_path / 'openlist_catalog.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    create_admin(engine, "admin", "openlist-admin-pass-123")
    engine.dispose()
    return url


def test_openlist_template_variants_secrets_and_host_binds(tmp_path, monkeypatch):
    url = _setup_db(tmp_path, monkeypatch)
    media_root = tmp_path / "media"
    movies = media_root / "movies"
    movies.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    settings = Settings(
        database_url=url,
        ai_encryption_key=TEST_KEY,
        storage_bind_roots=(media_root, Path("relative"), tmp_path / "absent"),
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "openlist-admin-pass-123"},
            headers=WRITE,
        )
        assert login.status_code == 200

        templates = {
            item["id"]: item for item in client.get("/api/v1/catalog/templates").json()
        }
        openlist = templates["openlist"]
        versions = {v["version"] for v in openlist["versions"]}
        assert {
            "4.2.0",
            "4.2.0-ffmpeg",
            "4.2.0-aria2",
            "4.2.0-aio",
            "4.1.10",
        } <= versions
        assert openlist["allow_host_binds"] is True
        env_map = {item["key"]: item for item in openlist["environment"]}
        assert env_map["OPENLIST_ADMIN_PASSWORD"]["secret"] is True
        assert "Asia/Shanghai" in env_map["TZ"]["options"]
        assert "true" in env_map["RUN_ARIA2"]["options"]

        roots = client.get("/api/v1/catalog/bind-roots")
        assert roots.status_code == 200
        assert roots.json() == [str(media_root.resolve())]

        # Custom templates may not enable host binds.
        custom_bind_yaml = """
id: custom-bind-attempt
name: Custom Bind Attempt
category: storage
source: https://example.com/custom
allow_host_binds: true
versions:
  - version: "1.0.0"
    image: ghcr.io/example/storage:1.0.0@sha256:abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789
    download_bytes: { amd64: 1000000, arm64: 1000000 }
ports: [{ key: http, container: 8080, default: 18099 }]
volumes: [{ key: data, path: /data }]
healthcheck: { type: process }
requirements: { cpu_cores: 1, memory_mib: 128 }
"""
        bad_custom = client.post(
            "/api/v1/catalog/custom",
            json={"yaml_text": custom_bind_yaml},
            headers=WRITE,
        )
        assert bad_custom.status_code == 422
        assert bad_custom.json()["error"]["code"] == "unsafe_template"

        # Bind OPENLIST_ADMIN_PASSWORD via Password Manager and mount allowlisted host dir.
        admin_pw_value = "openlist-initial-vault-fixture-999"
        pw = client.post(
            "/api/v1/passwords",
            json={
                "application": "OpenList",
                "username": "admin",
                "password": admin_pw_value,
            },
            headers=WRITE,
        )
        assert pw.status_code == 201
        pw_id = pw.json()["id"]

        preview = client.post(
            "/api/v1/catalog/preview",
            json={
                "template_id": "openlist",
                "name": "OpenList AIO",
                "version": "4.2.0-aio",
                "ports": {"http": 15244},
                "environment": {
                    "OPENLIST_ADMIN_PASSWORD": f"secret:{pw_id}",
                    "TZ": "Asia/Shanghai",
                    "RUN_ARIA2": "true",
                    "UMASK": "022",
                },
                "host_binds": [
                    {
                        "source": str(movies),
                        "target_name": "movies",
                        "read_only": True,
                    }
                ],
            },
            headers=WRITE,
        )
        assert preview.status_code == 200
        plan = DeploymentPlan.model_validate(preview.json()["plan"])
        assert plan.secret_bindings == {"OPENLIST_ADMIN_PASSWORD": pw_id}
        assert "${NEXUS_SECRET_OPENLIST_ADMIN_PASSWORD}" in plan.compose_yaml
        assert admin_pw_value not in plan.compose_yaml
        assert "/data/movies" in plan.compose_yaml
        assert "read_only: true" in plan.compose_yaml
        assert "create_host_path: false" in plan.compose_yaml
        assert client.app.state.deployment_worker.resolve_secrets(plan) == {
            "OPENLIST_ADMIN_PASSWORD": admin_pw_value
        }

        # Outside NEXUS_STORAGE_BIND_ROOTS is rejected.
        rejected_outside = client.post(
            "/api/v1/catalog/preview",
            json={
                "template_id": "openlist",
                "name": "OpenList Outside",
                "version": "4.2.0",
                "ports": {"http": 15245},
                "host_binds": [
                    {
                        "source": str(outside),
                        "target_name": "escape",
                        "read_only": True,
                    }
                ],
            },
            headers=WRITE,
        )
        assert rejected_outside.status_code == 422
        assert rejected_outside.json()["error"]["code"] == "host_bind_not_allowed"

        # Non-bind-enabled template rejects host binds.
        rejected_template = client.post(
            "/api/v1/catalog/preview",
            json={
                "template_id": "caddy",
                "name": "Caddy Bind Attempt",
                "version": templates["caddy"]["versions"][0]["version"],
                "ports": {p["key"]: p["default"] for p in templates["caddy"]["ports"]},
                "host_binds": [
                    {
                        "source": str(movies),
                        "target_name": "movies",
                        "read_only": True,
                    }
                ],
            },
            headers=WRITE,
        )
        assert rejected_template.status_code == 422
        assert rejected_template.json()["error"]["code"] == "host_binds_not_allowed"

        # A retained plan must still refer to an authorized directory on restore.
        dep_id = str(uuid4())
        with Session(client.app.state.engine) as session:
            session.add(
                Deployment(
                    id=dep_id,
                    name="Retained OpenList",
                    template_id="openlist",
                    state="retained",
                    plan=plan.model_dump(mode="json"),
                    volume_names=list(plan.volumes.values()),
                    last_operation_id=str(uuid4()),
                )
            )
            session.commit()
        monkeypatch.setattr(
            client.app.state.deployment_engine, "executable", lambda: "docker"
        )
        movies.rmdir()
        for missing in (True, False):
            if not missing:
                movies.write_text("a regular file", encoding="utf-8")
            response = client.post(
                f"/api/v1/catalog/deployments/{dep_id}/restore",
                json={"confirm": True},
                headers=WRITE,
            )
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "host_bind_not_allowed"


def test_openlist_controlled_password_reset(tmp_path, monkeypatch):
    url = _setup_db(tmp_path, monkeypatch)
    settings = Settings(database_url=url, ai_encryption_key=TEST_KEY)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "openlist-admin-pass-123"},
            headers=WRITE,
        )
        rotated_value = "rotated-openlist-fixture-456"
        pw = client.post(
            "/api/v1/passwords",
            json={
                "application": "OpenList",
                "username": "admin",
                "password": rotated_value,
            },
            headers=WRITE,
        )
        pw_id = pw.json()["id"]

        dep_id = str(uuid4())
        op_id = str(uuid4())
        now = int(time())
        with Session(client.app.state.engine) as session:
            session.add(
                Application(
                    id=dep_id,
                    name="My OpenList",
                    kind="docker",
                    container_id="openlist-ctr-123",
                    ui_url="http://127.0.0.1:5244",
                    health_url="http://127.0.0.1:5244/ping",
                )
            )
            session.add(
                Deployment(
                    id=dep_id,
                    name="My OpenList",
                    template_id="openlist",
                    state="active",
                    plan={},
                    volume_names=["nexusapp-openlist-data"],
                    last_operation_id=op_id,
                )
            )
            session.add(
                DeploymentOperation(
                    id=op_id,
                    deployment_id=dep_id,
                    kind="deploy",
                    actor="admin",
                    state="done",
                    step="done",
                    started_from="deploying",
                    plan={},
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()

        recorded_calls: list[tuple[str, ...]] = []
        labels = {"io.nexus.deployment": dep_id}

        def run(*args, timeout, private_input):
            assert client.app.state.engine.pool.checkedout() == 0
            assert private_input == rotated_value.encode()
            assert rotated_value not in " ".join(args)
            recorded_calls.append(args)
            return ""

        monkeypatch.setattr(
            client.app.state.deployment_engine.docker,
            "inspect",
            lambda _: {"Config": {"Labels": labels}, "State": {"Running": True}},
        )
        monkeypatch.setattr(
            client.app.state.deployment_engine, "executable", lambda: "/usr/bin/docker"
        )
        monkeypatch.setattr(
            client.app.state.deployment_engine,
            "run",
            run,
        )

        res = client.post(
            f"/api/v1/catalog/deployments/{dep_id}/openlist-password",
            json={"password_id": pw_id},
            headers=WRITE,
        )
        assert res.status_code == 200
        assert res.json() == {"deployment_id": dep_id, "updated": True}
        assert len(recorded_calls) == 1
        assert recorded_calls[0][:5] == ("exec", "-i", "openlist-ctr-123", "sh", "-c")
        labels["io.nexus.deployment"] = str(uuid4())
        assert (
            client.post(
                f"/api/v1/catalog/deployments/{dep_id}/openlist-password",
                json={"password_id": pw_id},
                headers=WRITE,
            ).status_code
            == 409
        )
        assert len(recorded_calls) == 1

        audits = client.get("/api/v1/audit").json()
        assert any(
            item["action"] == "catalog.openlist.password_set"
            and item["subject"] == "My OpenList"
            for item in audits
        )
