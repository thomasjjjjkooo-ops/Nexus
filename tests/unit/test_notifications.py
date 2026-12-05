import hashlib
import hmac
import json

import pytest
from httpx2 import Client, MockTransport, Response

from nexus_server.adapters.notifications import (
    NotificationAdapter,
    NotificationPayload,
    is_target_allowed,
    normalize_channel_target,
)
from nexus_server.problem import ApiProblem


def test_normalize_and_allowlist_targets():
    assert (
        normalize_channel_target("webhook", "https://hooks.example.com/notify/")
        == "https://hooks.example.com/notify"
    )
    assert (
        normalize_channel_target("smtp", "SMTP.Example.COM:587")
        == "smtp.example.com:587"
    )

    with pytest.raises(ApiProblem) as bad_url:
        normalize_channel_target("webhook", "https://user:pass@hooks.example.com/a")
    assert bad_url.value.code == "invalid_alert_target"

    with pytest.raises(ApiProblem) as bad_smtp:
        normalize_channel_target("smtp", "smtp.example.com")
    assert bad_smtp.value.code == "invalid_alert_target"

    allowed = frozenset({"https://hooks.example.com/api", "https://api.telegram.org"})
    assert is_target_allowed(
        "webhook",
        "https://hooks.example.com/api",
        allowed_http_targets=allowed,
        allowed_smtp_hosts=frozenset(),
    )
    assert is_target_allowed(
        "webhook",
        "https://hooks.example.com/api/v1",
        allowed_http_targets=allowed,
        allowed_smtp_hosts=frozenset(),
    )
    assert not is_target_allowed(
        "webhook",
        "https://hooks.example.com/api-evil",
        allowed_http_targets=allowed,
        allowed_smtp_hosts=frozenset(),
    )
    assert is_target_allowed(
        "smtp",
        "smtp.example.com:587",
        allowed_http_targets=frozenset(),
        allowed_smtp_hosts=frozenset({"smtp.example.com:587"}),
    )


def test_webhook_hmac_bearer_telegram_and_redirect_blocked():
    received: list[tuple[str, dict[str, str], bytes]] = []

    def handler(request):
        received.append(
            (request.url.path, dict(request.headers.items()), request.content)
        )
        if request.url.path == "/redirect":
            return Response(302, headers={"Location": "http://hooks.local/other"})
        return Response(200)

    base = "http://hooks.local"
    with Client(transport=MockTransport(handler)) as client:
        adapter = NotificationAdapter(client, frozenset({base}))
        payload = NotificationPayload(
            event_type="service_down",
            severity="critical",
            subject="App down",
            summary="Probe failed 2 times.",
        )

        hmac_val = "hmac-fixture-value"
        bearer_val = "bearer-fixture-value"
        tg_val = "tg-fixture-value"
        chan_val = "chan-fixture-value"
        leak_val = "do-not-leak-me"

        adapter.send(
            kind="webhook",
            target=f"{base}/hook",
            config={"auth_mode": "hmac"},
            secret_value=hmac_val,
            payload=payload,
        )
        path, headers, raw = received[-1]
        assert path == "/hook"
        expected_sig = hmac.new(hmac_val.encode(), raw, hashlib.sha256).hexdigest()
        assert headers["x-nexus-signature"] == f"sha256={expected_sig}"
        parsed = json.loads(raw.decode())
        assert parsed["event_type"] == "service_down"

        adapter.send(
            kind="webhook",
            target=f"{base}/bearer",
            config={"auth_mode": "bearer"},
            secret_value=bearer_val,
            payload=payload,
        )
        _, headers, _ = received[-1]
        assert headers["authorization"] == f"Bearer {bearer_val}"

        adapter.send(
            kind="telegram",
            target=base,
            config={"chat_id": "123456"},
            secret_value=tg_val,
            payload=payload,
        )
        path, _, raw = received[-1]
        assert path == f"/bot{tg_val}/sendMessage"
        assert json.loads(raw.decode())["chat_id"] == "123456"

        for kind in ("discord", "feishu", "dingtalk", "bark"):
            adapter.send(
                kind=kind,
                target=f"{base}/{kind}",
                config={},
                secret_value=chan_val,
                payload=payload,
            )
        assert len(received) == 7

        with pytest.raises(ApiProblem) as redir:
            adapter.send(
                kind="webhook",
                target=f"{base}/redirect",
                config={},
                secret_value=leak_val,
                payload=payload,
            )
        assert redir.value.code == "alert_delivery_failed"
        assert leak_val not in redir.value.message

        with pytest.raises(ApiProblem) as denied:
            adapter.send(
                kind="webhook",
                target="http://outside.local/hook",
                config={},
                secret_value=None,
                payload=payload,
            )
        assert denied.value.code == "alert_target_not_allowed"
