import hashlib
import json
from dataclasses import replace
from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import AsyncClient, Client, MockTransport, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from nexus_server.adapters.comfyui import ComfyUI
from nexus_server.adapters.external import ExternalAdapter, HttpProbe
from nexus_server.adapters.litellm import LiteLLM
from nexus_server.adapters.network_services import NetworkServices
from nexus_server.admin import create_admin
from nexus_server.auth import COOKIE
from nexus_server.config import Settings
from nexus_server.db import (
    AiClientKey,
    AiModel,
    AiProvider,
    AiUsage,
    LoginSession,
    User,
    build_engine,
)
from nexus_server.main import create_app
from nexus_server.network_manager import NetworkManager, NetworkSettings
from nexus_server.network_policy import ProxyEndpoint, Target
from nexus_server.problem import ApiProblem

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
        if request.url.path == "/model/delete":
            return Response(200, json={"deleted": payload["id"]})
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
            model_id = response.json()["id"]
            assert requests[-1][1]["litellm_params"]["api_key"] == provider["api_key"]
            assert (
                client.put(
                    root + "/providers/" + provider_id,
                    headers=WRITE,
                    json={**provider, "kind": "openai"},
                ).status_code
                == 409
            )
            rotated = client.put(
                root + "/providers/" + provider_id,
                headers=WRITE,
                json={**provider, "api_key": "rotated-upstream-key"},
            )
            assert (
                rotated.status_code == 200
                and "rotated-upstream-key" not in rotated.text
            )
            assert requests[-2][0] == "/model/new"
            assert (
                requests[-2][1]["litellm_params"]["api_key"] == "rotated-upstream-key"
            )
            assert requests[-1][0] == "/model/delete"
            response = client.post(
                root + "/keys", json={"name": "Test client"}, headers=WRITE
            )
            key_id, key = response.json()["id"], response.json()["key"]
            assert key not in client.get(root + "/keys").text
            with Session(app.state.engine) as db:
                encrypted = db.get(AiProvider, provider_id).credential
                assert encrypted != "rotated-upstream-key"
                assert (
                    Fernet(vault).decrypt(encrypted.encode()).decode()
                    == "rotated-upstream-key"
                )
                assert db.get(AiModel, model_id).remote_id != model_id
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
            app.state.settings = replace(app.state.settings, ai_targets=frozenset())
            blocked_test = client.post(
                root + "/models/" + model_id + "/test", headers=WRITE
            )
            assert (
                blocked_test.status_code == 403
                and blocked_test.json()["error"]["code"] == "ai_target_not_allowed"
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


def test_login_and_gateway_rate_limits(settings):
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
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for _ in range(8):
            res = client.post(
                API + "/auth/login",
                json={**ACCOUNT, "password": "wrong-password"},
                headers=WRITE,
            )
            assert res.status_code == 401
        limited = client.post(
            API + "/auth/login",
            json={**ACCOUNT, "password": "wrong-password"},
            headers=WRITE,
        )
        assert (
            limited.status_code == 429
            and limited.json()["error"]["code"] == "login_rate_limited"
        )
        assert limited.headers["Retry-After"]
        app.state.login_limiter.windows.clear()
        login(client)
        key_resp = client.post(
            API + "/ai/keys", json={"name": "Burst client"}, headers=WRITE
        )
        key_id, token = key_resp.json()["id"], key_resp.json()["key"]
        with Session(app.state.engine) as db:
            provider = AiProvider(
                id="00000000-0000-0000-0000-000000000001",
                name="RateProvider",
                kind="openai_compatible",
                api_base=upstream,
            )
            model = AiModel(
                id="00000000-0000-0000-0000-000000000002",
                name="rate-model",
                provider_id=provider.id,
                upstream_name="m",
                remote_id="r",
            )
            db.add(provider)
            db.flush()
            db.add(model)
            now = int(time())
            db.add_all(
                [
                    AiUsage(
                        key_id=key_id,
                        model="rate-model",
                        at=now,
                        outcome="success",
                    )
                    for _ in range(60)
                ]
            )
            db.commit()
        capped = client.post(
            "/llm/v1/chat/completions",
            headers={"Authorization": "Bearer " + token},
            json={
                "model": "rate-model",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert (
            capped.status_code == 429
            and capped.json()["error"]["code"] == "gateway_rate_limit"
        )


def test_comfy_lifecycle_and_websocket_ticket_security(settings):
    base = "http://comfyui:8188"
    settings = replace(settings, ai_targets=frozenset({base}))
    initialize(settings)
    app = create_app(settings)

    def fake_comfy(request):
        if request.url.path == "/system_stats":
            return Response(200, json={"system": {"os": "posix"}})
        return Response(404)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        with Client(transport=MockTransport(fake_comfy)) as comfy_http:
            app.state.comfy = ComfyUI(comfy_http, settings.ai_targets)
            login(client)
            root = API + "/ai/comfy"
            inst = client.post(
                root + "/instances",
                json={"name": "LocalComfy", "base_url": base},
                headers=WRITE,
            )
            assert inst.status_code == 201
            inst_id = inst.json()["id"]
            wf_payload = {
                "name": "Sample",
                "graph": {"1": {"class_type": "EmptyImage", "inputs": {}}},
            }
            wf = client.post(root + "/workflows", json=wf_payload, headers=WRITE)
            assert wf.status_code == 201
            wf_id = wf.json()["id"]
            assert (
                client.delete(root + "/workflows/" + wf_id, headers=WRITE).status_code
                == 204
            )
            assert (
                client.delete(root + "/instances/" + inst_id, headers=WRITE).status_code
                == 204
            )
            inst_id = client.post(
                root + "/instances",
                json={"name": "LocalComfy", "base_url": base},
                headers=WRITE,
            ).json()["id"]
            wf_id = client.post(
                root + "/workflows", json=wf_payload, headers=WRITE
            ).json()["id"]
            app.state.comfy_worker.close()
            run = client.post(
                root + "/runs",
                json={"instance_id": inst_id, "workflow_id": wf_id},
                headers=WRITE,
            )
            assert run.status_code == 202
            run_id = run.json()["id"]
            assert (
                client.delete(root + "/workflows/" + wf_id, headers=WRITE).status_code
                == 409
            )
            assert (
                client.delete(root + "/instances/" + inst_id, headers=WRITE).status_code
                == 409
            )
            ws_url = f"ws://127.0.0.1{root}/runs/{run_id}/events"
            with pytest.raises(WebSocketDisconnect) as unauth:
                with client.websocket_connect(ws_url, headers={"cookie": ""}):
                    pass
            assert unauth.value.code == 1008
            ws_headers = {"cookie": f"{COOKIE}={client.cookies.get(COOKIE)}"}
            with pytest.raises(WebSocketDisconnect) as exc:
                with client.websocket_connect(ws_url, headers=ws_headers) as ws:
                    ws.send_text("9999999999.tampered")
                    ws.receive_json()
            assert exc.value.code == 1008
            ticket = client.post(f"{root}/runs/{run_id}/ticket", headers=WRITE).json()[
                "ticket"
            ]
            with client.websocket_connect(ws_url, headers=ws_headers) as ws:
                ws.send_text(ticket)
                packet = ws.receive_json()
                assert packet["id"] == run_id and packet["state"] == "queued"


def test_network_api_validation_uninitialized_and_rollback(settings, tmp_path):
    initialize(settings)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get(API + "/network").status_code == 401
        login(client)
        disabled = client.get(API + "/network")
        assert disabled.status_code == 200 and not disabled.json()["enabled"]
        assert (
            client.post(
                API + "/network/preview",
                json={"revision": 0, "policy": {}},
                headers=WRITE,
            ).status_code
            == 503
        )

        class StubRuntime:
            socket = "/run/fake.sock"

        class StubServices(NetworkServices):
            def __init__(self, directory):
                super().__init__(StubRuntime(), "nexus-test", Client(), directory)
                self.fail_reach = False

            def validate(self, candidates):
                return None

            def activate(self, kind, identity=None):
                return None

            def container(self, kind, *, optional=False):
                return "stub-" + kind

            def reach(self, kind, contents):
                if self.fail_reach:
                    self.fail_reach = False
                    raise ApiProblem(
                        502, "network_probe_failed", f"{kind}: probe failed"
                    )

            def upstream(self, target):
                return None

        net_settings = NetworkSettings()
        net_settings.project = "nexus-test"
        net_settings.targets = {
            "app": Target(name="Demo", url="http://demo:8080", health_path="/")
        }
        net_settings.endpoints = [ProxyEndpoint(host="proxy.internal", port=3128)]
        net_settings.credentials = {
            "cred": {"username": "u-secret", "password": "p-secret"}
        }
        services = StubServices(tmp_path / "net")
        app.state.network = NetworkManager(app.state.engine, net_settings, services)

        policy = {
            "routes": [
                {
                    "domain": "app.nexus.test",
                    "target": "app",
                    "path": "/",
                    "tls": "http",
                }
            ],
            "nodes": [
                {
                    "name": "p1",
                    "protocol": "http",
                    "host": "proxy.internal",
                    "port": 3128,
                    "credential": "cred",
                }
            ],
            "groups": [{"name": "g1", "members": ["p1", "direct"], "selected": "p1"}],
            "assignments": {"comfyui": "g1"},
        }
        # Active files do not exist yet; preview should auto-initialize cleanly instead of 500.
        preview = client.post(
            API + "/network/preview",
            json={"revision": 0, "policy": policy},
            headers=WRITE,
        )
        assert preview.status_code == 200
        assert "p-secret" not in preview.text and "[redacted]" in preview.text
        stale = client.post(
            API + "/network/preview",
            json={"revision": 9, "policy": policy},
            headers=WRITE,
        )
        assert (
            stale.status_code == 409
            and stale.json()["error"]["code"] == "network_revision_conflict"
        )
        applied = client.post(
            API + "/network/apply",
            json={"revision": 0, "policy": policy, "confirm": True},
            headers=WRITE,
        )
        assert applied.status_code == 200 and applied.json()["revision"] == 1

        services.fail_reach = True
        rolled = client.post(
            API + "/network/apply",
            json={"revision": 1, "policy": {}, "confirm": True},
            headers=WRITE,
        )
        assert (
            rolled.status_code == 502
            and rolled.json()["error"]["code"] == "network_rolled_back"
        )
        after = client.get(API + "/network").json()
        assert after["revision"] == 1 and after["result"] == "rolled_back"


def test_allowed_hosts_allows_configured_domain(settings):
    settings = replace(
        settings, allowed_hosts=("127.0.0.1", "localhost", "api", "nexus.example.test")
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        assert (
            client.get(
                API + "/health", headers={"host": "nexus.example.test"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                API + "/health", headers={"host": "other.example.test"}
            ).status_code
            == 400
        )
