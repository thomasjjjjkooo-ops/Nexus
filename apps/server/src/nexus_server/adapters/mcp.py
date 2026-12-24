import re
from contextlib import suppress
from time import monotonic
from typing import TypeGuard

from httpx2 import Client, HTTPError, Response

from nexus_server.network import gateway_json
from nexus_server.problem import ApiProblem

HEADER_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
RESERVED_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "connection",
        "content-length",
        "content-type",
        "expect",
        "host",
        "mcp-protocol-version",
        "mcp-session-id",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
SESSION_ID = re.compile(r"[!-~]{1,4096}")
PROTOCOL_VERSION = re.compile(r"[!-~]{1,40}")
MAX_TOOLS = 200
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


_EVENT_END = re.compile(rb"\r\n\r\n|\n\n|\r\r")


def validate_auth_header(name: str | None, secret: str | None) -> str | None:
    cleaned = name.strip() if name else ""
    if cleaned and (
        not HEADER_NAME_PATTERN.fullmatch(cleaned)
        or cleaned.lower() in RESERVED_HEADERS
    ):
        raise ApiProblem(
            422, "invalid_request", "Invalid MCP authentication header name."
        )
    if secret and (
        not secret.isascii() or not secret.isprintable() or secret.strip() != secret
    ):
        raise ApiProblem(
            422, "invalid_request", "Invalid MCP authentication header value."
        )
    return cleaned or None


def is_mcp_message(payload: object) -> TypeGuard[dict]:
    """Validate the MCP envelope before matching IDs or forwarding a message."""
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return False
    # A JSON boolean or floating-point value can compare equal to an integer ID.
    if "id" in payload and type(payload["id"]) not in (int, str):
        return False
    if "method" in payload:
        return (
            isinstance(payload["method"], str)
            and isinstance(payload.get("params", {}), dict)
            and "result" not in payload
            and "error" not in payload
        )
    if "id" not in payload or ("result" in payload) == ("error" in payload):
        return False
    if "result" in payload:
        return isinstance(payload["result"], dict)
    error = payload["error"]
    return (
        isinstance(error, dict)
        and type(error.get("code")) is int
        and isinstance(error.get("message"), str)
    )


def _decode_response(raw: bytes, *, sse: bool, request_id: object) -> dict | None:
    if sse:
        raw = b"\n".join(
            line[5:].lstrip(b" ")
            for line in raw.splitlines()
            if line.startswith(b"data:")
        )
        if not raw or raw == b"[DONE]":
            return None
    try:
        payload = gateway_json(raw)
    except (ValueError, RecursionError) as error:
        raise ApiProblem(
            502, "mcp_response_invalid", "MCP server did not return valid JSON-RPC."
        ) from error
    if (
        is_mcp_message(payload)
        and "method" not in payload
        and payload["id"] == request_id
    ):
        return payload
    # SSE notifications and requests can precede the response.
    return None


def _read_jsonrpc(response: Response, request_id: object) -> dict:
    sse = "text/event-stream" in response.headers.get("content-type", "").lower()
    pending = bytearray()
    total = 0
    for chunk in response.iter_bytes():
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise ApiProblem(
                502, "mcp_response_invalid", "MCP server response exceeds 2 MiB."
            )
        # A CRLF delimiter can straddle reads. Only scan the unexamined suffix.
        start = max(0, len(pending) - 3)
        pending.extend(chunk)
        if not sse:
            continue
        consumed = 0
        for boundary in _EVENT_END.finditer(pending, start):
            result = _decode_response(
                bytes(pending[consumed : boundary.start()]),
                sse=True,
                request_id=request_id,
            )
            if result is not None:
                return result
            consumed = boundary.end()
        del pending[:consumed]
    if pending:
        result = _decode_response(bytes(pending), sse=sse, request_id=request_id)
        if result is not None:
            return result
    raise ApiProblem(
        502,
        "mcp_response_invalid",
        "MCP server returned no matching JSON-RPC response.",
    )


def _extract_tools(payload: dict | None) -> list[dict[str, str]]:
    if not isinstance(payload, dict):
        return []
    result = payload.get("result")
    if not isinstance(result, dict):
        return []
    raw_tools = result.get("tools")
    if not isinstance(raw_tools, list):
        return []
    tools: list[dict[str, str]] = []
    for entry in raw_tools[:MAX_TOOLS]:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        desc = entry.get("description")
        tools.append(
            {
                "name": name.strip()[:120],
                "description": (desc.strip()[:400] if isinstance(desc, str) else ""),
            }
        )
    return tools


class McpAdapter:
    def __init__(self, client: Client, allowed_targets: frozenset[str]):
        self.client = client
        self.allowed_targets = allowed_targets

    def ensure(self, url: str) -> str:
        normalized = url.rstrip("/")
        if not any(
            normalized == base or normalized.startswith(base + "/")
            for base in self.allowed_targets
        ):
            raise ApiProblem(
                403,
                "mcp_target_not_allowed",
                "The MCP server URL is outside NEXUS_MCP_TARGETS.",
            )
        return normalized

    def _headers(
        self,
        auth_header_name: str | None,
        auth_secret: str | None,
        session_id: str | None = None,
        protocol_version: str | None = None,
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if session_id is not None:
            if not SESSION_ID.fullmatch(session_id):
                raise ApiProblem(400, "invalid_request", "Invalid MCP session ID.")
            headers["Mcp-Session-Id"] = session_id
        if protocol_version is not None:
            if not PROTOCOL_VERSION.fullmatch(protocol_version):
                raise ApiProblem(
                    400, "invalid_request", "Invalid MCP protocol version."
                )
            headers["Mcp-Protocol-Version"] = protocol_version
        auth_header_name = validate_auth_header(auth_header_name, auth_secret)
        if auth_header_name and auth_secret:
            headers[auth_header_name] = auth_secret
        return headers

    def _post_jsonrpc(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str],
    ) -> tuple[dict | None, str | None]:
        try:
            with self.client.stream(
                "POST", url, json=payload, headers=headers, follow_redirects=False
            ) as response:
                if 300 <= response.status_code < 400:
                    raise ApiProblem(
                        502,
                        "mcp_redirect_blocked",
                        "MCP server redirects are blocked for security.",
                    )
                if not response.is_success:
                    raise ApiProblem(
                        502,
                        "mcp_rejected",
                        f"MCP server rejected the request (HTTP {response.status_code}).",
                    )
                session_id = response.headers.get("mcp-session-id")
                if session_id is not None and not SESSION_ID.fullmatch(session_id):
                    raise ApiProblem(
                        502, "mcp_response_invalid", "Invalid upstream MCP session ID."
                    )
                if "id" not in payload or "method" not in payload:
                    return None, session_id
                return _read_jsonrpc(response, payload["id"]), session_id
        except HTTPError as error:
            raise ApiProblem(
                502, "mcp_unreachable", "The MCP server could not be reached."
            ) from error

    def _probe_sse(self, target: str, headers: dict[str, str], start: float) -> dict:
        # The legacy GET stream can remain open indefinitely. Inspect its headers only.
        try:
            with self.client.stream(
                "GET",
                target,
                headers={k: v for k, v in headers.items() if k != "Content-Type"},
                follow_redirects=False,
            ) as response:
                if 300 <= response.status_code < 400:
                    raise ApiProblem(
                        502,
                        "mcp_redirect_blocked",
                        "MCP server redirects are blocked for security.",
                    )
                if (
                    not response.is_success
                    or "text/event-stream"
                    not in response.headers.get("content-type", "").lower()
                ):
                    raise ApiProblem(
                        502, "mcp_rejected", "MCP server did not open an SSE stream."
                    )
        except HTTPError as error:
            raise ApiProblem(
                502, "mcp_unreachable", "The MCP server could not be reached."
            ) from error
        return {
            "status": "healthy",
            "protocol_version": None,
            "server_info": {"transport": "sse"},
            "tools": [],
            "latency_ms": max(1, int((monotonic() - start) * 1000)),
        }

    def probe(
        self,
        url: str,
        transport: str,
        auth_header_name: str | None = None,
        auth_secret: str | None = None,
    ) -> dict:
        target = self.ensure(url)
        start = monotonic()
        headers = self._headers(auth_header_name, auth_secret)

        try:
            init_body, session_id = self._post_jsonrpc(
                target,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "Nexus", "version": "1.1.0"},
                    },
                },
                headers,
            )
        except ApiProblem as error:
            if transport == "sse" and error.code == "mcp_rejected":
                return self._probe_sse(target, headers, start)
            raise

        if not init_body or "error" in init_body:
            raise ApiProblem(502, "mcp_rejected", "MCP server rejected initialization.")
        init_result = init_body.get("result")
        if not isinstance(init_result, dict) or not isinstance(
            init_result.get("protocolVersion"), str
        ):
            raise ApiProblem(
                502, "mcp_response_invalid", "Invalid MCP initialization result."
            )
        protocol_version = init_result["protocolVersion"]
        if not PROTOCOL_VERSION.fullmatch(protocol_version):
            raise ApiProblem(
                502, "mcp_response_invalid", "Invalid upstream MCP protocol version."
            )
        tools_headers = self._headers(
            auth_header_name, auth_secret, session_id, protocol_version
        )
        try:
            self._post_jsonrpc(
                target,
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                tools_headers,
            )
            tools = self._probe_tools(target, tools_headers)
        finally:
            # Only the short-lived probe owns this session. A server may refuse
            # explicit termination (405), which does not invalidate the probe.
            if session_id:
                with (
                    suppress(HTTPError),
                    self.client.stream(
                        "DELETE",
                        target,
                        headers=tools_headers,
                        follow_redirects=False,
                        timeout=3,
                    ),
                ):
                    pass
        raw_info = init_result.get("serverInfo")
        server_info = {}
        if isinstance(raw_info, dict):
            if isinstance(raw_info.get("name"), str):
                server_info["name"] = raw_info["name"][:120]
            if isinstance(raw_info.get("version"), str):
                server_info["version"] = raw_info["version"][:64]

        latency_ms = max(1, int((monotonic() - start) * 1000))
        return {
            "status": "healthy",
            "protocol_version": protocol_version,
            "server_info": server_info,
            "tools": tools,
            "latency_ms": latency_ms,
        }

    def _probe_tools(
        self, target: str, headers: dict[str, str]
    ) -> list[dict[str, str]]:
        try:
            body, _ = self._post_jsonrpc(
                target,
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                headers,
            )
            return _extract_tools(body)
        except ApiProblem:
            # Server responded to initialize even if tools/list is unsupported.
            return []

    def forward_jsonrpc(
        self,
        url: str,
        payload: dict,
        auth_header_name: str | None = None,
        auth_secret: str | None = None,
        session_id: str | None = None,
        protocol_version: str | None = None,
    ) -> tuple[dict | None, str | None]:
        target = self.ensure(url)
        headers = self._headers(
            auth_header_name, auth_secret, session_id, protocol_version
        )
        return self._post_jsonrpc(target, payload, headers)
