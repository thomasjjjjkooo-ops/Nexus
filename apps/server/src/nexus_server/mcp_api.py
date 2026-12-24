from secrets import token_urlsafe
from time import time
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nexus_server.adapters.mcp import is_mcp_message, validate_auth_header
from nexus_server.applications import audit_event
from nexus_server.auth import (
    AUTH_ERRORS,
    Admin,
    require_write_header,
    token_digest,
)
from nexus_server.db import McpClient, McpServer
from nexus_server.network import WebURL, gateway_json
from nexus_server.problem import ApiProblem

router = APIRouter(prefix="/api/v1/mcp", responses=AUTH_ERRORS)
gateway_router = APIRouter(prefix="/mcp/v1")
WRITE = [Depends(require_write_header)]
MAX_REQUEST_BYTES = 2 * 1024 * 1024

Name = StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
Transport = Literal["streamable_http", "sse"]


class McpToolView(BaseModel):
    name: str
    description: str = ""


class McpServerInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    transport: Transport = "streamable_http"
    url: WebURL
    auth_header_name: str | None = Field(default=None, max_length=64)
    auth_secret: str | None = Field(default=None, max_length=4096)
    enabled: bool = True


class McpServerUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    transport: Transport = "streamable_http"
    url: WebURL
    auth_header_name: str | None = Field(default=None, max_length=64)
    auth_secret: str | None = Field(default=None, max_length=4096)
    clear_auth_secret: bool = False
    enabled: bool = True


class McpServerView(BaseModel):
    id: UUID
    name: str
    transport: Transport
    url: str
    auth_header_name: str | None
    has_auth_secret: bool
    enabled: bool
    status: str
    protocol_version: str | None
    server_info: dict[str, Any]
    tools: list[McpToolView]
    last_latency_ms: int | None
    last_error: str | None
    last_checked_at: int | None
    created_at: int
    updated_at: int


class McpServerRegistryView(BaseModel):
    allowlist: list[str]
    servers: list[McpServerView]


class McpClientInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    allowed_server_ids: list[UUID] = Field(default_factory=list, max_length=50)


class McpClientView(BaseModel):
    id: UUID
    name: str
    token_prefix: str
    allowed_server_ids: list[UUID]
    revoked_at: int | None
    last_used_at: int | None
    created_at: int


class IssuedMcpClient(McpClientView):
    token: str


def _commit(db: Session, conflict_code: str, conflict_msg: str) -> None:
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise ApiProblem(409, conflict_code, conflict_msg) from error


def _server_view(row: McpServer) -> McpServerView:
    return McpServerView(
        id=UUID(row.id),
        name=row.name,
        transport="sse" if row.transport == "sse" else "streamable_http",
        url=row.url,
        auth_header_name=row.auth_header_name,
        has_auth_secret=bool(row.auth_secret_encrypted),
        enabled=row.enabled,
        status=row.status,
        protocol_version=row.protocol_version,
        server_info=row.server_info or {},
        tools=[McpToolView.model_validate(item) for item in (row.tools or [])],
        last_latency_ms=row.last_latency_ms,
        last_error=row.last_error,
        last_checked_at=row.last_checked_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _client_view(row: McpClient) -> McpClientView:
    return McpClientView(
        id=UUID(row.id),
        name=row.name,
        token_prefix=row.token_prefix,
        allowed_server_ids=[UUID(sid) for sid in (row.allowed_server_ids or [])],
        revoked_at=row.revoked_at,
        last_used_at=row.last_used_at,
        created_at=row.created_at,
    )


def _find_server(db: Session, identity: UUID) -> McpServer:
    row = db.get(McpServer, str(identity))
    if row is None:
        raise ApiProblem(404, "mcp_server_missing", "The MCP server does not exist.")
    return row


def _find_client(db: Session, identity: UUID) -> McpClient:
    row = db.get(McpClient, str(identity))
    if row is None:
        raise ApiProblem(404, "mcp_client_missing", "The MCP client does not exist.")
    return row


@router.get("/servers", operation_id="listMcpServers")
def list_servers(request: Request, _admin: Admin) -> McpServerRegistryView:
    with Session(request.app.state.engine) as db:
        rows = db.scalars(select(McpServer).order_by(McpServer.name)).all()
    return McpServerRegistryView(
        allowlist=sorted(request.app.state.settings.mcp_targets),
        servers=[_server_view(row) for row in rows],
    )


@router.post(
    "/servers",
    operation_id="createMcpServer",
    status_code=201,
    dependencies=WRITE,
)
def create_server(
    payload: McpServerInput, request: Request, admin: Admin
) -> McpServerView:
    name = payload.name.strip()
    if not name:
        raise ApiProblem(422, "invalid_request", "MCP server name is required.")
    url = request.app.state.mcp.ensure(str(payload.url))
    header_name = validate_auth_header(payload.auth_header_name, payload.auth_secret)
    encrypted = None
    if payload.auth_secret:
        if not header_name:
            header_name = "Authorization"
        encrypted = request.app.state.ai_vault.seal(payload.auth_secret)
    now = int(time())
    row = McpServer(
        id=str(uuid4()),
        name=name,
        transport=payload.transport,
        url=url,
        auth_header_name=header_name,
        auth_secret_encrypted=encrypted,
        enabled=payload.enabled,
        status="unknown",
        server_info={},
        tools=[],
        created_at=now,
        updated_at=now,
    )
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        db.add(row)
        db.add(audit_event(admin.username, "mcp.server.create", row.name))
        _commit(db, "mcp_server_conflict", "An MCP server already uses this name.")
        return _server_view(row)


@router.put("/servers/{identity}", operation_id="updateMcpServer", dependencies=WRITE)
def update_server(
    identity: UUID, payload: McpServerUpdate, request: Request, admin: Admin
) -> McpServerView:
    name = payload.name.strip()
    if not name:
        raise ApiProblem(422, "invalid_request", "MCP server name is required.")
    url = request.app.state.mcp.ensure(str(payload.url))
    header_name = validate_auth_header(payload.auth_header_name, payload.auth_secret)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = _find_server(db, identity)
        changed = row.url != url
        reset_status = (
            changed
            or row.transport != payload.transport
            or bool(payload.auth_secret)
            or payload.clear_auth_secret
            or (
                "auth_header_name" in payload.model_fields_set
                and header_name != row.auth_header_name
            )
        )
        row.name = name
        row.transport = payload.transport
        row.url = url
        row.enabled = payload.enabled
        if payload.clear_auth_secret:
            row.auth_secret_encrypted = None
            row.auth_header_name = header_name
        elif payload.auth_secret:
            row.auth_header_name = (
                header_name or row.auth_header_name or "Authorization"
            )
            row.auth_secret_encrypted = request.app.state.ai_vault.seal(
                payload.auth_secret
            )
        else:
            if changed:
                row.auth_secret_encrypted = None
            if changed or "auth_header_name" in payload.model_fields_set:
                row.auth_header_name = header_name
        if reset_status:
            row.status = "unknown"
            row.protocol_version = row.last_error = row.last_checked_at = (
                row.last_latency_ms
            ) = None
            row.server_info = {}
            row.tools = []
        row.updated_at = int(time())
        db.add(audit_event(admin.username, "mcp.server.update", row.name))
        _commit(db, "mcp_server_conflict", "An MCP server already uses this name.")
        return _server_view(row)


@router.delete(
    "/servers/{identity}",
    operation_id="deleteMcpServer",
    status_code=204,
    dependencies=WRITE,
)
def delete_server(identity: UUID, request: Request, admin: Admin) -> Response:
    sid = str(identity)
    with Session(request.app.state.engine) as db:
        row = _find_server(db, identity)
        for client_row in db.scalars(select(McpClient)).all():
            allowed = list(client_row.allowed_server_ids or [])
            if sid in allowed:
                client_row.allowed_server_ids = [
                    item for item in allowed if item != sid
                ]
        db.add(audit_event(admin.username, "mcp.server.delete", row.name))
        db.delete(row)
        db.commit()
    return Response(status_code=204)


@router.post(
    "/servers/{identity}/probe",
    operation_id="probeMcpServer",
    dependencies=WRITE,
)
def probe_server(identity: UUID, request: Request, admin: Admin) -> McpServerView:
    with Session(request.app.state.engine) as db:
        row = _find_server(db, identity)
        url = row.url
        transport = row.transport
        header_name = row.auth_header_name
        secret_encrypted = row.auth_secret_encrypted

    decrypted = (
        request.app.state.ai_vault.open(secret_encrypted) if secret_encrypted else None
    )
    now = int(time())
    try:
        result = request.app.state.mcp.probe(url, transport, header_name, decrypted)
        status = result["status"]
        protocol_version = result["protocol_version"]
        server_info = result["server_info"]
        tools = result["tools"]
        latency_ms = result["latency_ms"]
        last_error = None
        outcome = "success"
    except ApiProblem as error:
        status = "unreachable" if error.code == "mcp_unreachable" else "error"
        protocol_version = None
        server_info = {}
        tools = []
        latency_ms = None
        last_error = error.message
        outcome = "failed"

    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = _find_server(db, identity)
        if (
            row.url,
            row.transport,
            row.auth_header_name,
            row.auth_secret_encrypted,
        ) != (url, transport, header_name, secret_encrypted):
            raise ApiProblem(
                409,
                "mcp_server_changed",
                "The server changed during the probe. Retry the probe.",
            )
        row.status = status
        row.protocol_version = protocol_version
        row.server_info = server_info
        row.tools = tools
        row.last_latency_ms = latency_ms
        row.last_error = last_error
        row.last_checked_at = now
        row.updated_at = now
        db.add(audit_event(admin.username, "mcp.server.probe", row.name, outcome))
        db.commit()
        return _server_view(row)


@router.get("/clients", operation_id="listMcpClients")
def list_clients(request: Request, _admin: Admin) -> list[McpClientView]:
    with Session(request.app.state.engine) as db:
        rows = db.scalars(select(McpClient).order_by(McpClient.created_at.desc())).all()
    return [_client_view(row) for row in rows]


@router.post(
    "/clients",
    operation_id="createMcpClient",
    status_code=201,
    dependencies=WRITE,
)
def create_client(
    payload: McpClientInput, request: Request, admin: Admin
) -> IssuedMcpClient:
    name = payload.name.strip()
    if not name:
        raise ApiProblem(422, "invalid_request", "MCP client name is required.")
    raw_token = "nxm_" + token_urlsafe(32)
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        valid_ids = {
            sid
            for sid in db.scalars(
                select(McpServer.id).where(
                    McpServer.id.in_([str(s) for s in payload.allowed_server_ids])
                )
            )
        }
        allowed = [
            str(s)
            for s in dict.fromkeys(payload.allowed_server_ids)
            if str(s) in valid_ids
        ]
        row = McpClient(
            id=str(uuid4()),
            name=name,
            token_prefix=raw_token[:12],
            token_hash=token_digest(raw_token),
            allowed_server_ids=allowed,
            created_at=now,
        )
        db.add(row)
        db.add(audit_event(admin.username, "mcp.client.create", row.name))
        _commit(db, "mcp_client_conflict", "An MCP client already uses this name.")
        base = _client_view(row)
        return IssuedMcpClient(**base.model_dump(), token=raw_token)


@router.put("/clients/{identity}", operation_id="updateMcpClient", dependencies=WRITE)
def update_client(
    identity: UUID, payload: McpClientInput, request: Request, admin: Admin
) -> McpClientView:
    name = payload.name.strip()
    if not name:
        raise ApiProblem(422, "invalid_request", "MCP client name is required.")
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = _find_client(db, identity)
        valid_ids = {
            sid
            for sid in db.scalars(
                select(McpServer.id).where(
                    McpServer.id.in_([str(s) for s in payload.allowed_server_ids])
                )
            )
        }
        row.name = name
        row.allowed_server_ids = [
            str(s)
            for s in dict.fromkeys(payload.allowed_server_ids)
            if str(s) in valid_ids
        ]
        db.add(audit_event(admin.username, "mcp.client.update", row.name))
        _commit(db, "mcp_client_conflict", "An MCP client already uses this name.")
        return _client_view(row)


@router.post(
    "/clients/{identity}/revoke",
    operation_id="revokeMcpClient",
    dependencies=WRITE,
)
def revoke_client(identity: UUID, request: Request, admin: Admin) -> McpClientView:
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = _find_client(db, identity)
        if row.revoked_at is None:
            row.revoked_at = int(time())
            db.add(audit_event(admin.username, "mcp.client.revoke", row.name))
            db.commit()
        return _client_view(row)


@router.delete(
    "/clients/{identity}",
    operation_id="deleteMcpClient",
    status_code=204,
    dependencies=WRITE,
)
def delete_client(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        row = _find_client(db, identity)
        db.add(audit_event(admin.username, "mcp.client.delete", row.name))
        db.delete(row)
        db.commit()
    return Response(status_code=204)


def _gateway_target(
    server_id: UUID, request: Request
) -> tuple[str, str | None, str | None]:
    auth_header = request.headers.get("authorization", "")
    scheme, _, token = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not token.startswith("nxm_"):
        raise ApiProblem(
            401, "mcp_unauthorized", "A valid Nexus MCP Bearer token is required."
        )
    digest = token_digest(token)
    sid = str(server_id)
    now = int(time())
    with Session(request.app.state.engine) as db:
        client_row = db.scalar(
            select(McpClient).where(
                McpClient.token_hash == digest, McpClient.revoked_at.is_(None)
            )
        )
        if client_row is None:
            raise ApiProblem(
                401, "mcp_unauthorized", "The MCP client token is invalid or revoked."
            )
        if sid not in (client_row.allowed_server_ids or []):
            raise ApiProblem(
                403,
                "mcp_forbidden",
                "This MCP client token is not authorized for the requested server.",
            )
        server_row = db.get(McpServer, sid)
        if server_row is None or not server_row.enabled:
            raise ApiProblem(
                404,
                "mcp_server_missing",
                "The requested MCP server is unavailable or disabled.",
            )
        client_row.last_used_at = now
        url = server_row.url
        header_name = server_row.auth_header_name
        encrypted = server_row.auth_secret_encrypted
        db.commit()
    return url, header_name, request.app.state.ai_vault.open(encrypted)


@gateway_router.post("/{server_id}", include_in_schema=False)
async def mcp_gateway_proxy(server_id: UUID, request: Request) -> Response:
    url, header_name, decrypted = await run_in_threadpool(
        _gateway_target, server_id, request
    )
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_REQUEST_BYTES:
            raise ApiProblem(
                413, "mcp_request_too_large", "MCP requests are limited to 2 MiB."
            )
        data.extend(chunk)
    try:
        body = gateway_json(data)
    except (ValueError, RecursionError) as error:
        raise ApiProblem(
            400, "invalid_request", "Expected a JSON-RPC 2.0 object."
        ) from error
    if not is_mcp_message(body):
        raise ApiProblem(400, "invalid_request", "Expected a JSON-RPC 2.0 object.")

    result, next_session = await run_in_threadpool(
        request.app.state.mcp.forward_jsonrpc,
        url,
        body,
        header_name,
        decrypted,
        session_id=request.headers.get("mcp-session-id"),
        protocol_version=request.headers.get("mcp-protocol-version"),
    )
    headers = {"Mcp-Session-Id": next_session} if next_session else None
    if result is None:
        return Response(status_code=202, headers=headers)
    return JSONResponse(result, headers=headers)
