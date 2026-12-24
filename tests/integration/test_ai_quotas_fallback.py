from pathlib import Path

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import AuditEvent
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


class FakeLiteLLM:
    def __init__(self, fail_models: set[str] | None = None):
        self.enabled = True
        self.fail_models = set(fail_models or ())
        self.registered: dict[str, dict] = {}
        self.calls: list[dict] = []

    def register(self, alias: str, identity: str, parameters: dict) -> str:
        remote_id = f"remote-{identity}"
        self.registered[remote_id] = {"alias": alias, **parameters}
        return remote_id

    def remove(self, remote_id: str) -> None:
        self.registered.pop(remote_id, None)

    async def completion(self, payload: dict) -> httpx2.Response:
        self.calls.append(dict(payload))
        model = payload["model"]
        request = httpx2.Request("POST", "http://litellm:4000/v1/chat/completions")
        if model in self.fail_models:
            return httpx2.Response(
                502,
                json={"error": {"message": f"upstream {model} down"}},
                request=request,
            )
        if payload.get("stream"):
            body = (
                b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n'
                b'data: {"choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":500}}\n\n'
                b"data: [DONE]\n\n"
            )
            return httpx2.Response(
                200,
                content=body,
                headers={"content-type": "text/event-stream"},
                request=request,
            )
        return httpx2.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "model": model,
                "choices": [{"message": {"role": "assistant", "content": "OK"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
            },
            request=request,
        )


@pytest.fixture
def ai_client(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'ai.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    settings = Settings(
        url,
        ai_encryption_key=Fernet.generate_key().decode(),
        ai_targets=frozenset(
            {"http://127.0.0.1:18080/v1", "http://127.0.0.1:18081/v1"}
        ),
    )
    app = create_app(settings)
    fake = FakeLiteLLM()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        create_admin(app.state.engine, "admin", "correct horse battery staple")
        app.state.litellm = fake
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "correct horse battery staple"},
            headers=WRITE,
        )
        assert login.status_code == 200
        yield client, fake


@pytest.mark.parametrize(
    "path, field, credential, flag",
    [
        ("providers", "api_base", "api_key", "has_api_key"),
        ("ollama/instances", "base_url", "api_token", "has_token"),
        ("lmstudio/instances", "base_url", "api_key", "has_api_key"),
    ],
)
def test_changing_ai_destination_does_not_forward_stored_keys(
    ai_client, monkeypatch, path, field, credential, flag
):
    client, _ = ai_client
    engine = client.app.state.engine
    probes = []

    def inspect(base, *, token):
        assert engine.pool.checkedout() == 0
        probes.append((base, token))

    monkeypatch.setattr(client.app.state.lmstudio, "inspect", inspect)
    endpoint = "/api/v1/ai/" + path
    original = {"name": "First", field: "http://127.0.0.1:18080/v1"}
    if path == "providers":
        original["kind"] = "openai_compatible"
    result = client.post(
        endpoint, json={**original, credential: "test-token"}, headers=WRITE
    )
    assert result.status_code == 201 and result.json()[flag]
    item = endpoint + "/" + result.json()["id"]
    assert client.put(item, json={**original, "name": "Renamed"}, headers=WRITE).json()[
        flag
    ]
    second = {**original, field: "http://127.0.0.1:18081/v1"}
    changed = client.put(item, json=second, headers=WRITE)
    assert changed.status_code == 200 and not changed.json()[flag]
    if path == "lmstudio/instances":
        assert probes[-1] == (second[field], None)
    if path == "ollama/instances":
        with Session(engine) as db:
            event = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == "ai.ollama.instance.create"
                )
            )
            assert (event.subject, event.outcome) == ("First", "success")


def test_ai_gateway_pricing_fallback_quotas_and_trends(ai_client):
    client, fake = ai_client

    provider = client.post(
        "/api/v1/ai/providers",
        json={
            "name": "Local Proxy",
            "kind": "openai_compatible",
            "api_base": "http://127.0.0.1:18080/v1",
        },
        headers=WRITE,
    )
    assert provider.status_code == 201
    provider_id = provider.json()["id"]

    backup = client.post(
        "/api/v1/ai/models",
        json={
            "name": "backup-fast",
            "provider_id": provider_id,
            "upstream_name": "qwen-backup",
            "input_price_per_1m": 1.0,
            "output_price_per_1m": 2.0,
        },
        headers=WRITE,
    )
    assert backup.status_code == 201

    primary = client.post(
        "/api/v1/ai/models",
        json={
            "name": "primary-pro",
            "provider_id": provider_id,
            "upstream_name": "gpt-primary",
            "input_price_per_1m": 10.0,
            "output_price_per_1m": 20.0,
            "fallback_models": ["backup-fast"],
        },
        headers=WRITE,
    )
    assert primary.status_code == 201
    primary_id = primary.json()["id"]

    # Reject self-fallback on update
    bad_update = client.put(
        f"/api/v1/ai/models/{primary_id}",
        json={
            "input_price_per_1m": 5.0,
            "output_price_per_1m": 15.0,
            "fallback_models": ["primary-pro"],
        },
        headers=WRITE,
    )
    assert bad_update.status_code == 422

    # Update pricing and fallback cleanly
    good_update = client.put(
        f"/api/v1/ai/models/{primary_id}",
        json={
            "input_price_per_1m": 4.0,
            "output_price_per_1m": 8.0,
            "fallback_models": ["backup-fast"],
        },
        headers=WRITE,
    )
    assert good_update.status_code == 200
    assert good_update.json()["input_price_per_1m"] == 4.0

    # Create key with tight daily token limit (3000) and daily USD budget ($0.01)
    issued = client.post(
        "/api/v1/ai/keys",
        json={
            "name": "Quota App",
            "daily_token_limit": 3000,
            "daily_budget_usd": 0.01,
        },
        headers=WRITE,
    )
    assert issued.status_code == 201
    key_id = issued.json()["id"]
    bearer = {"Authorization": f"Bearer {issued.json()['key']}"}

    for invalid in (b"NaN", b"1e999", b'"\\ud800"', b"[" * 10_000 + b"]" * 10_000):
        response = client.post(
            "/llm/v1/chat/completions",
            content=b'{"model":"primary-pro","messages":[' + invalid + b"]}",
            headers=bearer,
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_chat"

    # 1) Primary fails -> automatic fallback to backup-fast (1000 in + 500 out @ $1/$2 = $0.002)
    fake.fail_models.add("primary-pro")
    resp = client.post(
        "/llm/v1/chat/completions",
        json={
            "model": "primary-pro",
            "messages": [{"role": "user", "content": "hi"}],
        },
        headers=bearer,
    )
    assert resp.status_code == 200
    assert resp.headers["x-nexus-served-model"] == "backup-fast"
    assert resp.headers["x-nexus-fallback-used"] == "1"

    # 2) Streaming fallback also works (another 1500 tokens, total = 3000 -> hits daily_token_limit on next call)
    stream_resp = client.post(
        "/llm/v1/chat/completions",
        json={
            "model": "primary-pro",
            "messages": [{"role": "user", "content": "hi stream"}],
            "stream": True,
        },
        headers=bearer,
    )
    assert stream_resp.status_code == 200
    assert stream_resp.headers["x-nexus-served-model"] == "backup-fast"
    assert stream_resp.headers["x-nexus-fallback-used"] == "1"
    assert "hello" in stream_resp.text

    # 3) Next request exceeds daily_token_limit (3000 >= 3000) -> 429 ai_quota_exceeded
    quota_err = client.post(
        "/llm/v1/chat/completions",
        json={
            "model": "backup-fast",
            "messages": [{"role": "user", "content": "blocked"}],
        },
        headers=bearer,
    )
    assert quota_err.status_code == 429
    assert quota_err.json()["error"]["code"] == "ai_quota_exceeded"

    # 4) Raise token limit, tighten USD budget below $0.004 spent -> 402 ai_budget_exceeded
    upd_key = client.put(
        f"/api/v1/ai/keys/{key_id}",
        json={
            "name": "Quota App",
            "daily_token_limit": 50000,
            "daily_budget_usd": 0.003,
        },
        headers=WRITE,
    )
    assert upd_key.status_code == 200
    assert upd_key.json()["daily_tokens_used"] == 3000
    assert upd_key.json()["daily_cost_usd"] == pytest.approx(0.004, rel=1e-4)

    budget_err = client.post(
        "/llm/v1/chat/completions",
        json={
            "model": "backup-fast",
            "messages": [{"role": "user", "content": "budget blocked"}],
        },
        headers=bearer,
    )
    assert budget_err.status_code == 402
    assert budget_err.json()["error"]["code"] == "ai_budget_exceeded"

    # 5) Usage & trends endpoints report cost and fallback counts
    usage_rows = client.get("/api/v1/ai/usage").json()
    assert len(usage_rows) == 1
    assert usage_rows[0]["fallback_count"] == 2
    assert usage_rows[0]["estimated_cost_usd"] == pytest.approx(0.004, rel=1e-4)

    for window, expected_buckets in (("24h", 24), ("7d", 7), ("30d", 30)):
        trends = client.get(f"/api/v1/ai/usage/trends?window={window}")
        assert trends.status_code == 200
        data = trends.json()
        assert data["window"] == window
        assert len(data["buckets"]) == expected_buckets
        assert data["total_requests"] == 2
        assert data["total_fallbacks"] == 2
        assert data["total_input_tokens"] == 2000
        assert data["total_output_tokens"] == 1000
        assert data["total_cost_usd"] == pytest.approx(0.004, rel=1e-4)
        assert data["by_model"][0]["model"] == "backup-fast"
