import json
from pathlib import Path

import httpx2 as httpx
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_server.adapters.mcp import McpAdapter
from nexus_server.admin import create_admin
from nexus_server.backup import quarantine_restored_work
from nexus_server.config import Settings
from nexus_server.db import McpClient, McpServer, build_engine
from nexus_server.main import create_app
from nexus_server.rotate_secrets import rewrap
from nexus_server.secrets import Vault

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"
WRITE = {"X-Nexus-Request": "1"}


def _setup_app(tmp_path, monkeypatch, *, key: str | None = None):
    url = f"sqlite:///{(tmp_path / 'mcp.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    engine = build_engine(url)
    admin_pw = "mcp-admin-fixture-pw"
    try:
        create_admin(engine, "mcp-admin", admin_pw)
    finally:
        engine.dispose()
    enc_key = key or Fernet.generate_key().decode("ascii")
    settings = Settings(
        url,
        ai_encryption_key=enc_key,
        mcp_targets=frozenset({"http://127.0.0.1:18931/mcp"}),
    )
    app = create_app(settings)
    return app, url, enc_key, admin_pw


def _login(client: TestClient, username: str, password: str) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
        headers=WRITE,
    )
    assert resp.status_code == 200


def test_mcp_registry_probe_gateway_rotate_and_quarantine(
    tmp_path, monkeypatch
) -> None:
    app, url, old_key, admin_pw = _setup_app(tmp_path, monkeypatch)
    seen_upstream_auth: list[str | None] = []

    def fake_mcp(request: httpx.Request) -> httpx.Response:
        seen_upstream_auth.append(request.headers.get("authorization"))
        if request.method == "DELETE":
            assert request.headers["mcp-session-id"] == "mcp-s-1"
            return httpx.Response(204)
        body = json.loads(request.content.decode("utf-8"))
        method = body.get("method")
        if method == "tools/call":
            assert request.headers["mcp-protocol-version"] == "2025-11-25"
        if method == "notifications/initialized":
            assert request.headers["mcp-session-id"] == "mcp-s-1"
            return httpx.Response(202)
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"mcp-session-id": "mcp-s-1"},
                json={
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "serverInfo": {"name": "Lab MCP", "version": "0.4.0"},
                    },
                },
            )
        if method == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {
                        "tools": [
                            {
                                "name": "search_notes",
                                "description": "Search local notes",
                            },
                        ]
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": body.get("id"),
                "result": {"echo_method": method},
            },
        )

    with TestClient(app, base_url="http://localhost") as client:
        app.state.mcp = McpAdapter(
            httpx.Client(transport=httpx.MockTransport(fake_mcp)),
            app.state.settings.mcp_targets,
        )
        _login(client, "mcp-admin", admin_pw)

        # Reject target outside NEXUS_MCP_TARGETS
        rejected = client.post(
            "/api/v1/mcp/servers",
            json={
                "name": "Disallowed",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:19999/mcp",
            },
            headers=WRITE,
        )
        assert rejected.status_code == 403
        assert rejected.json()["error"]["code"] == "mcp_target_not_allowed"

        for header, value in (
            ("Host", "fixture"),
            ("Content-Length", "fixture"),
            ("Mcp-Session-Id", "fixture"),
            ("X-Key", "abc\nvalue"),
            ("X-Key", "凭据"),
        ):
            invalid = client.post(
                "/api/v1/mcp/servers",
                json={
                    "name": "Invalid header",
                    "url": "http://127.0.0.1:18931/mcp",
                    "auth_header_name": header,
                    "auth_secret": value,
                },
                headers=WRITE,
            )
            assert invalid.status_code == 422
            assert value not in invalid.text

        # Register allowlisted server with encrypted auth header
        upstream_cred = "Bearer upstream-lab-credential"
        created = client.post(
            "/api/v1/mcp/servers",
            json={
                "name": "Lab Notes MCP",
                "transport": "streamable_http",
                "url": "http://127.0.0.1:18931/mcp",
                "auth_header_name": "Authorization",
                "auth_secret": upstream_cred,
            },
            headers=WRITE,
        )
        assert created.status_code == 201
        server = created.json()
        server_id = server["id"]
        assert server["has_auth_secret"] is True
        assert server["status"] == "unknown"

        # Probe discovers protocol version and tools
        probed = client.post(f"/api/v1/mcp/servers/{server_id}/probe", headers=WRITE)
        assert probed.status_code == 200
        probed_data = probed.json()
        assert probed_data["status"] == "healthy"
        assert probed_data["protocol_version"] == "2025-03-26"
        assert probed_data["tools"] == [
            {"name": "search_notes", "description": "Search local notes"}
        ]
        assert seen_upstream_auth[-1] == upstream_cred

        # Issue client token scoped to this server
        issued = client.post(
            "/api/v1/mcp/clients",
            json={"name": "Cursor Local", "allowed_server_ids": [server_id]},
            headers=WRITE,
        )
        assert issued.status_code == 201
        issued_data = issued.json()
        client_id = issued_data["id"]
        bearer_val = issued_data["token"]
        assert bearer_val.startswith("nxm_")

        # Gateway blocks missing token
        no_auth = client.post(
            f"/mcp/v1/{server_id}",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call"},
        )
        assert no_auth.status_code == 401

        # Gateway forwards JSON-RPC for authorized server
        invalid = client.post(
            f"/mcp/v1/{server_id}",
            headers={"Authorization": f"Bearer {bearer_val}"},
            content=b'{"jsonrpc":"2.0","method":"tools/call","id":NaN}',
        )
        assert invalid.status_code == 400
        calls = len(seen_upstream_auth)
        for fields in (
            {"method": "ping", "id": True},
            {"method": "ping", "id": None},
            {"method": "ping", "id": [1]},
            {"method": "ping", "params": 5},
            {"method": "ping", "result": {}},
            {"id": 1, "result": {}, "error": {}},
        ):
            invalid = client.post(
                f"/mcp/v1/{server_id}",
                headers={"Authorization": f"Bearer {bearer_val}"},
                json={"jsonrpc": "2.0", **fields},
            )
            assert invalid.status_code == 400
        assert len(seen_upstream_auth) == calls
        proxied = client.post(
            f"/mcp/v1/{server_id}",
            headers={
                "Authorization": f"Bearer {bearer_val}",
                "Mcp-Protocol-Version": "2025-11-25",
            },
            json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {}},
        )
        assert proxied.status_code == 200
        assert proxied.json()["result"] == {"echo_method": "tools/call"}
        notify = client.post(
            f"/mcp/v1/{server_id}",
            headers={
                "Authorization": f"Bearer {bearer_val}",
                "Mcp-Session-Id": "mcp-s-1",
            },
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notify.status_code == 202
        assert notify.content == b""
        oversized = client.post(
            f"/mcp/v1/{server_id}",
            headers={"Authorization": f"Bearer {bearer_val}"},
            content=b"x" * (2 * 1024 * 1024 + 1),
        )
        assert oversized.status_code == 413

        # Gateway rejects unauthorized server scope
        other_server_id = "99999999-9999-4999-8999-999999999999"
        forbidden = client.post(
            f"/mcp/v1/{other_server_id}",
            headers={"Authorization": f"Bearer {bearer_val}"},
            json={"jsonrpc": "2.0", "id": 8, "method": "tools/list"},
        )
        assert forbidden.status_code == 403
        assert forbidden.json()["error"]["code"] == "mcp_forbidden"

        # Issue second client for quarantine check, then revoke first client
        second = client.post(
            "/api/v1/mcp/clients",
            json={"name": "Claude Code", "allowed_server_ids": [server_id]},
            headers=WRITE,
        )
        assert second.status_code == 201
        second_bearer = second.json()["token"]

        revoked = client.post(f"/api/v1/mcp/clients/{client_id}/revoke", headers=WRITE)
        assert revoked.status_code == 200
        assert revoked.json()["revoked_at"] is not None

        after_revoke = client.post(
            f"/mcp/v1/{server_id}",
            headers={"Authorization": f"Bearer {bearer_val}"},
            json={"jsonrpc": "2.0", "id": 9, "method": "tools/list"},
        )
        assert after_revoke.status_code == 401

    # Rotate encryption key and verify McpServer secret rewrap works
    new_key = Fernet.generate_key().decode("ascii")
    engine = build_engine(url)
    try:
        with Session(engine) as db:
            count = rewrap(
                db,
                Vault(new_key, old_key),
                Vault(new_key, old_key, scope="password"),
            )
            db.commit()
            assert count == 1
        with Session(engine) as db:
            row = db.scalar(select(McpServer).where(McpServer.id == server_id))
            assert row is not None and row.auth_secret_encrypted is not None
            assert (
                Fernet(new_key.encode())
                .decrypt(row.auth_secret_encrypted.encode())
                .decode()
                == upstream_cred
            )
    finally:
        engine.dispose()

    # Backup restore quarantine revokes active mcp_clients
    quarantine_restored_work(tmp_path / "mcp.db")
    engine = build_engine(url)
    try:
        with Session(engine) as db:
            active_clients = db.scalars(
                select(McpClient).where(McpClient.revoked_at.is_(None))
            ).all()
            assert active_clients == []
    finally:
        engine.dispose()

    # Confirm second token is now rejected after quarantine
    app2 = create_app(
        Settings(
            url,
            ai_encryption_key=new_key,
            mcp_targets=frozenset({"http://127.0.0.1:18931/mcp"}),
        )
    )
    with TestClient(app2, base_url="http://localhost") as client2:
        blocked = client2.post(
            f"/mcp/v1/{server_id}",
            headers={"Authorization": f"Bearer {second_bearer}"},
            json={"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
        )
        assert blocked.status_code == 401
