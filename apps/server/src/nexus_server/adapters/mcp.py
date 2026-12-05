import json
import re
from time import monotonic

from httpx2 import Client, HTTPError

from nexus_server.problem import ApiProblem

HEADER_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")
MAX_TOOLS = 200
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _parse_jsonrpc_body(content_type: str, raw: bytes) -> dict | None:
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ApiProblem(
            502, "mcp_response_invalid", "MCP server response exceeds 2 MiB."
        )
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    if "text/event-stream" in content_type.lower():
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("data:"):
                payload = stripped[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    parsed = json.loads(payload)
                except ValueError:
                    continue
                if isinstance(parsed, dict) and (
                    "result" in parsed or "error" in parsed
                ):
                    return parsed
        return None
    try:
        parsed = json.loads(text)
    except ValueError as error:
        raise ApiProblem(
            502, "mcp_response_invalid", "MCP server did not return valid JSON-RPC."
        ) from error
    return parsed if isinstance(parsed, dict) else None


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
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        if auth_header_name and auth_secret:
            if not HEADER_NAME_PATTERN.fullmatch(auth_header_name):
                raise ApiProblem(
                    422, "invalid_request", "Invalid MCP authentication header name."
                )
            headers[auth_header_name] = auth_secret
        return headers

    def _post_jsonrpc(
        self,
        url: str,
        payload: dict,
        headers: dict[str, str],
    ) -> tuple[dict | None, str | None]:
        try:
            response = self.client.post(
                url,
                json=payload,
                headers=headers,
                follow_redirects=False,
            )
        except HTTPError as error:
            raise ApiProblem(
                502, "mcp_unreachable", "The MCP server could not be reached."
            ) from error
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
        parsed = _parse_jsonrpc_body(
            response.headers.get("content-type", ""), response.content
        )
        return parsed, response.headers.get("mcp-session-id")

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

        if transport == "sse":
            # Try JSON-RPC initialize first; fall back to SSE GET reachability check.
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
            except ApiProblem:
                try:
                    resp = self.client.get(
                        target,
                        headers={
                            k: v for k, v in headers.items() if k != "Content-Type"
                        },
                        follow_redirects=False,
                    )
                except HTTPError as error:
                    raise ApiProblem(
                        502, "mcp_unreachable", "The MCP server could not be reached."
                    ) from error
                if 300 <= resp.status_code < 400:
                    raise ApiProblem(
                        502,
                        "mcp_redirect_blocked",
                        "MCP server redirects are blocked for security.",
                    ) from None
                if not resp.is_success:
                    raise ApiProblem(
                        502,
                        "mcp_rejected",
                        f"MCP server returned HTTP {resp.status_code}.",
                    ) from None
                latency_ms = max(1, int((monotonic() - start) * 1000))
                return {
                    "status": "healthy",
                    "protocol_version": None,
                    "server_info": {"transport": "sse"},
                    "tools": [],
                    "latency_ms": latency_ms,
                }
        else:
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

        if isinstance(init_body, dict) and "error" in init_body:
            err = init_body.get("error")
            msg = (
                err.get("message") if isinstance(err, dict) else "MCP initialize error"
            )
            raise ApiProblem(502, "mcp_rejected", str(msg)[:200])

        init_result = (
            init_body.get("result") if isinstance(init_body, dict) else None
        ) or {}
        protocol_version = (
            str(init_result.get("protocolVersion"))[:40]
            if isinstance(init_result, dict) and init_result.get("protocolVersion")
            else None
        )
        raw_info = (
            init_result.get("serverInfo") if isinstance(init_result, dict) else None
        )
        server_info = {}
        if isinstance(raw_info, dict):
            if isinstance(raw_info.get("name"), str):
                server_info["name"] = raw_info["name"][:120]
            if isinstance(raw_info.get("version"), str):
                server_info["version"] = raw_info["version"][:64]

        tools: list[dict[str, str]] = []
        try:
            tools_headers = self._headers(auth_header_name, auth_secret, session_id)
            tools_body, _ = self._post_jsonrpc(
                target,
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                tools_headers,
            )
            tools = _extract_tools(tools_body)
        except ApiProblem:
            # Server responded to initialize even if tools/list is unsupported.
            tools = []

        latency_ms = max(1, int((monotonic() - start) * 1000))
        return {
            "status": "healthy",
            "protocol_version": protocol_version,
            "server_info": server_info,
            "tools": tools,
            "latency_ms": latency_ms,
        }

    def forward_jsonrpc(
        self,
        url: str,
        payload: dict,
        auth_header_name: str | None = None,
        auth_secret: str | None = None,
        session_id: str | None = None,
    ) -> tuple[dict, str | None]:
        target = self.ensure(url)
        headers = self._headers(auth_header_name, auth_secret, session_id)
        parsed, next_session = self._post_jsonrpc(target, payload, headers)
        return parsed or {"jsonrpc": "2.0", "result": None}, next_session
