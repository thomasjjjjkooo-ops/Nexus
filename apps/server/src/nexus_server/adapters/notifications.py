"""Outbound alert notification adapter with strict target allowlisting."""

import base64
import hashlib
import hmac
import json
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from time import time
from typing import Literal
from urllib.parse import quote_plus

from httpx2 import Client, HTTPError, Response
from pydantic import TypeAdapter, ValidationError

from nexus_server.network import WebURL, gateway_json
from nexus_server.network_policy import hostname
from nexus_server.problem import ApiProblem

ChannelKind = Literal[
    "webhook",
    "telegram",
    "discord",
    "feishu",
    "dingtalk",
    "bark",
    "smtp",
]
AlertSeverity = Literal["info", "warning", "critical"]

HTTP_CHANNEL_KINDS: frozenset[str] = frozenset(
    {"webhook", "telegram", "discord", "feishu", "dingtalk", "bark"}
)
_URL_ADAPTER = TypeAdapter(WebURL)
MAX_RECEIPT_BYTES = 256 * 1024


def _delivery_confirmed(kind: ChannelKind, response: Response) -> bool:
    # Generic webhooks and Discord can acknowledge with an empty 204 response.
    if kind in {"webhook", "discord"}:
        return True
    content = bytearray()
    for chunk in response.iter_bytes():
        if len(content) + len(chunk) > MAX_RECEIPT_BYTES:
            return False
        content.extend(chunk)
    try:
        result = gateway_json(content)
    except (ValueError, RecursionError):
        return False
    if not isinstance(result, dict):
        return False
    if kind == "telegram":
        return result.get("ok") is True
    if kind == "dingtalk":
        code = result.get("errcode")
    elif kind == "feishu":
        code = result.get("code", result.get("StatusCode"))
    else:
        code = result.get("code")
    return type(code) is int and code == (200 if kind == "bark" else 0)


@dataclass(frozen=True)
class NotificationPayload:
    event_type: str
    severity: AlertSeverity
    subject: str
    summary: str
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, object] = field(default_factory=dict)


def normalize_channel_target(kind: ChannelKind, raw_target: str) -> str:
    value = raw_target.strip()
    if kind == "smtp":
        host_part, sep, port_part = value.rpartition(":")
        if not sep or not host_part:
            raise ApiProblem(
                422,
                "invalid_alert_target",
                "SMTP target must use host:port format.",
            )
        try:
            norm_host = hostname(host_part)
            port = int(port_part)
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            raise ApiProblem(
                422,
                "invalid_alert_target",
                "SMTP target must use a valid host:port.",
            ) from None
        return f"{norm_host}:{port}"
    try:
        parsed = str(_URL_ADAPTER.validate_python(value)).rstrip("/")
    except ValidationError:
        raise ApiProblem(
            422,
            "invalid_alert_target",
            "Notification target must be an HTTP(S) URL without credentials, query strings, or fragments.",
        ) from None
    return parsed


def is_target_allowed(
    kind: ChannelKind,
    target: str,
    *,
    allowed_http_targets: frozenset[str],
    allowed_smtp_hosts: frozenset[str],
) -> bool:
    if kind == "smtp":
        return target in allowed_smtp_hosts
    normalized = target.rstrip("/")
    for allowed in allowed_http_targets:
        prefix = allowed.rstrip("/")
        if normalized == prefix or normalized.startswith(prefix + "/"):
            return True
    return False


def _format_text(payload: NotificationPayload) -> str:
    stamp = payload.occurred_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    return (
        f"[Nexus · {payload.severity.upper()}] {payload.subject}\n"
        f"{payload.summary}\n"
        f"Event: {payload.event_type} · {stamp}"
    )


class NotificationAdapter:
    def __init__(
        self,
        client: Client,
        allowed_http_targets: frozenset[str],
        allowed_smtp_hosts: frozenset[str] = frozenset(),
    ) -> None:
        self.client = client
        self.allowed_http_targets = allowed_http_targets
        self.allowed_smtp_hosts = allowed_smtp_hosts

    def verify_allowed(self, kind: ChannelKind, target: str) -> str:
        normalized = normalize_channel_target(kind, target)
        if not is_target_allowed(
            kind,
            normalized,
            allowed_http_targets=self.allowed_http_targets,
            allowed_smtp_hosts=self.allowed_smtp_hosts,
        ):
            raise ApiProblem(
                403,
                "alert_target_not_allowed",
                "The notification target is not in the configured allowlist.",
            )
        return normalized

    def send(
        self,
        *,
        kind: ChannelKind,
        target: str,
        config: dict[str, object],
        secret_value: str | None,
        payload: NotificationPayload,
    ) -> None:
        normalized = self.verify_allowed(kind, target)
        if kind == "smtp":
            self._send_smtp(normalized, config, secret_value, payload)
            return
        self._send_http(kind, normalized, config, secret_value, payload)

    def _send_http(
        self,
        kind: ChannelKind,
        target: str,
        config: dict[str, object],
        secret_value: str | None,
        payload: NotificationPayload,
    ) -> None:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        url = target
        text = _format_text(payload)
        if kind == "webhook":
            body: dict[str, object] = {
                "source": "nexus",
                "event_type": payload.event_type,
                "severity": payload.severity,
                "subject": payload.subject,
                "summary": payload.summary,
                "occurred_at": payload.occurred_at.isoformat(),
                "metadata": payload.metadata,
            }
            raw_body = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
            if secret_value:
                auth_mode = str(config.get("auth_mode") or "hmac")
                if auth_mode == "bearer":
                    headers["Authorization"] = f"Bearer {secret_value}"
                else:
                    sig = hmac.new(
                        secret_value.encode(), raw_body, hashlib.sha256
                    ).hexdigest()
                    headers["X-Nexus-Signature"] = f"sha256={sig}"
            self._post(kind, url, content=raw_body, headers=headers)
            return

        if kind == "telegram":
            chat_id = str(config.get("chat_id") or "").strip()
            if not chat_id or not secret_value:
                raise ApiProblem(
                    422,
                    "alert_channel_misconfigured",
                    "Telegram channels require chat_id and an encrypted bot token.",
                )
            url = f"{target}/bot{secret_value}/sendMessage"
            body = {"chat_id": chat_id, "text": text}
            raw_thread = config.get("message_thread_id")
            if raw_thread is not None and str(raw_thread).strip():
                try:
                    body["message_thread_id"] = int(str(raw_thread).strip())
                except ValueError:
                    raise ApiProblem(
                        422,
                        "alert_channel_misconfigured",
                        "Telegram message_thread_id must be an integer.",
                    ) from None
        elif kind == "discord":
            color = {"critical": 0xE11D48, "warning": 0xD97706, "info": 0x059669}[
                payload.severity
            ]
            body = {
                "content": f"**{payload.subject}**",
                "embeds": [
                    {
                        "title": payload.subject,
                        "description": payload.summary,
                        "color": color,
                        "timestamp": payload.occurred_at.isoformat(),
                    }
                ],
            }
            username = str(config.get("username") or "").strip()
            if username:
                body["username"] = username
        elif kind == "feishu":
            body = {"msg_type": "text", "content": {"text": text}}
            if secret_value:
                ts = str(int(time()))
                string_to_sign = f"{ts}\n{secret_value}".encode()
                digest = hmac.new(string_to_sign, b"", hashlib.sha256).digest()
                body["timestamp"] = ts
                body["sign"] = base64.b64encode(digest).decode()
        elif kind == "dingtalk":
            body = {"msgtype": "text", "text": {"content": text}}
            query_parts: list[str] = []
            access_token = str(config.get("access_token") or "").strip()
            if access_token:
                query_parts.append(f"access_token={quote_plus(access_token)}")
            if secret_value:
                ts_ms = str(int(time() * 1000))
                sign_raw = f"{ts_ms}\n{secret_value}".encode()
                sign_b64 = base64.b64encode(
                    hmac.new(secret_value.encode(), sign_raw, hashlib.sha256).digest()
                ).decode()
                query_parts.append(f"timestamp={ts_ms}")
                query_parts.append(f"sign={quote_plus(sign_b64)}")
            if query_parts:
                url = f"{target}?{'&'.join(query_parts)}"
        elif kind == "bark":
            body = {
                "title": payload.subject,
                "body": payload.summary,
                "group": str(config.get("group") or "Nexus"),
            }
            level = str(config.get("level") or "").strip()
            if level in ("active", "timeSensitive", "passive", "critical"):
                body["level"] = level
            if secret_value:
                body["device_key"] = secret_value
        else:
            raise ApiProblem(
                422, "invalid_alert_channel", "Unsupported notification channel kind."
            )

        raw_body = json.dumps(body, separators=(",", ":")).encode()
        self._post(kind, url, content=raw_body, headers=headers)

    def _post(
        self, kind: ChannelKind, url: str, *, content: bytes, headers: dict[str, str]
    ) -> None:
        try:
            with self.client.stream(
                "POST", url, content=content, headers=headers, follow_redirects=False
            ) as response:
                if not response.is_success:
                    raise ApiProblem(
                        502,
                        "alert_delivery_failed",
                        f"Notification endpoint returned HTTP {response.status_code}.",
                    )
                if not _delivery_confirmed(kind, response):
                    raise ApiProblem(
                        502,
                        "alert_delivery_failed",
                        "The notification service did not confirm delivery.",
                    )
        except (HTTPError, ValueError):
            raise ApiProblem(
                502,
                "alert_delivery_failed",
                "Could not reach the notification endpoint.",
            ) from None

    def _send_smtp(
        self,
        target: str,
        config: dict[str, object],
        secret_value: str | None,
        payload: NotificationPayload,
    ) -> None:
        host, _, port_raw = target.rpartition(":")
        port = int(port_raw)
        from_addr = str(config.get("from_addr") or "").strip()
        to_raw = config.get("to_addrs")
        if isinstance(to_raw, str):
            recipients = [item.strip() for item in to_raw.split(",") if item.strip()]
        elif isinstance(to_raw, list):
            recipients = [str(item).strip() for item in to_raw if str(item).strip()]
        else:
            recipients = []
        if not from_addr or not recipients:
            raise ApiProblem(
                422,
                "alert_channel_misconfigured",
                "SMTP channels require from_addr and at least one recipient.",
            )
        if any(
            "\r" in address or "\n" in address for address in [from_addr, *recipients]
        ):
            raise ApiProblem(
                422, "alert_channel_misconfigured", "Invalid email address."
            )
        use_ssl = bool(config.get("use_ssl", port == 465))
        use_starttls = bool(config.get("use_starttls", not use_ssl))
        username = str(config.get("username") or "").strip()
        try:
            message = EmailMessage()
            subject = " ".join(payload.subject.splitlines())
            message["Subject"] = f"[Nexus · {payload.severity.upper()}] {subject}"
            message["From"] = from_addr
            message["To"] = ", ".join(recipients)
            message.set_content(_format_text(payload))
            connection = (
                smtplib.SMTP_SSL(
                    host, port, timeout=8, context=ssl.create_default_context()
                )
                if use_ssl
                else smtplib.SMTP(host, port, timeout=8)
            )
            with connection as client:
                if not use_ssl and use_starttls:
                    client.starttls(context=ssl.create_default_context())
                if username and secret_value:
                    client.login(username, secret_value)
                if client.send_message(message):
                    raise ApiProblem(
                        502,
                        "alert_delivery_failed",
                        "The SMTP server rejected some recipients.",
                    )
        except (OSError, ValueError, smtplib.SMTPException):
            raise ApiProblem(
                502,
                "alert_delivery_failed",
                "SMTP notification delivery failed.",
            ) from None
