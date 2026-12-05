import base64
import os
from pathlib import Path
from secrets import token_urlsafe
from time import time

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.accounts import enroll
from nexus_server.admin import create_admin
from nexus_server.auth import COOKIE, token_digest
from nexus_server.backup import create as create_backup
from nexus_server.backup import restore as restore_backup
from nexus_server.config import Settings
from nexus_server.db import LoginSession, User, build_engine
from nexus_server.main import create_app

API = "/api/v1"
WRITE = {"X-Nexus-Request": "1"}
ADMIN_ACCOUNT = {"username": "css-admin", "password": "css-test-password-123"}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'appearance.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    config = Path(__file__).resolve().parents[2] / "apps/server/alembic.ini"
    command.upgrade(Config(str(config)), "head")
    return Settings(database_url=url, monitor_interval_seconds=0)


def login_admin(client: TestClient) -> None:
    response = client.post(
        API + "/auth/login",
        json=ADMIN_ACCOUNT,
        headers=WRITE,
    )
    assert response.status_code == 200


def test_appearance_crud_public_css_audit_and_validation(settings):
    engine = build_engine(settings.database_url)
    try:
        create_admin(engine, ADMIN_ACCOUNT["username"], ADMIN_ACCOUNT["password"])
    finally:
        engine.dispose()

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        # Unauthenticated admin API rejected, but public stylesheet works
        assert client.get(API + "/appearance").status_code == 401
        initial_css = client.get(API + "/appearance/custom.css")
        assert initial_css.status_code == 200
        assert initial_css.headers["content-type"].startswith("text/css")
        assert initial_css.headers["x-content-type-options"] == "nosniff"
        assert initial_css.headers["cache-control"] == "no-store"
        assert initial_css.text == ""

        login_admin(client)

        initial = client.get(API + "/appearance")
        assert initial.status_code == 200
        initial_body = initial.json()
        assert initial_body["enabled"] is False
        assert initial_body["custom_css"] == ""
        assert initial_body["updated_at"] is None
        assert initial_body["updated_by"] is None
        assert initial_body["max_bytes"] == 65536

        # Missing write header rejected
        assert (
            client.put(
                API + "/appearance",
                json={"enabled": True, "custom_css": ":root { --accent: #1d4ed8; }"},
            ).status_code
            == 403
        )

        # Unsafe CSS rejected
        rejected = client.put(
            API + "/appearance",
            json={
                "enabled": True,
                "custom_css": '@import url("https://evil.example/x.css");',
            },
            headers=WRITE,
        )
        assert rejected.status_code == 400
        assert rejected.json()["error"]["code"] == "custom_css_invalid"

        # Save valid custom CSS
        custom_css = ":root {\n  --accent: #1d4ed8;\n}\n"
        updated = client.put(
            API + "/appearance",
            json={"enabled": True, "custom_css": custom_css},
            headers=WRITE,
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["enabled"] is True
        assert body["custom_css"] == custom_css
        assert body["updated_by"] == ADMIN_ACCOUNT["username"]
        assert body["updated_at"] is not None
        assert body["etag"] != initial_body["etag"]

        # Public stylesheet serves active CSS
        active_css = client.get(API + "/appearance/custom.css")
        assert active_css.status_code == 200
        assert active_css.text == custom_css

        # Disabling keeps saved CSS but stops serving it
        disabled = client.put(
            API + "/appearance",
            json={"enabled": False, "custom_css": custom_css},
            headers=WRITE,
        )
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert disabled.json()["custom_css"] == custom_css
        assert client.get(API + "/appearance/custom.css").text == ""

        # Reset clears CSS and disables it
        reset = client.delete(API + "/appearance", headers=WRITE)
        assert reset.status_code == 200
        assert reset.json()["enabled"] is False
        assert reset.json()["custom_css"] == ""
        assert client.get(API + "/appearance/custom.css").text == ""

        # Audit log records updates and reset
        audit = client.get(API + "/audit")
        assert audit.status_code == 200
        actions = [(entry["action"], entry["subject"]) for entry in audit.json()]
        assert ("appearance.update", "custom_css") in actions
        assert ("appearance.update", "custom_css:disabled") in actions
        assert ("appearance.reset", "custom_css") in actions


def test_appearance_rbac_blocks_non_administrators(settings):
    engine = build_engine(settings.database_url)
    try:
        create_admin(engine, ADMIN_ACCOUNT["username"], ADMIN_ACCOUNT["password"])
        with Session(engine) as db:
            for role in ("viewer", "operator", "developer"):
                enroll(
                    db,
                    "https://idp.example",
                    f"sub-{role}",
                    f"user-{role}",
                    role,
                )
            db.commit()
    finally:
        engine.dispose()

    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for role in ("viewer", "operator", "developer"):
            token = token_urlsafe(32)
            with Session(app.state.engine) as db:
                user = db.scalar(select(User).where(User.username == f"user-{role}"))
                assert user is not None
                db.add(
                    LoginSession(
                        token_hash=token_digest(token),
                        user_id=user.id,
                        expires_at=int(time()) + 3600,
                    )
                )
                db.commit()
            client.cookies.set(COOKIE, token)
            assert client.get(API + "/appearance").status_code == 403
            assert (
                client.put(
                    API + "/appearance",
                    json={"enabled": True, "custom_css": ":root { --accent: #000; }"},
                    headers=WRITE,
                ).status_code
                == 403
            )
            assert client.delete(API + "/appearance", headers=WRITE).status_code == 403
            # Non-admins still load the active public stylesheet
            assert client.get(API + "/appearance/custom.css").status_code == 200


def test_appearance_survives_encrypted_backup_and_restore(tmp_path, monkeypatch):
    source_db = tmp_path / "source.db"
    restored_db = tmp_path / "restored.db"
    archive = tmp_path / "backup.enc"
    alembic_cfg = Config(
        str(Path(__file__).resolve().parents[2] / "apps/server/alembic.ini")
    )

    source_url = f"sqlite:///{source_db.as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", source_url)
    command.upgrade(alembic_cfg, "head")
    engine = build_engine(source_url)
    try:
        create_admin(engine, ADMIN_ACCOUNT["username"], ADMIN_ACCOUNT["password"])
    finally:
        engine.dispose()

    saved_css = ":root { --accent: #b45309; }\n"
    with TestClient(
        create_app(Settings(database_url=source_url, monitor_interval_seconds=0)),
        base_url="http://127.0.0.1",
    ) as client:
        login_admin(client)
        res = client.put(
            API + "/appearance",
            json={"enabled": True, "custom_css": saved_css},
            headers=WRITE,
        )
        assert res.status_code == 200

    key = base64.urlsafe_b64decode(base64.urlsafe_b64encode(os.urandom(32)))
    head = ScriptDirectory.from_config(alembic_cfg).get_current_head()
    revision = create_backup(source_db, archive, key)
    assert revision == head
    restore_backup(archive, restored_db, key, config=alembic_cfg)

    restored_url = f"sqlite:///{restored_db.as_posix()}"
    with TestClient(
        create_app(Settings(database_url=restored_url, monitor_interval_seconds=0)),
        base_url="http://127.0.0.1",
    ) as client:
        css_response = client.get(API + "/appearance/custom.css")
        assert css_response.status_code == 200
        assert css_response.text == saved_css
