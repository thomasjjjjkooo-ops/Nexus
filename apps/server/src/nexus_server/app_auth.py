"""Nexus Universal App Login Portal (/__nexus_auth/*) and management API (/api/v1/app-auth/*).

Provides a zero-dependency, strict-CSP, bilingual (EN / 简体中文) universal login page and
forward-auth verification endpoint for applications without native authentication
(such as ComfyUI, Qdrant, SearXNG, Kokoro TTS, and custom web apps).
"""

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
from contextlib import suppress
from datetime import UTC, datetime
from time import time
from typing import Annotated, Literal
from urllib.parse import parse_qs, quote, urlencode
from uuid import UUID, uuid4

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_server.access import ROLE_CAPABILITIES, ROLES, RoleName
from nexus_server.admin import PASSWORD_HASHER
from nexus_server.applications import audit_event
from nexus_server.auth import (
    AUTH_ERRORS,
    TOKEN,
    Admin,
    Observe,
    SignedIn,
    require_write_header,
    token_digest,
)
from nexus_server.db import AppAuthApp, AppAuthSession, AuditEvent, User, UserMfa
from nexus_server.network_policy import Label, hostname
from nexus_server.problem import ApiProblem, ErrorResponse
from nexus_server.totp import hash_recovery_code, verify_totp

PORTAL_PREFIX = "/__nexus_auth"
PORTAL_COOKIE = "nexus_portal_session"
CSRF_COOKIE = "nexus_portal_csrf"
DEFAULT_TTL = 8 * 60 * 60
MIN_TTL = 5 * 60
MAX_TTL = 7 * 24 * 60 * 60
MFA_CHALLENGE_TTL = 5 * 60
MAX_FORM_BYTES = 8192

HOST_PATTERN = re.compile(r"^[a-z0-9.\[\]-]{1,253}(?::[0-9]{1,5})?$")
SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,47}$")

PORTAL_CSP = (
    "default-src 'none'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "form-action 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)
PORTAL_SECURITY_HEADERS = {
    "Content-Security-Policy": PORTAL_CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

WRITE = [Depends(require_write_header)]
portal_router = APIRouter(prefix=PORTAL_PREFIX, include_in_schema=False)
admin_router = APIRouter(
    prefix="/api/v1/app-auth",
    responses=AUTH_ERRORS
    | {
        404: {"model": ErrorResponse, "description": "Resource not found"},
        409: {"model": ErrorResponse, "description": "Conflict"},
    },
)

PORTAL_CSS = """\
:root {
  color-scheme: light dark;
  --bg: #f4f6fb;
  --card: #ffffff;
  --border: #d9e1ee;
  --text: #0f172a;
  --muted: #52607a;
  --accent: #2563eb;
  --accent-hover: #1d4ed8;
  --accent-soft: rgba(37, 99, 235, 0.12);
  --danger-bg: #fef2f2;
  --danger-border: #fecaca;
  --danger-text: #b91c1c;
  --ok-bg: #ecfdf5;
  --ok-border: #a7f3d0;
  --ok-text: #047857;
  --input-bg: #ffffff;
  --shadow: 0 18px 45px rgba(15, 23, 42, 0.08);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0b111c;
    --card: #121b2b;
    --border: #22304a;
    --text: #e8eef9;
    --muted: #93a4c2;
    --accent: #3b82f6;
    --accent-hover: #60a5fa;
    --accent-soft: rgba(59, 130, 246, 0.16);
    --danger-bg: rgba(185, 28, 28, 0.18);
    --danger-border: rgba(248, 113, 113, 0.4);
    --danger-text: #fca5a5;
    --ok-bg: rgba(4, 120, 87, 0.18);
    --ok-border: rgba(52, 211, 153, 0.35);
    --ok-text: #6ee7b7;
    --input-bg: #0e1523;
    --shadow: 0 22px 54px rgba(0, 0, 0, 0.45);
  }
}
* { box-sizing: border-box; }
html, body {
  margin: 0;
  min-height: 100%;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans SC",
    "PingFang SC", "Microsoft YaHei", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}
main {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 1.5rem;
}
.card {
  width: 100%;
  max-width: 420px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 1.75rem;
  box-shadow: var(--shadow);
}
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  margin-bottom: 1.25rem;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 0.55rem;
  font-weight: 700;
  font-size: 0.95rem;
  letter-spacing: 0.02em;
}
.brand-mark {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: var(--accent);
  color: #ffffff;
  display: grid;
  place-items: center;
  font-weight: 800;
  font-size: 0.9rem;
}
.lang-switch {
  display: inline-flex;
  gap: 0.35rem;
  font-size: 0.8rem;
}
.lang-switch a {
  color: var(--muted);
  text-decoration: none;
  padding: 0.2rem 0.45rem;
  border-radius: 6px;
  border: 1px solid transparent;
}
.lang-switch a.active {
  color: var(--accent);
  border-color: var(--border);
  background: var(--accent-soft);
  font-weight: 600;
}
.app-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.25rem 0.65rem;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 0.8rem;
  font-weight: 600;
  margin-bottom: 0.6rem;
}
h1 {
  margin: 0 0 0.35rem;
  font-size: 1.4rem;
  line-height: 1.25;
}
.subtitle {
  margin: 0 0 1.25rem;
  color: var(--muted);
  font-size: 0.9rem;
}
.banner {
  border-radius: 10px;
  padding: 0.7rem 0.85rem;
  font-size: 0.88rem;
  margin-bottom: 1rem;
  border: 1px solid var(--border);
}
.banner.error {
  background: var(--danger-bg);
  border-color: var(--danger-border);
  color: var(--danger-text);
}
.banner.ok {
  background: var(--ok-bg);
  border-color: var(--ok-border);
  color: var(--ok-text);
}
form {
  display: grid;
  gap: 0.95rem;
}
label {
  display: grid;
  gap: 0.35rem;
  font-size: 0.88rem;
  font-weight: 600;
}
input[type="text"],
input[type="password"] {
  width: 100%;
  padding: 0.65rem 0.8rem;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--input-bg);
  color: var(--text);
  font-size: 0.95rem;
}
input:focus {
  outline: 2px solid var(--accent);
  outline-offset: 1px;
  border-color: var(--accent);
}
.actions {
  display: grid;
  gap: 0.6rem;
  margin-top: 0.25rem;
}
.btn {
  display: inline-flex;
  justify-content: center;
  align-items: center;
  width: 100%;
  padding: 0.7rem 1rem;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text);
  font-size: 0.95rem;
  font-weight: 600;
  text-decoration: none;
  cursor: pointer;
}
.btn.primary {
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}
.btn.primary:hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.btn:hover {
  border-color: var(--accent);
}
.meta {
  margin-top: 1.25rem;
  padding-top: 0.95rem;
  border-top: 1px solid var(--border);
  font-size: 0.78rem;
  color: var(--muted);
  display: flex;
  justify-content: space-between;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.identity-box {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0.85rem 1rem;
  margin-bottom: 1rem;
  background: var(--input-bg);
  display: grid;
  gap: 0.2rem;
}
.identity-box strong { font-size: 1rem; }
.identity-box small { color: var(--muted); font-size: 0.84rem; }
"""

COPY: dict[str, dict[str, str]] = {
    "en": {
        "page_title": "Nexus Sign In",
        "protected_by": "Protected by Nexus",
        "default_app": "Protected Application",
        "sign_in_to": "Sign in to {app}",
        "subtitle": "Authenticate with your Nexus account to access this application.",
        "username": "Username",
        "password": "Password",
        "mfa_code": "Authenticator or recovery code",
        "mfa_hint": "Two-factor authentication is enabled for {username}. Enter your 6-digit code or a single-use recovery code.",
        "submit": "Sign in",
        "verify_mfa": "Verify and continue",
        "back_to_login": "Use a different account",
        "signed_in_title": "Signed in",
        "signed_in_as": "Signed in as {username}",
        "role_label": "Role: {role}",
        "continue_app": "Continue to {app}",
        "sign_out": "Sign out",
        "sign_out_title": "Sign out of {app}",
        "sign_out_hint": "This ends your Nexus application session on this host.",
        "logged_out": "You have been signed out.",
        "signed_in_ok": "Authentication succeeded. Your Nexus application session is active.",
        "denied_title": "Access denied",
        "denied_body": "Your Nexus account ({username}, role: {role}) is not permitted to access {app}.",
        "disabled_body": "Nexus universal login protection for {app} is currently disabled by an administrator.",
        "err_csrf": "Your login form expired. Please try again.",
        "err_credentials": "Incorrect username or password.",
        "err_rate_limited": "Too many sign-in attempts. Please wait a moment and retry.",
        "err_not_initialized": "Nexus administrator account has not been initialized yet.",
        "err_mfa_invalid": "The verification code is invalid or expired.",
        "err_mfa_expired": "Your verification session expired. Please sign in again.",
        "err_role_denied": "Your Nexus role is not allowed to access this application.",
        "err_app_disabled": "Access to this application is currently disabled in Nexus.",
        "footer_note": "Nexus Universal App Login Portal",
    },
    "zh-CN": {
        "page_title": "Nexus 通用登录",
        "protected_by": "由 Nexus 保护",
        "default_app": "受保护应用",
        "sign_in_to": "登录 {app}",
        "subtitle": "请使用您的 Nexus 账户验证身份后继续访问该应用。",
        "username": "用户名",
        "password": "密码",
        "mfa_code": "动态验证码或一次性恢复码",
        "mfa_hint": "账户 {username} 已开启双因素认证，请输入 6 位动态验证码或一次性恢复码。",
        "submit": "登录",
        "verify_mfa": "验证并继续",
        "back_to_login": "切换其他账户",
        "signed_in_title": "已登录",
        "signed_in_as": "当前已登录：{username}",
        "role_label": "角色：{role}",
        "continue_app": "继续访问 {app}",
        "sign_out": "退出登录",
        "sign_out_title": "退出 {app}",
        "sign_out_hint": "退出后将清除当前域名下的 Nexus 应用会话，再次访问需重新登录。",
        "logged_out": "已安全退出登录。",
        "signed_in_ok": "身份验证成功，当前应用会话已生效。",
        "denied_title": "访问受限",
        "denied_body": "您的 Nexus 账户（{username}，角色：{role}）没有权限访问 {app}。",
        "disabled_body": "管理员已暂停 {app} 的 Nexus 登录放行。",
        "err_csrf": "登录表单已过期，请刷新后重试。",
        "err_credentials": "用户名或密码不正确。",
        "err_rate_limited": "登录尝试过于频繁，请稍后再试。",
        "err_not_initialized": "Nexus 管理员账户尚未初始化。",
        "err_mfa_invalid": "验证码无效或已过期，请重试。",
        "err_mfa_expired": "二次验证已超时，请重新输入用户名和密码。",
        "err_role_denied": "您的 Nexus 角色无权访问该应用。",
        "err_app_disabled": "管理员已停用该应用的登录访问。",
        "footer_note": "Nexus 通用应用登录网关",
    },
}


# ---------- Helpers ----------


def _session_public_id(token_hash: str) -> str:
    return hashlib.sha256(f"aps:{token_hash}".encode()).hexdigest()[:16]


def _dt(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, UTC) if ts is not None else None


def normalize_slug(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().lower()
    if SLUG_PATTERN.fullmatch(cleaned):
        return cleaned
    return None


def parse_roles_param(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    result: list[str] = []
    for part in raw.split(","):
        role = part.strip().lower()
        if role in ROLES and role not in result:
            result.append(role)
    return tuple(result)


def sanitize_next_path(raw: str | None) -> str:
    if not raw:
        return "/"
    value = raw.strip()
    if (
        len(value) > 2048
        or not value.startswith("/")
        or value.startswith("//")
        or value.startswith("/\\")
        or "\\" in value
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        return "/"
    if value == PORTAL_PREFIX or value.startswith(PORTAL_PREFIX + "/"):
        return "/"
    return value


def extract_forwarded_host(request: Request) -> str | None:
    raw = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    first = raw.split(",", 1)[0].strip().lower()
    if first and HOST_PATTERN.fullmatch(first):
        return first
    return None


def is_https_request(request: Request) -> bool:
    if request.app.state.settings.secure_cookies:
        return True
    proto = (
        request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    )
    if proto == "https":
        return True
    return request.url.scheme == "https"


def detect_lang(request: Request, explicit: str | None = None) -> str:
    if explicit in COPY:
        return explicit
    accept = request.headers.get("accept-language", "").lower()
    if "zh" in accept:
        return "zh-CN"
    return "en"


def is_browser_navigation(request: Request) -> bool:
    upgrade = request.headers.get("upgrade", "").lower()
    if upgrade == "websocket":
        return False
    method = request.headers.get("x-forwarded-method", request.method).strip().upper()
    if method not in ("GET", "HEAD"):
        return False
    if request.headers.get("x-requested-with", "").lower() == "xmlhttprequest":
        return False
    sec_mode = request.headers.get("sec-fetch-mode", "").lower()
    if sec_mode in ("cors", "websocket", "no-cors"):
        return False
    accept = request.headers.get("accept", "").lower()
    return "text/html" in accept or "application/xhtml+xml" in accept


def _sign_mfa_challenge(
    key: bytes, *, user_id: int, csrf_token: str, app_slug: str | None, host: str | None
) -> str:
    payload = {
        "u": user_id,
        "c": hashlib.sha256(csrf_token.encode()).hexdigest()[:16],
        "a": app_slug or "",
        "h": host or "",
        "e": int(time()) + MFA_CHALLENGE_TTL,
    }
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode()
    sig = hmac.new(key, raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify_mfa_challenge(
    key: bytes,
    token: str,
    *,
    csrf_token: str,
    app_slug: str | None,
    host: str | None,
    now: int,
) -> int | None:
    if "." not in token or len(token) > 1024:
        return None
    raw, sig = token.rsplit(".", 1)
    expected = hmac.new(key, raw.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = raw + "=" * (-len(raw) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    expected_csrf = hashlib.sha256(csrf_token.encode()).hexdigest()[:16]
    if (
        not isinstance(payload.get("u"), int)
        or not isinstance(payload.get("e"), int)
        or payload["e"] <= now
        or not hmac.compare_digest(str(payload.get("c", "")), expected_csrf)
        or payload.get("a", "") != (app_slug or "")
        or payload.get("h", "") != (host or "")
    ):
        return None
    return payload["u"]


async def _parse_form(request: Request) -> dict[str, str]:
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        raise ApiProblem(413, "payload_too_large", "Form payload exceeds limit.")
    try:
        decoded = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ApiProblem(400, "invalid_request", "Invalid form encoding.") from error
    parsed = parse_qs(decoded, keep_blank_values=True, max_num_fields=32)
    return {key: values[0] if values else "" for key, values in parsed.items()}


def _resolve_app_context(
    request: Request, database: Session, app_slug: str | None, lang: str
) -> tuple[AppAuthApp | None, str, str | None]:
    record = (
        database.scalar(select(AppAuthApp).where(AppAuthApp.slug == app_slug))
        if app_slug
        else None
    )
    if record is not None:
        return record, record.name, record.description
    if app_slug:
        network_manager = getattr(request.app.state, "network", None)
        if network_manager is not None and app_slug in network_manager.settings.targets:
            return None, network_manager.settings.targets[app_slug].name, None
        return None, app_slug, None
    return None, COPY[lang]["default_app"], None


def _check_policy_access(
    user_role: str,
    app_record: AppAuthApp | None,
    query_roles: tuple[str, ...],
) -> tuple[bool, str | None]:
    if app_record is not None:
        if not app_record.enabled:
            return False, "app_auth_disabled"
        if app_record.allowed_roles and user_role not in app_record.allowed_roles:
            return False, "permission_denied"
    if query_roles and user_role not in query_roles:
        return False, "permission_denied"
    return True, None


def _lookup_portal_session(
    request: Request, database: Session, now: int
) -> tuple[AppAuthSession, User] | None:
    token = request.cookies.get(PORTAL_COOKIE, "")
    if not TOKEN.fullmatch(token):
        return None
    digest = token_digest(token)
    row = database.execute(
        select(AppAuthSession, User)
        .join(User, AppAuthSession.user_id == User.id)
        .where(
            AppAuthSession.token_hash == digest,
            AppAuthSession.expires_at > now,
            User.disabled.is_(False),
        )
    ).first()
    if row is None:
        return None
    session_row, user = row
    if user.role not in ROLE_CAPABILITIES:
        return None
    req_host = extract_forwarded_host(request)
    if session_row.host and req_host and session_row.host != req_host:
        return None
    return session_row, user


def _portal_url(
    endpoint: str,
    *,
    app_slug: str | None = None,
    next_path: str | None = None,
    roles: str | None = None,
    lang: str | None = None,
    extra: dict[str, str] | None = None,
) -> str:
    params: dict[str, str] = {}
    if app_slug:
        params["app"] = app_slug
    if next_path:
        params["next"] = next_path
    if roles:
        params["roles"] = roles
    if lang:
        params["lang"] = lang
    if extra:
        params.update({k: v for k, v in extra.items() if v})
    query = urlencode(params)
    return f"{PORTAL_PREFIX}/{endpoint}" + (f"?{query}" if query else "")


def _render_shell(
    *,
    lang: str,
    title: str,
    app_name: str,
    body_html: str,
    switch_en_url: str,
    switch_zh_url: str,
) -> str:
    c = COPY[lang]
    en_cls = ' class="active"' if lang == "en" else ""
    zh_cls = ' class="active"' if lang == "zh-CN" else ""
    return (
        f'<!DOCTYPE html><html lang="{html.escape(lang, quote=True)}"><head>'
        f'<meta charset="utf-8" />'
        f'<meta name="viewport" content="width=device-width, initial-scale=1" />'
        f"<title>{html.escape(title)} · Nexus</title>"
        f'<link rel="stylesheet" href="{PORTAL_PREFIX}/styles.css" />'
        f'</head><body><main><section class="card" aria-labelledby="portal-title">'
        f'<div class="topbar">'
        f'<span class="brand"><span class="brand-mark" aria-hidden="true">N</span>Nexus</span>'
        f'<nav class="lang-switch" aria-label="Language">'
        f'<a href="{html.escape(switch_en_url, quote=True)}"{en_cls}>EN</a>'
        f'<a href="{html.escape(switch_zh_url, quote=True)}"{zh_cls}>简体中文</a>'
        f"</nav></div>"
        f'<div class="app-pill">{html.escape(c["protected_by"])} · {html.escape(app_name)}</div>'
        f"{body_html}"
        f'<div class="meta"><span>{html.escape(c["footer_note"])}</span>'
        f"<span>{html.escape(app_name)}</span></div>"
        f"</section></main></body></html>"
    )


def _html_response(content: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        content=content, status_code=status_code, headers=PORTAL_SECURITY_HEADERS
    )


def _issue_csrf(response: Response, request: Request) -> str:
    csrf = secrets.token_urlsafe(32)
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=3600,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path=PORTAL_PREFIX,
    )
    return csrf


# ---------- Reverse-Proxy Config Snippet Generator ----------


def render_proxy_snippets(
    *,
    slug: str,
    host: str | None,
    allowed_roles: list[str],
    upstream_api: str = "http://api:8000",
    upstream_app: str = "http://comfyui:8188",
) -> dict[str, str]:
    domain = host or f"{slug}.nexus.local"
    roles_q = f"&roles={','.join(allowed_roles)}" if allowed_roles else ""
    verify_uri = f"{PORTAL_PREFIX}/verify?app={quote(slug, safe='')}{roles_q}"
    nginx_verify = f"{verify_uri}&mode=status"
    caddy = (
        f"https://{domain} {{\n"
        f"\ttls internal\n"
        f"\troute {{\n"
        f"\t\thandle {PORTAL_PREFIX}/* {{\n"
        f"\t\t\treverse_proxy {upstream_api} {{\n"
        f"\t\t\t\theader_up Host api\n"
        f"\t\t\t\theader_up X-Forwarded-Host {{http.request.host}}\n"
        f"\t\t\t\theader_up X-Forwarded-Proto {{http.request.scheme}}\n"
        f"\t\t\t}}\n"
        f"\t\t}}\n"
        f"\t\thandle {{\n"
        f"\t\t\trequest_header -X-Nexus-User\n"
        f"\t\t\trequest_header -X-Nexus-Role\n"
        f"\t\t\tforward_auth {upstream_api} {{\n"
        f"\t\t\t\turi {verify_uri}\n"
        f"\t\t\t\theader_up Host api\n"
        f"\t\t\t\theader_up -Connection\n"
        f"\t\t\t\theader_up -Upgrade\n"
        f"\t\t\t\tcopy_headers X-Nexus-User X-Nexus-Role\n"
        f"\t\t\t}}\n"
        f"\t\t\treverse_proxy {upstream_app}\n"
        f"\t\t}}\n"
        f"\t}}\n"
        f"}}\n"
    )
    nginx = (
        f"server {{\n"
        f"    listen 443 ssl;\n"
        f"    server_name {domain};\n\n"
        f"    location = {PORTAL_PREFIX}/verify {{\n"
        f"        internal;\n"
        f"        proxy_pass {upstream_api}{nginx_verify};\n"
        f"        proxy_pass_request_body off;\n"
        f'        proxy_set_header Content-Length "";\n'
        f"        proxy_set_header Host api;\n"
        f"        proxy_set_header X-Forwarded-Host $http_host;\n"
        f"        proxy_set_header X-Forwarded-Proto $scheme;\n"
        f"        proxy_set_header X-Forwarded-Uri $request_uri;\n"
        f"        proxy_set_header X-Forwarded-Method $request_method;\n"
        f"    }}\n\n"
        f"    location {PORTAL_PREFIX}/ {{\n"
        f"        proxy_pass {upstream_api};\n"
        f"        proxy_set_header Host api;\n"
        f"        proxy_set_header X-Forwarded-Host $http_host;\n"
        f"        proxy_set_header X-Forwarded-Proto $scheme;\n"
        f"    }}\n\n"
        f"    location @nexus_login {{\n"
        f"        return 302 {PORTAL_PREFIX}/login?app={quote(slug, safe='')}&next=$request_uri;\n"
        f"    }}\n\n"
        f"    location / {{\n"
        f"        auth_request {PORTAL_PREFIX}/verify;\n"
        f"        error_page 401 = @nexus_login;\n"
        f"        auth_request_set $nexus_user $upstream_http_x_nexus_user;\n"
        f"        auth_request_set $nexus_role $upstream_http_x_nexus_role;\n"
        f"        proxy_set_header X-Nexus-User $nexus_user;\n"
        f"        proxy_set_header X-Nexus-Role $nexus_role;\n"
        f"        proxy_http_version 1.1;\n"
        f"        proxy_set_header Upgrade $http_upgrade;\n"
        f'        proxy_set_header Connection "upgrade";\n'
        f"        proxy_pass {upstream_app};\n"
        f"    }}\n"
        f"}}\n"
    )
    traefik = (
        f"http:\n"
        f"  middlewares:\n"
        f"    nexus-auth-{slug}:\n"
        f"      forwardAuth:\n"
        f'        address: "{upstream_api}{verify_uri}"\n'
        f"        trustForwardHeader: true\n"
        f"        authResponseHeaders:\n"
        f'          - "X-Nexus-User"\n'
        f'          - "X-Nexus-Role"\n'
        f"  routers:\n"
        f"    {slug}-portal:\n"
        f'      rule: "Host(`{domain}`) && PathPrefix(`{PORTAL_PREFIX}`)"\n'
        f"      service: nexus-api\n"
        f"      priority: 100\n"
        f"    {slug}-app:\n"
        f'      rule: "Host(`{domain}`)"\n'
        f"      middlewares:\n"
        f"        - nexus-auth-{slug}\n"
        f"      service: {slug}-upstream\n"
    )
    return {"caddy": caddy, "nginx": nginx, "traefik": traefik}


# ---------- Public Portal Endpoints (/__nexus_auth/*) ----------


@portal_router.get("/styles.css")
def portal_styles() -> Response:
    return Response(
        content=PORTAL_CSS,
        media_type="text/css; charset=utf-8",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@portal_router.get("/verify")
def portal_verify(
    request: Request,
    app: str | None = None,
    roles: str | None = None,
    mode: Literal["auto", "redirect", "status"] = "auto",
) -> Response:
    app_slug = normalize_slug(app)
    query_roles = parse_roles_param(roles)
    now = int(time())
    engine = request.app.state.engine
    with Session(engine) as database:
        found = _lookup_portal_session(request, database, now)
        app_record, app_name, _ = _resolve_app_context(
            request, database, app_slug, detect_lang(request)
        )
        if found is None:
            want_redirect = mode == "redirect" or (
                mode == "auto" and is_browser_navigation(request)
            )
            if want_redirect:
                next_raw = request.headers.get("x-forwarded-uri", "/")
                next_path = sanitize_next_path(next_raw)
                location = _portal_url(
                    "login",
                    app_slug=app_slug,
                    next_path=next_path,
                    roles=",".join(query_roles) if query_roles else None,
                )
                return RedirectResponse(
                    location, status_code=302, headers={"Cache-Control": "no-store"}
                )
            return JSONResponse(
                status_code=401,
                content={
                    "error": {
                        "code": "authentication_required",
                        "message": "Sign in through Nexus.",
                    }
                },
                headers={"Cache-Control": "no-store"},
            )

        session_row, user = found
        allowed, reason = _check_policy_access(user.role, app_record, query_roles)
        if not allowed:
            database.add(
                AuditEvent(
                    at=now,
                    actor=user.username,
                    action="portal.access",
                    subject=app_slug or session_row.host,
                    outcome="denied",
                )
            )
            database.commit()
            if mode != "status" and is_browser_navigation(request):
                lang = detect_lang(request)
                c = COPY[lang]
                msg = (
                    c["disabled_body"].format(app=app_name)
                    if reason == "app_auth_disabled"
                    else c["denied_body"].format(
                        username=user.username, role=user.role, app=app_name
                    )
                )
                logout_url = _portal_url("logout", app_slug=app_slug, lang=lang)
                body = (
                    f'<h1 id="portal-title">{html.escape(c["denied_title"])}</h1>'
                    f'<p class="banner error" role="alert">{html.escape(msg)}</p>'
                    f'<div class="actions">'
                    f'<a class="btn primary" href="{html.escape(logout_url, quote=True)}">'
                    f"{html.escape(c['sign_out'])}</a></div>"
                )
                return _html_response(
                    _render_shell(
                        lang=lang,
                        title=c["denied_title"],
                        app_name=app_name,
                        body_html=body,
                        switch_en_url=_portal_url(
                            "login", app_slug=app_slug, lang="en"
                        ),
                        switch_zh_url=_portal_url(
                            "login", app_slug=app_slug, lang="zh-CN"
                        ),
                    ),
                    status_code=403,
                )
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": reason or "permission_denied",
                        "message": "Your Nexus account cannot access this application.",
                    }
                },
                headers={"Cache-Control": "no-store"},
            )

        if now - session_row.last_seen_at >= 60:
            with suppress(SQLAlchemyError):
                database.execute(
                    update(AppAuthSession)
                    .where(AppAuthSession.token_hash == session_row.token_hash)
                    .values(last_seen_at=now)
                )
                database.commit()

        return Response(
            status_code=200,
            headers={
                "X-Nexus-User": user.username,
                "X-Nexus-Role": user.role,
                "Cache-Control": "no-store",
            },
        )


def _render_login_page(
    request: Request,
    *,
    lang: str,
    app_slug: str | None,
    app_name: str,
    app_description: str | None,
    next_path: str,
    roles_param: str | None,
    csrf_token: str,
    error_key: str | None = None,
    notice_key: str | None = None,
    username_value: str = "",
    mfa_token: str | None = None,
    mfa_username: str | None = None,
    signed_in_user: User | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    c = COPY[lang]
    switch_en = _portal_url(
        "login",
        app_slug=app_slug,
        next_path=next_path,
        roles=roles_param,
        lang="en",
    )
    switch_zh = _portal_url(
        "login",
        app_slug=app_slug,
        next_path=next_path,
        roles=roles_param,
        lang="zh-CN",
    )
    banner_html = ""
    if error_key and error_key in c:
        banner_html += (
            f'<p class="banner error" role="alert">{html.escape(c[error_key])}</p>'
        )
    if notice_key and notice_key in c:
        banner_html += (
            f'<p class="banner ok" role="status">{html.escape(c[notice_key])}</p>'
        )

    hidden_fields = (
        f'<input type="hidden" name="csrf_token" value="{html.escape(csrf_token, quote=True)}" />'
        f'<input type="hidden" name="app" value="{html.escape(app_slug or "", quote=True)}" />'
        f'<input type="hidden" name="next" value="{html.escape(next_path, quote=True)}" />'
        f'<input type="hidden" name="roles" value="{html.escape(roles_param or "", quote=True)}" />'
        f'<input type="hidden" name="lang" value="{html.escape(lang, quote=True)}" />'
    )

    if signed_in_user is not None and not mfa_token:
        continue_href = next_path or "/"
        body = (
            f'<h1 id="portal-title">{html.escape(c["signed_in_title"])}</h1>'
            f"{banner_html}"
            f'<div class="identity-box">'
            f"<strong>{html.escape(c['signed_in_as'].format(username=signed_in_user.username))}</strong>"
            f"<small>{html.escape(c['role_label'].format(role=signed_in_user.role))}</small>"
            f"</div>"
            f'<div class="actions">'
            f'<a class="btn primary" href="{html.escape(continue_href, quote=True)}">'
            f"{html.escape(c['continue_app'].format(app=app_name))}</a>"
            f'<form method="post" action="{PORTAL_PREFIX}/logout">'
            f"{hidden_fields}"
            f'<button class="btn" type="submit">{html.escape(c["sign_out"])}</button>'
            f"</form></div>"
        )
    elif mfa_token and mfa_username:
        restart_url = _portal_url(
            "login",
            app_slug=app_slug,
            next_path=next_path,
            roles=roles_param,
            lang=lang,
        )
        body = (
            f'<h1 id="portal-title">{html.escape(c["sign_in_to"].format(app=app_name))}</h1>'
            f'<p class="subtitle">{html.escape(c["mfa_hint"].format(username=mfa_username))}</p>'
            f"{banner_html}"
            f'<form method="post" action="{PORTAL_PREFIX}/login">'
            f"{hidden_fields}"
            f'<input type="hidden" name="mfa_token" value="{html.escape(mfa_token, quote=True)}" />'
            f"<label>{html.escape(c['mfa_code'])}"
            f'<input name="totp_code" type="text" inputmode="text" autocomplete="one-time-code" maxlength="32" autofocus required />'
            f"</label>"
            f'<div class="actions">'
            f'<button class="btn primary" type="submit">{html.escape(c["verify_mfa"])}</button>'
            f'<a class="btn" href="{html.escape(restart_url, quote=True)}">{html.escape(c["back_to_login"])}</a>'
            f"</div></form>"
        )
    else:
        subtitle = app_description or c["subtitle"]
        body = (
            f'<h1 id="portal-title">{html.escape(c["sign_in_to"].format(app=app_name))}</h1>'
            f'<p class="subtitle">{html.escape(subtitle)}</p>'
            f"{banner_html}"
            f'<form method="post" action="{PORTAL_PREFIX}/login">'
            f"{hidden_fields}"
            f"<label>{html.escape(c['username'])}"
            f'<input name="username" type="text" autocomplete="username" maxlength="64" value="{html.escape(username_value, quote=True)}" required autofocus />'
            f"</label>"
            f"<label>{html.escape(c['password'])}"
            f'<input name="password" type="password" autocomplete="current-password" maxlength="256" required />'
            f"</label>"
            f'<div class="actions">'
            f'<button class="btn primary" type="submit">{html.escape(c["submit"])}</button>'
            f"</div></form>"
        )

    page = _render_shell(
        lang=lang,
        title=c["page_title"],
        app_name=app_name,
        body_html=body,
        switch_en_url=switch_en,
        switch_zh_url=switch_zh,
    )
    return _html_response(page, status_code=status_code)


@portal_router.get("/login")
def portal_login_get(
    request: Request,
    app: str | None = None,
    next: str | None = None,
    roles: str | None = None,
    lang: str | None = None,
    logged_out: str | None = None,
    signed_in: str | None = None,
) -> Response:
    resolved_lang = detect_lang(request, lang)
    app_slug = normalize_slug(app)
    next_path = sanitize_next_path(next) if next and next.strip() else ""
    parsed_roles = parse_roles_param(roles)
    roles_param = ",".join(parsed_roles) if parsed_roles else None
    now = int(time())
    with Session(request.app.state.engine) as database:
        _, app_name, app_desc = _resolve_app_context(
            request, database, app_slug, resolved_lang
        )
        found = _lookup_portal_session(request, database, now)
        signed_user = found[1] if found else None

    notice_key = None
    if logged_out == "1":
        notice_key = "logged_out"
    elif signed_in == "1" and signed_user is not None:
        notice_key = "signed_in_ok"

    csrf = secrets.token_urlsafe(32)
    response = _render_login_page(
        request,
        lang=resolved_lang,
        app_slug=app_slug,
        app_name=app_name,
        app_description=app_desc,
        next_path=next_path,
        roles_param=roles_param,
        csrf_token=csrf,
        notice_key=notice_key,
        signed_in_user=signed_user,
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=3600,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path=PORTAL_PREFIX,
    )
    return response


@portal_router.post("/login")
async def portal_login_post(request: Request) -> Response:
    form = await _parse_form(request)
    resolved_lang = detect_lang(request, form.get("lang") or None)
    app_slug = normalize_slug(form.get("app"))
    raw_next = form.get("next", "")
    has_explicit_next = bool(raw_next.strip())
    next_path = sanitize_next_path(raw_next) if has_explicit_next else ""
    parsed_roles = parse_roles_param(form.get("roles"))
    roles_param = ",".join(parsed_roles) if parsed_roles else None
    submitted_csrf = form.get("csrf_token", "")
    cookie_csrf = request.cookies.get(CSRF_COOKIE, "")
    req_host = extract_forwarded_host(request)

    engine = request.app.state.engine
    with Session(engine) as database:
        app_record, app_name, app_desc = _resolve_app_context(
            request, database, app_slug, resolved_lang
        )

    def render_error(
        error_key: str,
        *,
        status_code: int = 401,
        username_value: str = "",
        mfa_token: str | None = None,
        mfa_username: str | None = None,
        preserve_csrf: str | None = None,
    ) -> HTMLResponse:
        next_csrf = preserve_csrf or secrets.token_urlsafe(32)
        resp = _render_login_page(
            request,
            lang=resolved_lang,
            app_slug=app_slug,
            app_name=app_name,
            app_description=app_desc,
            next_path=next_path,
            roles_param=roles_param,
            csrf_token=next_csrf,
            error_key=error_key,
            username_value=username_value,
            mfa_token=mfa_token,
            mfa_username=mfa_username,
            status_code=status_code,
        )
        resp.set_cookie(
            CSRF_COOKIE,
            next_csrf,
            max_age=3600,
            httponly=True,
            secure=is_https_request(request),
            samesite="lax",
            path=PORTAL_PREFIX,
        )
        return resp

    if (
        not TOKEN.fullmatch(cookie_csrf)
        or not submitted_csrf
        or not hmac.compare_digest(cookie_csrf, submitted_csrf)
    ):
        return render_error("err_csrf", status_code=403)

    try:
        request.app.state.login_limiter.reserve("portal", "login_rate_limited")
    except ApiProblem:
        return render_error("err_rate_limited", status_code=429)

    now = int(time())
    mfa_token = form.get("mfa_token", "").strip()
    totp_code = form.get("totp_code", "").strip()
    recovery_code = form.get("recovery_code", "").strip()
    portal_mfa_key: bytes = request.app.state.portal_mfa_key

    candidate: User | None = None
    mfa_row: UserMfa | None = None

    if mfa_token:
        user_id = _verify_mfa_challenge(
            portal_mfa_key,
            mfa_token,
            csrf_token=cookie_csrf,
            app_slug=app_slug,
            host=req_host,
            now=now,
        )
        if user_id is None:
            return render_error("err_mfa_expired", status_code=401)
        with Session(engine, expire_on_commit=False) as database:
            candidate = database.get(User, user_id)
            mfa_row = (
                database.get(UserMfa, candidate.id)
                if candidate is not None and not candidate.disabled
                else None
            )
        if (
            candidate is None
            or candidate.disabled
            or candidate.role not in ROLE_CAPABILITIES
        ):
            return render_error("err_credentials", status_code=401)
    else:
        username = form.get("username", "").strip()
        password = form.get("password", "")
        if not username or not password or len(username) > 64 or len(password) > 256:
            return render_error(
                "err_credentials", status_code=401, username_value=username[:64]
            )
        with Session(engine, expire_on_commit=False) as database:
            primary_admin = database.get(User, 1)
            if primary_admin is None:
                return render_error("err_not_initialized", status_code=503)
            candidate = database.scalar(select(User).where(User.username == username))
            mfa_row = (
                database.get(UserMfa, candidate.id)
                if candidate is not None and not candidate.disabled
                else None
            )
        target_hash = (
            candidate.password_hash if candidate else primary_admin.password_hash
        )
        slots = request.app.state.password_slots
        if not slots.acquire(timeout=2):
            return render_error(
                "err_rate_limited", status_code=429, username_value=username
            )
        try:
            valid_password = PASSWORD_HASHER.verify(target_hash, password)
        except (VerificationError, InvalidHashError):
            valid_password = False
        finally:
            slots.release()

        if (
            not valid_password
            or candidate is None
            or candidate.disabled
            or candidate.role not in ROLE_CAPABILITIES
        ):
            with Session(engine) as database:
                database.add(
                    AuditEvent(
                        at=now,
                        actor=None,
                        action="portal.login",
                        subject=app_slug or req_host,
                        outcome="denied",
                    )
                )
                database.commit()
            return render_error(
                "err_credentials", status_code=401, username_value=username
            )

    # Verify TOTP MFA if enabled on the account
    if mfa_row is not None and mfa_row.enabled_at is not None:
        if not totp_code and not recovery_code:
            challenge = _sign_mfa_challenge(
                portal_mfa_key,
                user_id=candidate.id,
                csrf_token=cookie_csrf,
                app_slug=app_slug,
                host=req_host,
            )
            with Session(engine) as database:
                database.add(
                    AuditEvent(
                        at=now,
                        actor=candidate.username,
                        action="portal.mfa.challenge",
                        subject=app_slug or req_host,
                        outcome="pending",
                    )
                )
                database.commit()
            return render_error(
                "",
                status_code=200,
                mfa_token=challenge,
                mfa_username=candidate.username,
                preserve_csrf=cookie_csrf,
            )
        mfa_ok = False
        used_recovery_hash: str | None = None
        if totp_code:
            secret_value = request.app.state.ai_vault.open(mfa_row.secret_encrypted)
            if secret_value and verify_totp(secret_value, totp_code, for_time=now):
                mfa_ok = True
        if not mfa_ok and (recovery_code or totp_code):
            probe = recovery_code or totp_code
            digest = hash_recovery_code(probe)
            if digest in (mfa_row.recovery_hashes or []):
                mfa_ok = True
                used_recovery_hash = digest
        if not mfa_ok:
            with Session(engine) as database:
                database.add(
                    AuditEvent(
                        at=now,
                        actor=candidate.username,
                        action="portal.login",
                        subject=app_slug or req_host,
                        outcome="denied",
                    )
                )
                database.commit()
            challenge = mfa_token or _sign_mfa_challenge(
                portal_mfa_key,
                user_id=candidate.id,
                csrf_token=cookie_csrf,
                app_slug=app_slug,
                host=req_host,
            )
            return render_error(
                "err_mfa_invalid",
                status_code=401,
                mfa_token=challenge,
                mfa_username=candidate.username,
                preserve_csrf=cookie_csrf,
            )
        if used_recovery_hash is not None:
            with Session(engine) as database:
                row = database.get(UserMfa, candidate.id)
                if row is not None:
                    row.recovery_hashes = [
                        item
                        for item in (row.recovery_hashes or [])
                        if item != used_recovery_hash
                    ]
                    database.commit()

    # Enforce app policy and role allowlist before issuing session
    allowed, reason = _check_policy_access(candidate.role, app_record, parsed_roles)
    if not allowed:
        with Session(engine) as database:
            database.add(
                AuditEvent(
                    at=now,
                    actor=candidate.username,
                    action="portal.login",
                    subject=app_slug or req_host,
                    outcome="denied",
                )
            )
            database.commit()
        err_key = (
            "err_app_disabled" if reason == "app_auth_disabled" else "err_role_denied"
        )
        return render_error(err_key, status_code=403, username_value=candidate.username)

    ttl = app_record.session_ttl_seconds if app_record else DEFAULT_TTL
    raw_token = secrets.token_urlsafe(32)
    digest = token_digest(raw_token)
    with Session(engine) as database:
        database.execute(delete(AppAuthSession).where(AppAuthSession.expires_at <= now))
        database.add(
            AppAuthSession(
                token_hash=digest,
                user_id=candidate.id,
                app_slug=app_slug,
                host=req_host,
                created_at=now,
                last_seen_at=now,
                expires_at=now + ttl,
                user_agent=(request.headers.get("user-agent") or "")[:256] or None,
                client_ip=(request.client.host if request.client else "")[:64] or None,
            )
        )
        database.add(
            AuditEvent(
                at=now,
                actor=candidate.username,
                action="portal.login",
                subject=app_slug or req_host,
                outcome="success",
            )
        )
        database.commit()

    redirect_target = (
        next_path
        if has_explicit_next
        else _portal_url(
            "login",
            app_slug=app_slug,
            roles=roles_param,
            lang=resolved_lang,
            extra={"signed_in": "1"},
        )
    )
    response = RedirectResponse(redirect_target, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.set_cookie(
        PORTAL_COOKIE,
        raw_token,
        max_age=ttl,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path="/",
    )
    return response


@portal_router.get("/logout")
def portal_logout_get(
    request: Request,
    app: str | None = None,
    next: str | None = None,
    lang: str | None = None,
) -> Response:
    resolved_lang = detect_lang(request, lang)
    app_slug = normalize_slug(app)
    next_path = sanitize_next_path(next)
    with Session(request.app.state.engine) as database:
        _, app_name, _ = _resolve_app_context(
            request, database, app_slug, resolved_lang
        )
    c = COPY[resolved_lang]
    csrf = secrets.token_urlsafe(32)
    body = (
        f'<h1 id="portal-title">{html.escape(c["sign_out_title"].format(app=app_name))}</h1>'
        f'<p class="subtitle">{html.escape(c["sign_out_hint"])}</p>'
        f'<form method="post" action="{PORTAL_PREFIX}/logout">'
        f'<input type="hidden" name="csrf_token" value="{html.escape(csrf, quote=True)}" />'
        f'<input type="hidden" name="app" value="{html.escape(app_slug or "", quote=True)}" />'
        f'<input type="hidden" name="next" value="{html.escape(next_path, quote=True)}" />'
        f'<input type="hidden" name="lang" value="{html.escape(resolved_lang, quote=True)}" />'
        f'<div class="actions">'
        f'<button class="btn primary" type="submit">{html.escape(c["sign_out"])}</button>'
        f'<a class="btn" href="{html.escape(next_path, quote=True)}">{html.escape(c["continue_app"].format(app=app_name))}</a>'
        f"</div></form>"
    )
    response = _html_response(
        _render_shell(
            lang=resolved_lang,
            title=c["sign_out"],
            app_name=app_name,
            body_html=body,
            switch_en_url=_portal_url("logout", app_slug=app_slug, lang="en"),
            switch_zh_url=_portal_url("logout", app_slug=app_slug, lang="zh-CN"),
        )
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=3600,
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
        path=PORTAL_PREFIX,
    )
    return response


@portal_router.post("/logout")
async def portal_logout_post(request: Request) -> Response:
    form = await _parse_form(request)
    resolved_lang = detect_lang(request, form.get("lang") or None)
    app_slug = normalize_slug(form.get("app"))
    submitted_csrf = form.get("csrf_token", "")
    cookie_csrf = request.cookies.get(CSRF_COOKIE, "")
    if (
        not TOKEN.fullmatch(cookie_csrf)
        or not submitted_csrf
        or not hmac.compare_digest(cookie_csrf, submitted_csrf)
    ):
        raise ApiProblem(403, "csrf_invalid", "The sign-out form expired.")

    now = int(time())
    token = request.cookies.get(PORTAL_COOKIE, "")
    if TOKEN.fullmatch(token):
        digest = token_digest(token)
        with Session(request.app.state.engine) as database:
            row = database.execute(
                select(AppAuthSession, User)
                .join(User, AppAuthSession.user_id == User.id)
                .where(AppAuthSession.token_hash == digest)
            ).first()
            if row is not None:
                session_row, user = row
                subject = session_row.app_slug or session_row.host
                database.delete(session_row)
                database.add(
                    AuditEvent(
                        at=now,
                        actor=user.username,
                        action="portal.logout",
                        subject=subject,
                        outcome="success",
                    )
                )
                database.commit()

    location = _portal_url(
        "login",
        app_slug=app_slug,
        lang=resolved_lang,
        extra={"logged_out": "1"},
    )
    response = RedirectResponse(location, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie(
        PORTAL_COOKIE,
        path="/",
        httponly=True,
        secure=is_https_request(request),
        samesite="lax",
    )
    return response


# ---------- Control Plane Management API (/api/v1/app-auth/*) ----------


class AppAuthAppInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: Label
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    description: Annotated[
        str | None, StringConstraints(strip_whitespace=True, max_length=240)
    ] = None
    enabled: bool = True
    allowed_roles: list[RoleName] = Field(default_factory=list, max_length=4)
    session_ttl_seconds: int = Field(default=DEFAULT_TTL, ge=MIN_TTL, le=MAX_TTL)
    ingress_host: Annotated[
        str | None, StringConstraints(strip_whitespace=True, max_length=253)
    ] = None

    @field_validator("allowed_roles")
    @classmethod
    def unique_roles(cls, value: list[RoleName]) -> list[RoleName]:
        return list(dict.fromkeys(value))

    @field_validator("ingress_host")
    @classmethod
    def normalize_ingress_host(cls, value: str | None) -> str | None:
        if not value:
            return None
        return hostname(value)


class AppAuthAppView(BaseModel):
    id: UUID
    slug: str
    name: str
    description: str | None
    enabled: bool
    allowed_roles: list[RoleName]
    session_ttl_seconds: int
    ingress_host: str | None
    active_sessions: int
    preview_url: str
    created_at: datetime
    updated_at: datetime


class AppAuthSnippetsView(BaseModel):
    slug: str
    verify_url: str
    login_url: str
    logout_url: str
    caddy: str
    nginx: str
    traefik: str


class AppAuthSessionView(BaseModel):
    id: str
    user_id: int
    username: str
    role: RoleName
    app_slug: str | None
    host: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    user_agent: str | None
    client_ip: str | None


class RevokeAllSessionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_slug: Label | None = None
    user_id: int | None = None


def _app_auth_view(database: Session, row: AppAuthApp, now: int) -> AppAuthAppView:
    count = (
        database.scalar(
            select(func.count(AppAuthSession.token_hash)).where(
                AppAuthSession.app_slug == row.slug,
                AppAuthSession.expires_at > now,
            )
        )
        or 0
    )
    return AppAuthAppView(
        id=UUID(row.id),
        slug=row.slug,
        name=row.name,
        description=row.description,
        enabled=row.enabled,
        allowed_roles=list(row.allowed_roles),  # type: ignore[arg-type]
        session_ttl_seconds=row.session_ttl_seconds,
        ingress_host=row.ingress_host,
        active_sessions=int(count),
        preview_url=_portal_url("login", app_slug=row.slug),
        created_at=datetime.fromtimestamp(row.created_at, UTC),
        updated_at=datetime.fromtimestamp(row.updated_at, UTC),
    )


@admin_router.get("/apps", operation_id="listAppAuthApps")
def list_app_auth_apps(request: Request, _observer: Observe) -> list[AppAuthAppView]:
    now = int(time())
    with Session(request.app.state.engine) as database:
        rows = database.scalars(
            select(AppAuthApp).order_by(AppAuthApp.name, AppAuthApp.slug)
        ).all()
        return [_app_auth_view(database, row, now) for row in rows]


@admin_router.post(
    "/apps", status_code=201, operation_id="createAppAuthApp", dependencies=WRITE
)
def create_app_auth_app(
    payload: AppAuthAppInput, request: Request, admin: Admin
) -> AppAuthAppView:
    now = int(time())
    with Session(request.app.state.engine) as database:
        row = AppAuthApp(
            id=str(uuid4()),
            slug=payload.slug,
            name=payload.name,
            description=payload.description or None,
            enabled=payload.enabled,
            allowed_roles=list(payload.allowed_roles),
            session_ttl_seconds=payload.session_ttl_seconds,
            ingress_host=payload.ingress_host,
            created_at=now,
            updated_at=now,
        )
        database.add(row)
        try:
            database.flush()
        except IntegrityError as error:
            raise ApiProblem(
                409,
                "app_auth_duplicate",
                "An application login profile with this slug already exists.",
            ) from error
        database.add(audit_event(admin.username, "app_auth.create", row.slug))
        view = _app_auth_view(database, row, now)
        database.commit()
        return view


@admin_router.put("/apps/{app_id}", operation_id="updateAppAuthApp", dependencies=WRITE)
def update_app_auth_app(
    app_id: UUID, payload: AppAuthAppInput, request: Request, admin: Admin
) -> AppAuthAppView:
    now = int(time())
    with Session(request.app.state.engine) as database:
        row = database.get(AppAuthApp, str(app_id))
        if row is None:
            raise ApiProblem(
                404,
                "app_auth_missing",
                "The application login profile does not exist.",
            )
        old_slug = row.slug
        row.slug = payload.slug
        row.name = payload.name
        row.description = payload.description or None
        row.enabled = payload.enabled
        row.allowed_roles = list(payload.allowed_roles)
        row.session_ttl_seconds = payload.session_ttl_seconds
        row.ingress_host = payload.ingress_host
        row.updated_at = now
        try:
            database.flush()
        except IntegrityError as error:
            raise ApiProblem(
                409,
                "app_auth_duplicate",
                "An application login profile with this slug already exists.",
            ) from error
        if old_slug != row.slug:
            database.execute(
                update(AppAuthSession)
                .where(AppAuthSession.app_slug == old_slug)
                .values(app_slug=row.slug)
            )
        database.add(audit_event(admin.username, "app_auth.update", row.slug))
        view = _app_auth_view(database, row, now)
        database.commit()
        return view


@admin_router.delete(
    "/apps/{app_id}",
    status_code=204,
    operation_id="deleteAppAuthApp",
    dependencies=WRITE,
)
def delete_app_auth_app(app_id: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        row = database.get(AppAuthApp, str(app_id))
        if row is None:
            raise ApiProblem(
                404,
                "app_auth_missing",
                "The application login profile does not exist.",
            )
        slug = row.slug
        database.execute(delete(AppAuthSession).where(AppAuthSession.app_slug == slug))
        database.delete(row)
        database.add(audit_event(admin.username, "app_auth.delete", slug))
        database.commit()
    return Response(status_code=204)


@admin_router.get("/apps/{app_id}/snippets", operation_id="getAppAuthSnippets")
def get_app_auth_snippets(
    app_id: UUID, request: Request, _admin: Admin
) -> AppAuthSnippetsView:
    with Session(request.app.state.engine) as database:
        row = database.get(AppAuthApp, str(app_id))
        if row is None:
            raise ApiProblem(
                404,
                "app_auth_missing",
                "The application login profile does not exist.",
            )
        network_manager = getattr(request.app.state, "network", None)
        upstream_api = (
            network_manager.settings.auth_upstream
            if network_manager is not None
            else "http://api:8000"
        )
        upstream_app = f"http://{row.slug}:8188"
        if network_manager is not None and row.slug in network_manager.settings.targets:
            upstream_app = str(network_manager.settings.targets[row.slug].url).rstrip(
                "/"
            )
        snippets = render_proxy_snippets(
            slug=row.slug,
            host=row.ingress_host,
            allowed_roles=list(row.allowed_roles),
            upstream_api=upstream_api,
            upstream_app=upstream_app,
        )
        roles_q = f"&roles={','.join(row.allowed_roles)}" if row.allowed_roles else ""
        return AppAuthSnippetsView(
            slug=row.slug,
            verify_url=f"{PORTAL_PREFIX}/verify?app={quote(row.slug, safe='')}{roles_q}",
            login_url=_portal_url("login", app_slug=row.slug),
            logout_url=_portal_url("logout", app_slug=row.slug),
            caddy=snippets["caddy"],
            nginx=snippets["nginx"],
            traefik=snippets["traefik"],
        )


@admin_router.get("/sessions", operation_id="listAppAuthSessions")
def list_app_auth_sessions(
    request: Request, principal: SignedIn
) -> list[AppAuthSessionView]:
    now = int(time())
    with Session(request.app.state.engine) as database:
        stmt = (
            select(AppAuthSession, User)
            .join(User, AppAuthSession.user_id == User.id)
            .where(AppAuthSession.expires_at > now)
            .order_by(AppAuthSession.last_seen_at.desc())
        )
        if principal.role != "administrator":
            stmt = stmt.where(AppAuthSession.user_id == principal.id)
        rows = database.execute(stmt).all()
        return [
            AppAuthSessionView(
                id=_session_public_id(item.token_hash),
                user_id=user.id,
                username=user.username,
                role=user.role,  # type: ignore[arg-type]
                app_slug=item.app_slug,
                host=item.host,
                created_at=datetime.fromtimestamp(item.created_at, UTC),
                last_seen_at=datetime.fromtimestamp(item.last_seen_at, UTC),
                expires_at=datetime.fromtimestamp(item.expires_at, UTC),
                user_agent=item.user_agent,
                client_ip=item.client_ip,
            )
            for item, user in rows
        ]


@admin_router.delete(
    "/sessions/{session_id}",
    status_code=204,
    operation_id="revokeAppAuthSession",
    dependencies=WRITE,
)
def revoke_app_auth_session(
    session_id: str, request: Request, principal: SignedIn
) -> Response:
    with Session(request.app.state.engine) as database:
        rows = database.scalars(select(AppAuthSession)).all()
        target = next(
            (row for row in rows if _session_public_id(row.token_hash) == session_id),
            None,
        )
        if target is None:
            raise ApiProblem(
                404, "session_missing", "The application login session does not exist."
            )
        if principal.role != "administrator" and target.user_id != principal.id:
            raise ApiProblem(
                403,
                "permission_denied",
                "Your role cannot revoke another user's application session.",
            )
        database.delete(target)
        database.add(
            audit_event(principal.username, "app_auth.session.revoke", session_id)
        )
        database.commit()
    return Response(status_code=204)


@admin_router.post(
    "/sessions/revoke-all",
    status_code=204,
    operation_id="revokeAllAppAuthSessions",
    dependencies=WRITE,
)
def revoke_all_app_auth_sessions(
    payload: RevokeAllSessionsInput, request: Request, admin: Admin
) -> Response:
    with Session(request.app.state.engine) as database:
        stmt = delete(AppAuthSession)
        subject = "all"
        if payload.app_slug is not None:
            stmt = stmt.where(AppAuthSession.app_slug == payload.app_slug)
            subject = payload.app_slug
        if payload.user_id is not None:
            stmt = stmt.where(AppAuthSession.user_id == payload.user_id)
            subject = f"user:{payload.user_id}"
        database.execute(stmt)
        database.add(
            audit_event(admin.username, "app_auth.session.revoke_all", subject)
        )
        database.commit()
    return Response(status_code=204)
