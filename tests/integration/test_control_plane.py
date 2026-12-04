import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import AsyncClient, Client, MockTransport, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.adapters.external import ExternalAdapter, HttpProbe
from nexus_server.adapters.litellm import LiteLLM
from nexus_server.admin import create_admin
from nexus_server.auth import COOKIE
from nexus_server.config import Settings
from nexus_server.db import AiClientKey, AiProvider, LoginSession, User, build_engine
from nexus_server.main import create_app

API = "/api/v1"
WRITE = {"X-Nexus-Request": "1"}
ACCOUNT = {"username": "test-admin", "password": "test-only-console-credentials"}
PROBE = "http://service.internal/health"
EXTERNAL = {
    "name": "Files",
    "kind": "external",
    "ui_url": "https://service.example/",
    "health_url": PROBE,
}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'nexus.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    config = Path(__file__).resolve().parents[2] / "apps/server/alembic.ini"
    command.upgrade(Config(str(config)), "head")
    return Settings(database_url=url, health_targets=frozenset({PROBE}))


def initialize(settings):
    engine = build_engine(settings.database_url)
    try:
        create_admin(engine, ACCOUNT["username"], ACCOUNT["password"])
    finally:
        engine.dispose()


def login(client):
    response = client.post(API + "/auth/login", json=ACCOUNT, headers=WRITE)
    assert response.status_code == 200
    return response


def test_login_initialization_cookie_and_revocation(settings):
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        for path in ("/apps", "/system/status", "/audit"):
            assert client.get(API + path).status_code == 401
        assert client.post(API + "/auth/login", json=ACCOUNT).status_code == 403
        assert (
            client.post(API + "/auth/login", json=ACCOUNT, headers=WRITE).json()[
                "error"
            ]["code"]
            == "admin_not_initialized"
        )
        initialize(settings)
        with pytest.raises(ValueError, match="already initialized"):
            initialize(settings)
        rejected = client.post(
            API + "/auth/login",
            json={**ACCOUNT, "password": "incorrect"},
            headers=WRITE,
        )
        assert rejected.status_code == 401
        response = login(client)
        assert response.headers["cache-control"] == "no-store"
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie
        token = client.cookies.get(COOKIE)
        with Session(client.app.state.engine) as database:
            assert database.scalar(select(User.password_hash)).startswith("$argon2id$")
            assert (
                database.scalar(select(LoginSession.token_hash))
                == hashlib.sha256(token.encode()).hexdigest()
            )
        assert client.get(API + "/auth/me").json()["username"] == ACCOUNT["username"]
        assert client.post(API + "/auth/logout").status_code == 403
        assert client.post(API + "/auth/logout", headers=WRITE).status_code == 204
        client.cookies.set(COOKIE, token)
        assert client.get(API + "/auth/me").status_code == 401


def test_apps_and_sessions_persist_across_restart(settings):
    initialize(settings)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        login(client)
        assert client.post(API + "/apps", json=EXTERNAL).status_code == 403
        denied = client.post(
            API + "/apps",
            json={**EXTERNAL, "health_url": PROBE + "/other"},
            headers=WRITE,
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "health_target_not_allowed"
        invalid = client.post(
            API + "/apps",
            json={**EXTERNAL, "ui_url": "https://user:secret@service.example/"},
            headers=WRITE,
        )
        assert invalid.status_code == 422 and "secret" not in invalid.text
        saved = client.post(API + "/apps", json=EXTERNAL, headers=WRITE)
        assert saved.status_code == 201
        app_id = saved.json()["id"]
        token = client.cookies.get(COOKIE)
        assert (
            client.post(API + f"/apps/{app_id}/restart", headers=WRITE).status_code
            == 409
        )
        assert client.get(API + "/apps/docker/containers").json() == {
            "enabled": False,
            "containers": [],
        }
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        client.cookies.set(COOKIE, token)
        assert client.get(API + "/apps").json()[0]["id"] == app_id
        assert (
            client.put(
                API + f"/apps/{app_id}",
                json={**EXTERNAL, "name": "OpenList"},
                headers=WRITE,
            ).status_code
            == 200
        )
        assert client.get(API + f"/apps/{app_id}").json()["name"] == "OpenList"
        metrics = client.get(API + "/system/status").json()
        assert (
            metrics["memory"]["total_bytes"] > 0 and metrics["disk"]["total_bytes"] > 0
        )
        assert client.delete(API + f"/apps/{app_id}", headers=WRITE).status_code == 204
        assert client.get(API + "/apps").json() == []
        assert {"app.register", "app.update", "app.unregister"} <= {
            item["action"] for item in client.get(API + "/audit").json()
        }


def test_probe_refuses_redirects(settings):
    initialize(settings)
    destinations = []

    def redirect(request):
        destinations.append(str(request.url))
        return Response(302, headers={"Location": "http://private.example/secret"})

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with Client(transport=MockTransport(redirect)) as transport:
            app.state.external = ExternalAdapter(
                HttpProbe(transport, settings.health_targets)
            )
            login(client)
            response = client.post(API + "/apps", json=EXTERNAL, headers=WRITE)
            assert response.status_code == 201
            status = client.get(
                API + "/apps/" + response.json()["id"] + "/status"
            ).json()
            assert status["health"] == "unhealthy"
            assert destinations == [PROBE]


def test_ai_gateway_secrets_and_upstream_routing(settings):
    upstream = "http://inference:8080/v1"
    vault = Fernet.generate_key()
    settings = replace(
        settings,
        ai_targets=frozenset({upstream}),
        litellm_url="http://litellm:4000",
        litellm_key="test-master",
        ai_encryption_key=vault.decode(),
    )
    initialize(settings)
    requests = []

    def fake_broker(request):
        assert request.headers["authorization"] == "Bearer test-master"
        payload = json.loads(request.content)
        requests.append((request.url.path, payload))
        if request.url.path == "/model/new":
            return Response(200, json={"model_info": payload["model_info"]})
        if payload.get("stream"):
            return Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=(
                    b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\n'
                    b'data: {"choices":[],"usage":{"prompt_tokens":13,"completion_tokens":1}}\n\n'
                    b"data: [DONE]\n\n"
                ),
            )
        return Response(401, text="Do not expose private-upstream-key")

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        with Client(transport=MockTransport(fake_broker)) as broker:
            stream = AsyncClient(transport=MockTransport(fake_broker))
            client.portal.call(app.state.litellm.stream.aclose)
            app.state.litellm = LiteLLM(
                settings.litellm_url, settings.litellm_key, broker, stream
            )
            root = API + "/ai"
            provider = {
                "name": "Local",
                "kind": "openai_compatible",
                "api_base": upstream,
                "api_key": "private-upstream-key",
            }
            assert client.get(root + "/providers").status_code == 401
            login(client)
            denied = client.post(
                root + "/providers",
                headers=WRITE,
                json={
                    **provider,
                    "api_base": upstream + "/other",
                },
            )
            assert denied.status_code == 403
            response = client.post(root + "/providers", json=provider, headers=WRITE)
            assert response.status_code == 201 and response.json()["has_api_key"]
            assert "private-upstream-key" not in response.text
            provider_id = response.json()["id"]
            response = client.post(
                root + "/models",
                headers=WRITE,
                json={
                    "name": "local",
                    "provider_id": provider_id,
                    "upstream_name": "native",
                },
            )
            assert response.status_code == 201
            assert requests[-1][1]["litellm_params"]["api_key"] == provider["api_key"]
            assert (
                client.put(
                    root + "/providers/" + provider_id, headers=WRITE, json=provider
                ).status_code
                == 409
            )
            response = client.post(
                root + "/keys", json={"name": "Test client"}, headers=WRITE
            )
            key_id, key = response.json()["id"], response.json()["key"]
            assert key not in client.get(root + "/keys").text
            with Session(app.state.engine) as db:
                encrypted = db.get(AiProvider, provider_id).credential
                assert encrypted != provider["api_key"]
                assert (
                    Fernet(vault).decrypt(encrypted.encode()).decode()
                    == provider["api_key"]
                )
                assert (
                    db.get(AiClientKey, key_id).token_hash
                    == hashlib.sha256(key.encode()).hexdigest()
                )

            authorization = {"Authorization": "Bearer " + key}
            endpoint = "/llm/v1/chat/completions"
            payload = {
                "model": "local",
                "messages": [{"role": "user", "content": "hello"}],
                "stream": True,
                "api_key": "injected",
                "api_base": "http://injected",
            }
            assert client.post(endpoint, json=payload).status_code == 401
            response = client.post(endpoint, json=payload, headers=authorization)
            assert response.status_code == 200 and "data: [DONE]" in response.text
            forwarded = requests[-1][1]
            assert "api_key" not in forwarded and "api_base" not in forwarded
            assert forwarded["stream_options"] == {"include_usage": True}
            failed = client.post(
                endpoint, json={**payload, "stream": False}, headers=authorization
            )
            assert failed.status_code == 502 and provider["api_key"] not in failed.text
            (row,) = client.get(root + "/usage").json()
            assert (
                row["requests"],
                row["failures"],
                row["input_tokens"],
                row["output_tokens"],
            ) == (2, 1, 13, 1)
            assert row["mean_first_token_ms"] is not None
            assert (
                client.delete(root + "/keys/" + key_id, headers=WRITE).status_code
                == 204
            )
            assert (
                client.get("/llm/v1/models", headers=authorization).status_code == 401
            )


def test_catalog_preflight_and_explicit_deploy_confirmation(settings):
    initialize(settings)
    payload = {
        "template_id": "caddy",
        "name": "Fixture",
        "version": "2.11.2",
        "ports": {"http": 8089},
    }
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert client.get(API + "/catalog/templates").status_code == 401
        login(client)
        preview = client.post(API + "/catalog/preview", json=payload, headers=WRITE)
        assert preview.status_code == 200
        assert "host_ip: 127.0.0.1" in preview.json()["plan"]["compose_yaml"]
        assert preview.json()["blockers"]
        assert (
            client.post(
                API + "/catalog/deployments", json=payload, headers=WRITE
            ).status_code
            == 422
        )
        disabled = client.post(
            API + "/catalog/deployments",
            json={**payload, "confirm": True},
            headers=WRITE,
        )
        assert (
            disabled.status_code == 503
            and disabled.json()["error"]["code"] == "docker_disabled"
        )
        assert client.get(API + "/catalog/deployments").json() == []
