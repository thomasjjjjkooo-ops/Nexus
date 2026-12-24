"""Integration tests for Nexus Universal App Login Portal and Forward-Auth Gateway."""

import base64
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from time import time

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.admin import PASSWORD_HASHER, create_admin
from nexus_server.app_auth import PORTAL_COOKIE
from nexus_server.backup import create as create_backup
from nexus_server.backup import restore as restore_backup
from nexus_server.config import Settings
from nexus_server.db import AppAuthSession, AuditEvent, User, build_engine
from nexus_server.main import create_app
from nexus_server.totp import totp_code

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}
TEST_VAULT_KEY = base64.urlsafe_b64encode(b"A" * 32).decode()
TEST_BACKUP_KEY = b"B" * 32


def _extract_input(html_text: str, name: str) -> str:
    match = re.search(rf'name="{re.escape(name)}"\s+value="([^"]*)"', html_text)
    assert match is not None, f"Missing hidden input {name!r} in HTML"
    return match.group(1)


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "portal.db"
    url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    command.upgrade(cfg, "head")
    engine = build_engine(url)
    create_admin(engine, "admin", "admin-strong-password-123")
    with Session(engine) as session:
        session.add(
            User(
                username="viewer-user",
                password_hash=PASSWORD_HASHER.hash("viewer-strong-password-123"),
                role="viewer",
                disabled=False,
            )
        )
        session.add(
            User(
                username="dev-user",
                password_hash=PASSWORD_HASHER.hash("dev-strong-password-123"),
                role="developer",
                disabled=False,
            )
        )
        session.commit()
    engine.dispose()
    settings = Settings(
        database_url=url,
        ai_encryption_key=TEST_VAULT_KEY,
        login_per_minute=100,
    )
    return create_app(settings), db_path, cfg, url


def _sign_in_console(client: TestClient, username: str, password: str) -> None:
    res = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers=WRITE,
    )
    assert res.status_code == 200


def test_app_auth_crud_snippets_and_rbac(env):
    app, _, _, _ = env
    with TestClient(app, base_url="http://127.0.0.1") as client:
        _sign_in_console(client, "admin", "admin-strong-password-123")

        created = client.post(
            "/api/v1/app-auth/apps",
            json={
                "slug": "comfyui",
                "name": "ComfyUI",
                "description": "Node-based diffusion studio",
                "enabled": True,
                "allowed_roles": ["administrator", "developer"],
                "session_ttl_seconds": 3600,
                "ingress_host": "comfy.nexus.test",
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        body = created.json()
        assert body["slug"] == "comfyui"
        assert body["allowed_roles"] == ["administrator", "developer"]
        assert body["preview_url"] == "/__nexus_auth/login?app=comfyui"

        dup = client.post(
            "/api/v1/app-auth/apps",
            json={"slug": "comfyui", "name": "ComfyUI 2"},
            headers=WRITE,
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "app_auth_duplicate"

        snippets = client.get(f"/api/v1/app-auth/apps/{body['id']}/snippets")
        assert snippets.status_code == 200
        snip = snippets.json()
        assert "forward_auth" in snip["caddy"]
        assert "header_up -Upgrade" in snip["caddy"]
        assert "header_up X-Forwarded-Host {http.request.hostport}" in snip["caddy"]
        assert "header_up Cookie" in snip["caddy"] and PORTAL_COOKIE in snip["caddy"]
        assert (
            "/__nexus_auth/verify?app=comfyui&roles=administrator,developer"
            in snip["caddy"]
        )
        assert "auth_request /__nexus_auth/verify;" in snip["nginx"]
        assert "forwardAuth:" in snip["traefik"]

        updated = client.put(
            f"/api/v1/app-auth/apps/{body['id']}",
            json={
                "slug": "comfyui",
                "name": "ComfyUI Studio",
                "description": "Updated",
                "enabled": True,
                "allowed_roles": ["administrator", "developer"],
                "session_ttl_seconds": 7200,
                "ingress_host": "comfy.nexus.test",
            },
            headers=WRITE,
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "ComfyUI Studio"

        # Viewer can observe profiles but cannot create or read snippets
        _sign_in_console(client, "viewer-user", "viewer-strong-password-123")
        assert client.get("/api/v1/app-auth/apps").status_code == 200
        assert (
            client.post(
                "/api/v1/app-auth/apps",
                json={"slug": "qdrant", "name": "Qdrant"},
                headers=WRITE,
            ).status_code
            == 403
        )
        assert (
            client.get(f"/api/v1/app-auth/apps/{body['id']}/snippets").status_code
            == 403
        )


def test_portal_verify_login_isolation_host_binding_and_revocation(env):
    app, db_path, cfg, url = env
    with TestClient(
        app, base_url="http://127.0.0.1", follow_redirects=False
    ) as admin_client:
        _sign_in_console(admin_client, "admin", "admin-strong-password-123")
        created = admin_client.post(
            "/api/v1/app-auth/apps",
            json={
                "slug": "comfyui",
                "name": "ComfyUI",
                "allowed_roles": ["administrator", "developer"],
                "ingress_host": "comfy.nexus.test",
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        app_id = created.json()["id"]

        # Unauthenticated browser navigation gets 302 redirect to universal login page
        with TestClient(
            app, base_url="http://127.0.0.1", follow_redirects=False
        ) as portal:
            browser_verify = portal.get(
                "/__nexus_auth/verify?app=comfyui",
                headers={
                    "Accept": "text/html,application/xhtml+xml",
                    "X-Forwarded-Host": "comfy.nexus.test",
                    "X-Forwarded-Proto": "https",
                    "X-Forwarded-Uri": "/workflows?tab=queue",
                },
            )
            assert browser_verify.status_code == 302
            assert (
                browser_verify.headers["location"]
                == "/__nexus_auth/login?app=comfyui&next=%2Fworkflows%3Ftab%3Dqueue"
            )

            # Unauthenticated API / WebSocket / status mode gets 401 JSON
            ws_verify = portal.get(
                "/__nexus_auth/verify?app=comfyui",
                headers={
                    "Upgrade": "websocket",
                    "Accept": "*/*",
                    "X-Forwarded-Host": "comfy.nexus.test",
                },
            )
            assert ws_verify.status_code == 401

            nginx_verify = portal.get(
                "/__nexus_auth/verify?app=comfyui&mode=status",
                headers={"Accept": "text/html"},
            )
            assert nginx_verify.status_code == 401

            # Load universal login page & inspect security headers
            https_probe = portal.get(
                "/__nexus_auth/login?app=comfyui",
                headers={
                    "X-Forwarded-Host": "comfy.nexus.test",
                    "X-Forwarded-Proto": "https",
                },
            )
            assert https_probe.status_code == 200
            assert "secure" in https_probe.headers.get("set-cookie", "").lower()

            login_page = portal.get(
                "/__nexus_auth/login?app=comfyui&next=%2Fworkflows%3Ftab%3Dqueue",
                headers={
                    "X-Forwarded-Host": "comfy.nexus.test",
                    "X-Forwarded-Proto": "http",
                },
            )
            assert login_page.status_code == 200
            assert "ComfyUI" in login_page.text
            assert "default-src 'none'" in login_page.headers["content-security-policy"]
            assert login_page.headers["x-frame-options"] == "DENY"
            csrf = _extract_input(login_page.text, "csrf_token")

            # Stylesheet is served without inline CSS requirement
            css_res = portal.get("/__nexus_auth/styles.css")
            assert css_res.status_code == 200
            assert "text/css" in css_res.headers["content-type"]

            # CSRF mismatch is rejected and rotates token
            bad_csrf = portal.post(
                "/__nexus_auth/login",
                data={
                    "csrf_token": "invalid-csrf",
                    "app": "comfyui",
                    "next": "/workflows?tab=queue",
                    "username": "dev-user",
                    "password": "dev-strong-password-123",
                },
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            assert bad_csrf.status_code == 403
            csrf = _extract_input(bad_csrf.text, "csrf_token")

            # Wrong password rejected
            bad_pass = portal.post(
                "/__nexus_auth/login",
                data={
                    "csrf_token": csrf,
                    "app": "comfyui",
                    "next": "/workflows?tab=queue",
                    "username": "dev-user",
                    "password": "wrong-password",
                },
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            assert bad_pass.status_code == 401
            csrf = _extract_input(bad_pass.text, "csrf_token")

            # Viewer account blocked by role policy (403)
            denied_role = portal.post(
                "/__nexus_auth/login",
                data={
                    "csrf_token": csrf,
                    "app": "comfyui",
                    "next": "/workflows?tab=queue",
                    "username": "viewer-user",
                    "password": "viewer-strong-password-123",
                },
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            assert denied_role.status_code == 403
            csrf = _extract_input(denied_role.text, "csrf_token")

            # Valid login with open-redirect attempt sanitizes `next` to "/"
            ok_login = portal.post(
                "/__nexus_auth/login",
                data={
                    "csrf_token": csrf,
                    "app": "comfyui",
                    "next": "//evil.example/steal",
                    "username": "dev-user",
                    "password": "dev-strong-password-123",
                },
                headers={
                    "X-Forwarded-Host": "comfy.nexus.test",
                    "X-Forwarded-Proto": "http",
                },
            )
            assert ok_login.status_code == 303
            assert ok_login.headers["location"] == "/"
            portal_token = portal.cookies.get(PORTAL_COOKIE)
            assert portal_token

            # Privilege separation: portal token CANNOT authenticate to control plane API
            with TestClient(app, base_url="http://127.0.0.1") as replay_client:
                replay_client.cookies.set("nexus_session", portal_token)
                assert replay_client.get("/api/v1/auth/me").status_code == 401

            # Verify succeeds on matching host & injects X-Nexus-User / X-Nexus-Role
            ok_verify = portal.get(
                "/__nexus_auth/verify?app=comfyui",
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            assert ok_verify.status_code == 200
            assert ok_verify.headers["x-nexus-user"] == "dev-user"
            assert ok_verify.headers["x-nexus-role"] == "developer"

            # Host binding rejects replay against a different host
            wrong_host = portal.get(
                "/__nexus_auth/verify?app=comfyui",
                headers={
                    "X-Forwarded-Host": "other.nexus.test",
                    "Accept": "application/json",
                },
            )
            assert wrong_host.status_code == 401

            # Role query restriction enforced even with valid session
            admin_only = portal.get(
                "/__nexus_auth/verify?app=comfyui&roles=administrator",
                headers={
                    "X-Forwarded-Host": "comfy.nexus.test",
                    "Accept": "text/html",
                },
            )
            assert admin_only.status_code == 403
            assert "Access denied" in admin_only.text

            # Session is visible in management API and can be revoked
            sessions = admin_client.get("/api/v1/app-auth/sessions").json()
            assert len(sessions) == 1
            assert sessions[0]["username"] == "dev-user"
            assert sessions[0]["app_slug"] == "comfyui"
            assert sessions[0]["host"] == "comfy.nexus.test"

            # Backup restore quarantines active app_auth_sessions
            archive = db_path.parent / "backup.nx"
            create_backup(db_path, archive, TEST_BACKUP_KEY)
            restored_db = db_path.parent / "restored.db"
            restore_backup(archive, restored_db, TEST_BACKUP_KEY, config=cfg)
            restored_engine = build_engine(f"sqlite:///{restored_db.as_posix()}")
            with Session(restored_engine) as rdb:
                assert rdb.scalars(select(AppAuthSession)).all() == []
            restored_engine.dispose()

            # Revoke session via API -> verify immediately fails
            revoked = admin_client.delete(
                f"/api/v1/app-auth/sessions/{sessions[0]['id']}", headers=WRITE
            )
            assert revoked.status_code == 204
            after_revoke = portal.get(
                "/__nexus_auth/verify?app=comfyui",
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            assert after_revoke.status_code == 401

            # Disabling app profile fails closed
            assert (
                admin_client.put(
                    f"/api/v1/app-auth/apps/{app_id}",
                    json={
                        "slug": "comfyui",
                        "name": "ComfyUI",
                        "enabled": False,
                        "allowed_roles": ["administrator", "developer"],
                    },
                    headers=WRITE,
                ).status_code
                == 200
            )
            login_page2 = portal.get(
                "/__nexus_auth/login?app=comfyui",
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            csrf2 = _extract_input(login_page2.text, "csrf_token")
            disabled_login = portal.post(
                "/__nexus_auth/login",
                data={
                    "csrf_token": csrf2,
                    "app": "comfyui",
                    "next": "/",
                    "username": "dev-user",
                    "password": "dev-strong-password-123",
                },
                headers={"X-Forwarded-Host": "comfy.nexus.test"},
            )
            assert disabled_login.status_code == 403

    engine = build_engine(url)
    with Session(engine) as db:
        actions = {row.action for row in db.scalars(select(AuditEvent)).all()}
        assert "portal.login" in actions
        assert "app_auth.create" in actions
        assert "app_auth.session.revoke" in actions
    engine.dispose()


def test_portal_mfa_two_step_and_logout_flow(env):
    app, _, _, _ = env
    with TestClient(
        app, base_url="http://127.0.0.1", follow_redirects=False
    ) as admin_client:
        _sign_in_console(admin_client, "admin", "admin-strong-password-123")
        setup = admin_client.post("/api/v1/auth/mfa/setup", headers=WRITE).json()
        secret = setup["secret"]
        recovery = setup["recovery_codes"][0]
        verify_mfa = admin_client.post(
            "/api/v1/auth/mfa/enable",
            json={"code": totp_code(secret, for_time=int(time()))},
            headers=WRITE,
        )
        assert verify_mfa.status_code == 200

    with TestClient(app, base_url="http://127.0.0.1", follow_redirects=False) as portal:
        page = portal.get("/__nexus_auth/login?app=comfyui&lang=zh-CN")
        assert page.status_code == 200
        assert "登录 comfyui" in page.text
        csrf = _extract_input(page.text, "csrf_token")

        # Step 1: password accepted -> MFA prompt rendered without echoing password
        step1 = portal.post(
            "/__nexus_auth/login",
            data={
                "csrf_token": csrf,
                "app": "comfyui",
                "next": "/queue",
                "lang": "zh-CN",
                "username": "admin",
                "password": "admin-strong-password-123",
            },
        )
        assert step1.status_code == 200
        assert "admin-strong-password-123" not in step1.text
        assert "双因素认证" in step1.text
        mfa_token = _extract_input(step1.text, "mfa_token")

        # Bad MFA code rejected
        bad_code = portal.post(
            "/__nexus_auth/login",
            data={
                "csrf_token": csrf,
                "mfa_token": mfa_token,
                "app": "comfyui",
                "next": "/queue",
                "lang": "zh-CN",
                "totp_code": "000000",
            },
        )
        assert bad_code.status_code == 401

        # Valid recovery code succeeds and redirects to /queue
        step2 = portal.post(
            "/__nexus_auth/login",
            data={
                "csrf_token": csrf,
                "mfa_token": mfa_token,
                "app": "comfyui",
                "next": "/queue",
                "lang": "zh-CN",
                "totp_code": recovery,
            },
        )
        assert step2.status_code == 303
        assert step2.headers["location"] == "/queue"
        assert portal.get("/__nexus_auth/verify?app=comfyui").status_code == 200
        assert portal.get("/__nexus_auth/verify?app=other").status_code == 401
        assert (
            portal.get(
                "/__nexus_auth/verify?app=comfyui",
                headers={"X-Forwarded-Host": "invalid host"},
            ).status_code
            == 401
        )

        # Logout via GET confirmation + POST form clears session
        logout_page = portal.get("/__nexus_auth/logout?app=comfyui")
        assert logout_page.status_code == 200
        logout_csrf = _extract_input(logout_page.text, "csrf_token")
        logout_res = portal.post(
            "/__nexus_auth/logout",
            data={"csrf_token": logout_csrf, "app": "comfyui"},
        )
        assert logout_res.status_code == 303
        assert "logged_out=1" in logout_res.headers["location"]
        assert portal.get("/__nexus_auth/verify?app=comfyui").status_code == 401


def _enable_mfa(client):
    _sign_in_console(client, "admin", "admin-strong-password-123")
    setup = client.post("/api/v1/auth/mfa/setup", headers=WRITE).json()
    response = client.post(
        "/api/v1/auth/mfa/enable",
        json={"code": totp_code(setup["secret"])},
        headers=WRITE,
    )
    assert response.status_code == 200
    return setup["recovery_codes"][0]


def test_concurrent_logins_consume_recovery_code_once(env, monkeypatch):
    app, *_ = env
    with TestClient(app, base_url="http://127.0.0.1") as client:
        recovery = _enable_mfa(client)
        # Both requests finish password verification before either continues.
        verified = Barrier(2, timeout=10)
        release = app.state.password_slots.release

        def release_and_wait():
            release()
            verified.wait()

        monkeypatch.setattr(app.state.password_slots, "release", release_and_wait)

        def login():
            return client.post(
                "/api/v1/auth/login",
                json={
                    "username": "admin",
                    "password": "admin-strong-password-123",
                    "recovery_code": recovery,
                },
                headers=WRITE,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(login) for _ in range(2)]
        assert sorted(item.result().status_code for item in results) == [200, 401]
        assert client.get("/api/v1/auth/mfa").json()["recovery_remaining"] == 7


@pytest.mark.parametrize("change", ["reset", "password"])
def test_portal_challenge_expires_on_credential_change(env, change):
    app, *_ = env
    with TestClient(app, base_url="http://127.0.0.1", follow_redirects=False) as client:
        recovery = _enable_mfa(client)
        page = client.get("/__nexus_auth/login?app=comfyui")
        csrf = _extract_input(page.text, "csrf_token")
        first_step = client.post(
            "/__nexus_auth/login",
            data={
                "csrf_token": csrf,
                "app": "comfyui",
                "username": "admin",
                "password": "admin-strong-password-123",
            },
        )
        challenge = _extract_input(first_step.text, "mfa_token")
        if change == "reset":
            result = client.post("/api/v1/users/1/reset-mfa", headers=WRITE)
        else:
            result = client.post(
                "/api/v1/auth/password",
                json={
                    "current_password": "admin-strong-password-123",
                    "new_password": "updated-strong-password-234",
                },
                headers=WRITE,
            )
        assert result.status_code == 204
        response = client.post(
            "/__nexus_auth/login",
            data={
                "csrf_token": csrf,
                "app": "comfyui",
                "mfa_token": challenge,
                "totp_code": recovery,
            },
        )
        assert response.status_code == 401
        assert PORTAL_COOKIE not in response.cookies


def test_portal_rejects_invalid_form_values(env):
    app, *_ = env
    with TestClient(app, base_url="http://127.0.0.1") as client:
        client.get("/__nexus_auth/login")
        for route in ("login", "logout"):
            path = "/__nexus_auth/" + route
            assert client.post(path, data={"csrf_token": "未设置"}).status_code == 403
            assert client.post(path, content=b"a=1&" * 33).status_code == 400
            assert client.post(path, content=b"x" * 8193).status_code == 413
