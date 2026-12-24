import os
from base64 import urlsafe_b64encode
from dataclasses import replace
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Response
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from nexus_server.accounts import change_access, enroll
from nexus_server.adapters.oidc import proof
from nexus_server.admin import create_admin
from nexus_server.auth import COOKIE, token_digest
from nexus_server.backup import backup_key, create, restore
from nexus_server.compute_policy import JobInput
from nexus_server.compute_scheduler import empty_job
from nexus_server.config import OidcSettings, Settings
from nexus_server.db import (
    AiClientKey,
    AiProvider,
    Application,
    ApplicationPassword,
    ComputeJob,
    LoginSession,
    OidcAccount,
    User,
    build_engine,
)
from nexus_server.main import create_app
from nexus_server.oidc import COOKIE as OIDC_COOKIE
from nexus_server.problem import ApiProblem
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

SERVER = Path(__file__).resolve().parents[2] / "apps/server"
HEADERS = {"X-Nexus-Request": "1"}
ADMIN = {"username": "test-admin", "password": "test-password-24601"}
ISSUER = "https://idp.example/realm"
ORIGIN = "https://localhost"
AUTH = "/api/v1/auth"
WORK = {
    "task_type": "llm_inference",
    "compute": "cpu",
    "model": "tiny",
    "estimated_memory_mib": 256,
    "inputs": ["hello"],
}


@pytest.fixture
def instance(tmp_path, monkeypatch):
    database = tmp_path / "nexus.db"
    url = f"sqlite:///{database}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    return database, Settings(database_url=url), Config(str(SERVER / "alembic.ini"))


def app_data(name):
    return Application(
        id=str(uuid4()), name=name, kind="external", ui_url="https://service.example"
    )


def test_0007_upgrade_preserves_admin_and_jobs(instance):
    _, settings, config = instance
    command.upgrade(config, "0007")
    engine = build_engine(settings.database_url)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO users (id,username,password_hash,role) VALUES (1,'existing',?, 'administrator')",
            ("old-hash",),
        )
        conn.exec_driver_sql(
            "INSERT INTO compute_jobs (id,task_type,priority,state,spec,created_at,updated_at) VALUES "
            "('legacy','llm_inference',1,'succeeded','{}',1,1)"
        )
    command.upgrade(config, "head")
    with Session(engine) as db:
        assert not db.get(User, 1).disabled
        assert db.get(ComputeJob, "legacy").owner_id is None
    command.downgrade(config, "0007")
    assert "oidc_accounts" not in inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert (
            conn.exec_driver_sql("SELECT username FROM users").scalar_one()
            == "existing"
        )
        assert (
            conn.exec_driver_sql("SELECT state FROM compute_jobs").scalar_one()
            == "succeeded"
        )
    command.upgrade(config, "head")
    command.check(config)
    engine.dispose()


def mock_idp(provider):
    """Test-only OIDC provider. It signs real ID tokens; Docker smoke uses Keycloak."""
    provider.client.close()
    signing_key = RSAKey.generate_key(2048, auto_kid=True)
    mutable = {"subject": "one", "change": {}, "bad_origin": False, "exchanges": 0}
    authorizations = {}

    def issue(callback_location: str) -> str:
        query = {
            key: items[0]
            for key, items in parse_qs(urlsplit(callback_location).query).items()
        }
        assert query["code_challenge_method"] == "S256"
        assert query["redirect_uri"] == ORIGIN + AUTH + "/oidc/callback"
        authorizations[query["state"]] = query
        return f"{AUTH}/oidc/callback?state={query['state']}&code={query['state']}"

    def respond(request):
        path = request.url.path.rsplit("/", 1)[-1]
        if path == "openid-configuration":
            return Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": ISSUER + "/authorize",
                    "jwks_uri": ISSUER + "/keys",
                    "token_endpoint": "https://unexpected.example/token"
                    if mutable["bad_origin"]
                    else ISSUER + "/token",
                },
            )
        if path == "keys":
            return Response(200, json={"keys": [signing_key.as_dict()]})
        assert path == "token"
        form = parse_qs(request.content.decode())
        previous = authorizations.pop(form["code"][0])
        assert proof(form["code_verifier"][0]) == previous["code_challenge"]
        assert request.headers["Authorization"].startswith("Basic ")
        mutable["exchanges"] += 1
        now = int(time())
        claims = {
            "iss": ISSUER,
            "sub": mutable["subject"],
            "aud": "nexus",
            "iat": now,
            "exp": now + 600,
            "nonce": previous["nonce"],
            **mutable["change"],
        }
        token = jwt.encode(
            {"alg": "RS256", "kid": signing_key.kid}, claims, signing_key
        )
        return Response(
            200, json={"id_token": token, "access_token": "test-private-token"}
        )

    provider.client = Client(transport=MockTransport(respond))
    return mutable, issue


def test_oidc_login_enrollment_replay_role_separation_and_revocation(instance):
    _, settings, config = instance
    oidc = OidcSettings(ISSUER, ORIGIN, "nexus", token_urlsafe(24))
    app = create_app(replace(settings, secure_cookies=True, oidc=oidc))
    command.upgrade(config, "head")
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        engine = app.state.engine
        create_admin(engine, ADMIN["username"], ADMIN["password"])
        with Session(engine) as db:
            enroll(db, ISSUER, "one", "oidc-one", "developer")
            enroll(db, ISSUER, "two", "oidc-two", "developer")
            enroll(db, ISSUER, "watch", "oidc-watch", "viewer")
            enroll(db, ISSUER, "ops", "oidc-ops", "operator")
            db.commit()
        mutable, issue = mock_idp(app.state.oidc)
        assert client.get(AUTH + "/methods").json() == {"enabled": True}

        def authorize():
            start = client.get(AUTH + "/oidc/start")
            assert start.status_code == 303
            assert "SameSite=lax" in start.headers["set-cookie"]
            return issue(start.headers["location"])

        callback = authorize()
        browser = client.cookies.get(OIDC_COOKIE)
        client.cookies.clear()
        assert client.get(callback).headers["location"] == "/?oidc=failed"
        assert mutable["exchanges"] == 0
        client.cookies.set(OIDC_COOKIE, browser)
        response = client.get(callback)
        assert response.headers["location"] == "/"
        assert "Secure" in response.headers.get_list("set-cookie")[-1]
        authenticated = client.cookies.get(COOKIE)
        client.cookies.set(OIDC_COOKIE, browser)
        assert client.get(callback).headers["location"] == "/?oidc=failed"
        assert mutable["exchanges"] == 1
        assert client.get(AUTH + "/me").json() == {
            "username": "oidc-one",
            "role": "developer",
        }

        first, other, old = (empty_job(JobInput(**WORK)) for _ in range(3))
        with Session(engine) as db:
            first.owner_id = db.scalar(
                select(OidcAccount.user_id).where(OidcAccount.subject == "one")
            )
            other.owner_id = db.scalar(
                select(OidcAccount.user_id).where(OidcAccount.subject == "two")
            )
            ids = first.id, other.id, old.id
            app_id = str(uuid4())
            db.add(
                Application(
                    id=app_id,
                    name="File library",
                    kind="external",
                    ui_url="https://service.example",
                )
            )
            db.add_all([first, other, old])
            db.commit()
        assert [item["id"] for item in client.get("/api/v1/gpu/jobs").json()] == [
            ids[0]
        ]
        for job in ids[1:]:
            assert client.get(f"/api/v1/gpu/jobs/{job}").status_code == 404
            assert (
                client.post(
                    f"/api/v1/gpu/jobs/{job}/cancel", headers=HEADERS
                ).status_code
                == 404
            )
        assert (
            client.post(f"/api/v1/gpu/jobs/{ids[0]}/cancel", headers=HEADERS).json()[
                "state"
            ]
            == "canceled"
        )
        assert (
            client.post(
                "/api/v1/gpu/jobs", json={**WORK, "priority": "high"}, headers=HEADERS
            ).status_code
            == 403
        )
        assert client.get("/api/v1/ai/providers").status_code == 403
        assert client.get("/api/v1/audit").status_code == 403
        with Session(engine) as db:
            change_access(db, "oidc-one", "role", "viewer")
            db.commit()
        assert client.get(AUTH + "/me").status_code == 401
        with Session(engine) as db:
            assert db.get(LoginSession, token_digest(authenticated)) is None

        for subject, status, role in (
            ("watch", 403, "viewer"),
            ("ops", 409, "operator"),
        ):
            client.cookies.clear()
            mutable["subject"] = subject
            assert client.get(authorize()).headers["location"] == "/"
            assert client.get(AUTH + "/me").json()["role"] == role
            assert client.get("/api/v1/nodes").status_code == 200
            assert client.get("/api/v1/nodes/invitations").status_code == 403
            assert client.get("/api/v1/apps").status_code == 200
            assert (
                client.post(f"/api/v1/apps/{app_id}/stop", headers=HEADERS).status_code
                == status
            )
            assert (
                client.delete(f"/api/v1/apps/{app_id}", headers=HEADERS).status_code
                == 403
            )
            assert client.get(f"/api/v1/apps/{app_id}/logs").status_code == 403

        mutable["subject"] = "unknown"
        client.cookies.clear()
        assert client.get(authorize()).headers["location"] == "/?oidc=failed"
        assert client.get(AUTH + "/me").status_code == 401
        mutable["subject"] = "one"
        for claims in (
            {"aud": "someone-else"},
            {"nonce": token_urlsafe(32)},
            {"exp": int(time()) - 2},
        ):
            mutable["change"] = claims
            assert client.get(authorize()).headers["location"] == "/?oidc=failed"
            assert client.get(AUTH + "/me").status_code == 401
        mutable["bad_origin"] = True
        assert client.get(AUTH + "/oidc/start").status_code == 503


def test_encrypted_backup_restore_and_secret_rotation(instance, tmp_path):
    source, settings, config = instance
    command.upgrade(config, "head")
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    key = backup_key(urlsafe_b64encode(token_bytes(32)).decode())
    old = Vault(old_key)
    rotated = Vault(new_key, old_key)
    old_passwords = Vault(old_key, scope="password")
    rotating_passwords = Vault(new_key, old_key, scope="password")
    archive = tmp_path / "nexus.archive"
    replacement = tmp_path / "restored.db"
    engine = build_engine(settings.database_url)
    create_admin(engine, ADMIN["username"], ADMIN["password"])
    marker = token_urlsafe(24)
    identity = str(uuid4())
    payload = identity + ":" + marker
    with Session(engine) as db:
        db.add(app_data("Retained storage"))
        enroll(db, ISSUER, "one", "backup-viewer", "viewer")
        db.add(
            User(
                username="local-admin",
                password_hash=db.get(User, 1).password_hash,
                role="administrator",
            )
        )
        db.add(
            User(
                username="retired",
                password_hash=db.get(User, 1).password_hash,
                role="operator",
                disabled=True,
            )
        )
        db.add(
            AiClientKey(
                id=str(uuid4()),
                name="client",
                token_hash=token_digest(marker),
                created_at=1,
            )
        )
        db.add(
            AiProvider(
                id=str(uuid4()),
                name="vendor",
                kind="openai",
                credential=old.seal(marker),
            )
        )
        db.add(
            ApplicationPassword(
                id=identity,
                application="Retained storage",
                username="user",
                encrypted_password=old_passwords.seal(payload),
                updated_at=1,
            )
        )
        db.add(
            LoginSession(
                token_hash=token_digest(marker), user_id=1, expires_at=int(time()) + 600
            )
        )
        db.add(empty_job(JobInput(**WORK)))
        db.commit()
        assert rewrap(db, rotated, rotating_passwords) == 2
        db.commit()
        credential = db.scalar(select(AiProvider.credential))
        assert Vault(new_key).open(credential) == marker
        with pytest.raises(ApiProblem):
            old.open(credential)
        password = db.scalar(select(ApplicationPassword.encrypted_password))
        assert Vault(new_key, scope="password").open(password) == payload
        for incorrect_vault in (old_passwords, Vault(new_key)):
            with pytest.raises(ApiProblem):
                incorrect_vault.open(password)
    head = ScriptDirectory.from_config(config).get_current_head()
    assert create(source, archive, key) == head
    assert marker.encode() not in archive.read_bytes()
    if os.name != "nt":
        assert archive.stat().st_mode & 0o777 == 0o600
    assert restore(archive, replacement, key, config=config, verify_only=True) == head
    assert not replacement.exists()
    with pytest.raises(InvalidTag):
        restore(archive, replacement, token_bytes(32), config=config)
    assert not replacement.exists()
    assert restore(archive, replacement, key, config=config) == head
    with pytest.raises(ValueError, match="already exists"):
        restore(archive, replacement, key, config=config)
    restored = build_engine(f"sqlite:///{replacement.as_posix()}")
    try:
        with Session(restored) as db:
            assert db.scalar(select(Application.name)) == "Retained storage"
            assert db.scalar(select(LoginSession.token_hash)) is None
            assert db.scalar(select(AiClientKey.revoked_at)) is not None
            assert db.scalar(
                select(User.disabled).where(User.username == "backup-viewer")
            )
            assert (
                db.scalar(select(User.disabled).where(User.username == "local-admin"))
                is False
            )
            assert (
                db.scalar(select(User.disabled).where(User.username == "retired"))
                is True
            )
            assert db.scalar(select(ComputeJob.state)) == "interrupted"
            assert (
                Vault(new_key).open(db.scalar(select(AiProvider.credential))) == marker
            )
            assert (
                Vault(new_key, scope="password").open(
                    db.scalar(select(ApplicationPassword.encrypted_password))
                )
                == payload
            )
    finally:
        restored.dispose()
    engine.dispose()


def test_application_password_permissions_and_storage(instance):
    source, settings, config = instance
    command.upgrade(config, "0008")
    engine = build_engine(settings.database_url)
    create_admin(engine, ADMIN["username"], ADMIN["password"])
    viewer_token = token_urlsafe(32)
    with Session(engine) as db:
        db.add(app_data("Existing app"))
        db.add(User(id=2, username="viewer", role="viewer", password_hash=""))
        db.flush()
        db.add(
            LoginSession(
                token_hash=token_digest(viewer_token),
                user_id=2,
                expires_at=int(time()) + 60,
            )
        )
        db.commit()
    command.upgrade(config, "head")

    root = "/api/v1/passwords"
    marker = "  " + token_urlsafe(18) + " 密码  "
    entry = {
        "application": " Existing app ",
        "username": "operator",
        "password": marker,
    }
    app = create_app(
        replace(settings, ai_encryption_key=Fernet.generate_key().decode())
    )
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get(root).status_code == 401
        assert (
            client.post(AUTH + "/login", json=ADMIN, headers=HEADERS).status_code == 200
        )
        assert client.get(root).json() == {"enabled": True, "entries": []}
        assert client.post(root, json=entry).status_code == 403
        created = client.post(root, json=entry, headers=HEADERS)
        assert created.status_code == 201 and marker not in created.text
        metadata = created.json()
        assert set(metadata) == {"id", "application", "username", "updated_at"}
        assert metadata["application"] == "Existing app"
        path = root + "/" + metadata["id"]
        reveal = path + "/reveal"
        assert client.get(root).json()["entries"] == [metadata]
        assert client.get(reveal).status_code == 405
        assert client.post(reveal).status_code == 403
        assert client.post(reveal, headers=HEADERS).json() == {"password": marker}
        edited = client.put(
            path,
            json={"application": "Existing app", "username": "renamed"},
            headers=HEADERS,
        )
        assert edited.json()["username"] == "renamed"
        assert client.post(reveal, headers=HEADERS).json() == {"password": marker}
        assert (
            client.post(
                root, json={**entry, "application": " "}, headers=HEADERS
            ).status_code
            == 422
        )

        with TestClient(create_app(settings), base_url=ORIGIN) as viewer:
            viewer.cookies.set(COOKIE, viewer_token)
            assert viewer.get(root).status_code == 403
            assert viewer.post(reveal, headers=HEADERS).status_code == 403
            assert viewer.delete(path, headers=HEADERS).status_code == 403

        assert (
            client.post(reveal, headers=HEADERS).headers["Cache-Control"] == "no-store"
        )
        assert marker.encode() not in source.read_bytes()
        audit = client.get("/api/v1/audit").json()
        records = [event for event in audit if event["action"].startswith("password.")]
        assert {event["action"] for event in records} == {
            "password.create",
            "password.reveal",
            "password.update",
        }
        assert {event["subject"] for event in records} == {metadata["id"]}
        assert (
            client.put(
                path, json={**entry, "password": "replacement"}, headers=HEADERS
            ).status_code
            == 200
        )
        assert client.post(reveal, headers=HEADERS).json() == {
            "password": "replacement"
        }
        assert client.delete(path, headers=HEADERS).status_code == 204
        assert client.post(reveal, headers=HEADERS).status_code == 404

    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        assert (
            client.post(AUTH + "/login", json=ADMIN, headers=HEADERS).status_code == 200
        )
        assert client.get(root).json() == {"enabled": False, "entries": []}
        assert (
            client.post(root, json=entry, headers=HEADERS).json()["error"]["code"]
            == "password_vault_disabled"
        )
    command.downgrade(config, "0008")
    assert "application_passwords" not in inspect(engine).get_table_names()
    with Session(engine) as db:
        assert db.scalar(select(Application.name)) == "Existing app"
    engine.dispose()


def test_api_limits_report_retry_after_and_ignore_spoofed_forwarding(instance):
    _, settings, config = instance
    command.upgrade(config, "head")
    app = create_app(replace(settings, account_per_minute=2, api_peer_per_minute=5))
    with TestClient(app, base_url=ORIGIN) as client:
        create_admin(app.state.engine, ADMIN["username"], ADMIN["password"])
        assert (
            client.post(AUTH + "/login", json=ADMIN, headers=HEADERS).status_code == 200
        )
        assert client.get(AUTH + "/me").status_code == 200
        assert client.get("/api/v1/apps").status_code == 200
        limited = client.get("/api/v1/apps")
        assert limited.status_code == 429 and limited.headers["Retry-After"].isdigit()
        assert client.get(AUTH + "/methods").status_code == 200
        for address in ("198.51.100.10", "203.0.113.10"):
            refused = client.get(
                AUTH + "/methods", headers={"X-Forwarded-For": address}
            )
            assert refused.status_code == 429
            assert refused.json()["error"]["code"] == "api_rate_limited"
        assert client.get("/api/v1/health").status_code == 200
