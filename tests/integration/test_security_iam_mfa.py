from pathlib import Path

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import build_engine
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault
from nexus_server.totp import totp_code

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_user_session_governance_password_change_and_totp_mfa(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'security_mfa.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    create_admin(engine, "admin", "initial-admin-pass-123")
    engine.dispose()

    key_v1 = Fernet.generate_key().decode()
    key_v2 = Fernet.generate_key().decode()
    settings = Settings(
        database_url=url,
        ai_encryption_key=key_v1,
        login_per_minute=60,
    )
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as admin_client:
        # Admin login
        res = admin_client.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": "initial-admin-pass-123"},
            headers=WRITE,
        )
        assert res.status_code == 200

        # Cannot disable or demote the last active administrator.
        last_admin = admin_client.put(
            "/api/v1/users/1", json={"disabled": True}, headers=WRITE
        )
        assert last_admin.status_code == 409
        assert last_admin.json()["error"]["code"] == "last_admin_protected"
        demote_last = admin_client.put(
            "/api/v1/users/1", json={"role": "operator"}, headers=WRITE
        )
        assert demote_last.status_code == 409

        # Create a local operator user.
        created = admin_client.post(
            "/api/v1/users",
            json={
                "username": "ops-user",
                "password": "operator-pass-12345",
                "role": "operator",
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        ops_id = created.json()["id"]

        # Duplicate username rejected.
        dup = admin_client.post(
            "/api/v1/users",
            json={
                "username": "ops-user",
                "password": "operator-pass-12345",
                "role": "viewer",
            },
            headers=WRITE,
        )
        assert dup.status_code == 409

        # Operator logs in from a separate client session.
        with TestClient(app, base_url="http://127.0.0.1") as ops_client:
            ops_login = ops_client.post(
                "/api/v1/auth/login",
                json={"username": "ops-user", "password": "operator-pass-12345"},
                headers=WRITE | {"User-Agent": "OpsBrowser/1.0"},
            )
            assert ops_login.status_code == 200
            assert ops_login.json()["role"] == "operator"

            # Operator cannot list all users.
            assert ops_client.get("/api/v1/users").status_code == 403

            # Operator sets up and enables TOTP MFA.
            setup = ops_client.post("/api/v1/auth/mfa/setup", headers=WRITE)
            assert setup.status_code == 200
            setup_body = setup.json()
            totp_key = setup_body["secret"]
            recovery_codes = setup_body["recovery_codes"]
            assert len(recovery_codes) == 8

            bad_enable = ops_client.post(
                "/api/v1/auth/mfa/enable",
                json={"code": "000000"},
                headers=WRITE,
            )
            assert bad_enable.status_code == 401

            good_enable = ops_client.post(
                "/api/v1/auth/mfa/enable",
                json={"code": totp_code(totp_key)},
                headers=WRITE,
            )
            assert good_enable.status_code == 200
            assert good_enable.json()["enabled"] is True
            repeated = ops_client.post("/api/v1/auth/mfa/setup", headers=WRITE)
            assert repeated.status_code == 409
            assert repeated.json()["error"]["code"] == "mfa_already_enabled"
            assert ops_client.get("/api/v1/auth/mfa").json()["enabled"] is True

            # Verify master key rotation rewraps user_mfa.secret_encrypted cleanly.
            with Session(app.state.engine) as db:
                rotated = rewrap(
                    db,
                    Vault(key_v2, key_v1),
                    Vault(key_v2, key_v1, scope="password"),
                )
                db.commit()
            assert rotated >= 1
            # Update running app vault so subsequent TOTP checks use rotated key.
            app.state.ai_vault = Vault(key_v2, key_v1)

            # Sign out and verify MFA challenge on next sign-in.
            assert (
                ops_client.post("/api/v1/auth/logout", headers=WRITE).status_code == 204
            )
            challenge = ops_client.post(
                "/api/v1/auth/login",
                json={"username": "ops-user", "password": "operator-pass-12345"},
                headers=WRITE,
            )
            assert challenge.status_code == 401
            assert challenge.json()["error"]["code"] == "mfa_required"

            wrong_mfa = ops_client.post(
                "/api/v1/auth/login",
                json={
                    "username": "ops-user",
                    "password": "operator-pass-12345",
                    "totp_code": "000000",
                },
                headers=WRITE,
            )
            assert wrong_mfa.status_code == 401
            assert wrong_mfa.json()["error"]["code"] == "invalid_mfa_code"

            # Sign in with valid TOTP code.
            ok_totp = ops_client.post(
                "/api/v1/auth/login",
                json={
                    "username": "ops-user",
                    "password": "operator-pass-12345",
                    "totp_code": totp_code(totp_key),
                },
                headers=WRITE,
            )
            assert ok_totp.status_code == 200

            # Sign out and sign in with a one-time recovery code.
            assert (
                ops_client.post("/api/v1/auth/logout", headers=WRITE).status_code == 204
            )
            ok_recovery = ops_client.post(
                "/api/v1/auth/login",
                json={
                    "username": "ops-user",
                    "password": "operator-pass-12345",
                    "totp_code": recovery_codes[0],
                },
                headers=WRITE,
            )
            assert ok_recovery.status_code == 200
            assert ops_client.get("/api/v1/auth/mfa").json()["recovery_remaining"] == 7

            # Change password and verify current session stays active while new password works.
            chpw = ops_client.post(
                "/api/v1/auth/password",
                json={
                    "current_password": "operator-pass-12345",
                    "new_password": "operator-new-pass-987",
                },
                headers=WRITE,
            )
            assert chpw.status_code == 204

            # Admin sees both sessions and revokes operator's session.
            sessions = admin_client.get("/api/v1/sessions").json()
            ops_sessions = [s for s in sessions if s["username"] == "ops-user"]
            assert len(ops_sessions) == 1
            assert (
                admin_client.delete(
                    f"/api/v1/sessions/{ops_sessions[0]['id']}", headers=WRITE
                ).status_code
                == 204
            )
            assert ops_client.get("/api/v1/auth/me").status_code == 401

        # Admin resets operator MFA and verifies operator can sign in without MFA using new password.
        assert (
            admin_client.post(
                f"/api/v1/users/{ops_id}/reset-mfa", headers=WRITE
            ).status_code
            == 204
        )
        with TestClient(app, base_url="http://127.0.0.1") as ops_client2:
            after_reset = ops_client2.post(
                "/api/v1/auth/login",
                json={"username": "ops-user", "password": "operator-new-pass-987"},
                headers=WRITE,
            )
            assert after_reset.status_code == 200

        # Admin disables operator -> existing sessions revoked & login denied.
        disabled = admin_client.put(
            f"/api/v1/users/{ops_id}", json={"disabled": True}, headers=WRITE
        )
        assert disabled.status_code == 200
        assert disabled.json()["disabled"] is True
        with TestClient(app, base_url="http://127.0.0.1") as ops_client3:
            denied = ops_client3.post(
                "/api/v1/auth/login",
                json={"username": "ops-user", "password": "operator-new-pass-987"},
                headers=WRITE,
            )
            assert denied.status_code == 401
