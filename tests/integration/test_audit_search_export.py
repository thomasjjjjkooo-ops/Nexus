import csv
import io
from pathlib import Path
from time import time

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from nexus_server.admin import create_admin
from nexus_server.config import Settings
from nexus_server.db import AuditEvent, build_engine
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def test_audit_search_filters_pagination_and_safe_exports(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'audit_search.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    create_admin(engine, "admin", "audit-admin-pass-123")
    now = int(time())
    with Session(engine) as db:
        db.add_all(
            [
                AuditEvent(
                    at=now - 3600,
                    actor="alice",
                    action="app.register",
                    subject="comfy-studio",
                    outcome="success",
                ),
                AuditEvent(
                    at=now - 1800,
                    actor="bob",
                    action="auth.login",
                    subject=None,
                    outcome="denied",
                ),
                AuditEvent(
                    at=now - 600,
                    actor="alice",
                    action="catalog.custom.import",
                    subject="=CMD|' /C calc'!A0",
                    outcome="success",
                ),
            ]
        )
        db.commit()
    engine.dispose()

    app = create_app(Settings(database_url=url))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "audit-admin-pass-123"},
                headers=WRITE,
            ).status_code
            == 200
        )

        # Backward-compatible /audit list still returns a flat list.
        plain = client.get("/api/v1/audit")
        assert plain.status_code == 200
        assert isinstance(plain.json(), list)
        assert len(plain.json()) >= 4

        # Filter by actor + action_prefix.
        by_actor = client.get(
            "/api/v1/audit/search",
            params={"actor": "alice", "action_prefix": "app."},
        )
        assert by_actor.status_code == 200
        body = by_actor.json()
        assert body["total"] == 1
        assert body["items"][0]["subject"] == "comfy-studio"

        # Filter by outcome + time range + keyword.
        denied = client.get(
            "/api/v1/audit/search",
            params={"outcome": "denied", "since": now - 2000, "until": now - 1000},
        )
        assert denied.status_code == 200
        assert denied.json()["total"] == 1
        assert denied.json()["items"][0]["actor"] == "bob"

        # Pagination works cleanly.
        page = client.get("/api/v1/audit/search", params={"limit": 2, "offset": 1})
        assert page.status_code == 200
        assert page.json()["total"] >= 4
        assert len(page.json()["items"]) == 2

        # CSV export neutralizes spreadsheet formula injection and logs audit.export.
        csv_res = client.get(
            "/api/v1/audit/export",
            params={"format": "csv", "action_prefix": "catalog."},
        )
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.headers["content-type"]
        assert "nexus-audit.csv" in csv_res.headers["content-disposition"]
        rows = list(csv.DictReader(io.StringIO(csv_res.text)))
        assert len(rows) == 1
        assert rows[0]["subject"] == "'=CMD|' /C calc'!A0"

        # JSON export returns structured array.
        json_res = client.get(
            "/api/v1/audit/export", params={"format": "json", "actor": "alice"}
        )
        assert json_res.status_code == 200
        assert "application/json" in json_res.headers["content-type"]
        exported = json_res.json()
        assert len(exported) == 2

        # audit.export actions were recorded.
        audit_actions = [item["action"] for item in client.get("/api/v1/audit").json()]
        assert "audit.export" in audit_actions
