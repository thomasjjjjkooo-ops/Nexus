import json

import httpx2 as httpx
import pytest

from nexus_server.adapters.mcp import MAX_RESPONSE_BYTES, McpAdapter
from nexus_server.problem import ApiProblem


def _adapter(handler, targets: frozenset[str] | None = None) -> McpAdapter:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    allowed = (
        targets if targets is not None else frozenset({"http://127.0.0.1:8931/mcp"})
    )
    return McpAdapter(client, allowed)


def test_mcp_allowlist_blocks_unknown_target() -> None:
    adapter = _adapter(lambda _req: httpx.Response(200, json={}))
    with pytest.raises(ApiProblem) as exc:
        adapter.ensure("http://127.0.0.1:9999/mcp")
    assert exc.value.status == 403
    assert exc.value.code == "mcp_target_not_allowed"


def test_mcp_probe_streamable_http_json_and_tools() -> None:
    seen_headers: list[tuple[str | None, str | None]] = []
    methods = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(
            (request.headers.get("x-api-key"), request.headers.get("mcp-session-id"))
        )
        if request.headers.get("mcp-session-id"):
            assert request.headers["mcp-protocol-version"] == "2025-03-26"
        if request.method == "DELETE":
            return httpx.Response(405)
        body = json.loads(request.content.decode("utf-8"))
        methods.append(body["method"])
        if body["method"] == "initialize":
            return httpx.Response(
                200,
                headers={"mcp-session-id": "sess-42"},
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "serverInfo": {"name": "Context7", "version": "1.2.0"},
                    },
                },
            )
        if body["method"] == "notifications/initialized":
            assert "id" not in body
            return httpx.Response(202)
        if body["method"] == "tools/list":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "tools": [
                            {"name": "resolve_docs", "description": "Find docs"},
                            {"name": "query_docs", "description": "Read snippets"},
                        ]
                    },
                },
            )
        return httpx.Response(404)

    adapter = _adapter(handler)
    cred_val = "fixture-cred-value"
    result = adapter.probe(
        "http://127.0.0.1:8931/mcp",
        "streamable_http",
        "X-Api-Key",
        cred_val,
    )
    assert result["status"] == "healthy"
    assert result["protocol_version"] == "2025-03-26"
    assert result["server_info"] == {"name": "Context7", "version": "1.2.0"}
    assert len(result["tools"]) == 2
    assert result["tools"][0]["name"] == "resolve_docs"
    assert seen_headers[0] == (cred_val, None)
    assert seen_headers[1] == (cred_val, "sess-42")
    assert seen_headers[2] == (cred_val, "sess-42")
    assert seen_headers[3] == (cred_val, "sess-42")
    assert methods == ["initialize", "notifications/initialized", "tools/list"]


def test_mcp_probe_parses_sse_data_frame() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body["method"] == "notifications/initialized":
            return httpx.Response(202)
        if body["method"] == "initialize":
            frame = (
                "event: message\n"
                'data: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-03-26","serverInfo":{"name":"SSE-MCP"}}}\n\n'
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=frame.encode("utf-8"),
            )
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "ping"}]}},
        )

    adapter = _adapter(handler)
    result = adapter.probe("http://127.0.0.1:8931/mcp", "streamable_http")
    assert result["status"] == "healthy"
    assert result["server_info"]["name"] == "SSE-MCP"
    assert result["tools"] == [{"name": "ping", "description": ""}]


def test_mcp_probe_blocks_redirects() -> None:
    adapter = _adapter(
        lambda _req: httpx.Response(
            302, headers={"location": "http://169.254.169.254/latest"}
        )
    )
    with pytest.raises(ApiProblem) as exc:
        adapter.probe("http://127.0.0.1:8931/mcp", "streamable_http")
    assert exc.value.code == "mcp_redirect_blocked"


def test_mcp_probe_sse_fallback_to_get() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(405)
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=b": ok\n\n"
        )

    adapter = _adapter(handler)
    result = adapter.probe("http://127.0.0.1:8931/mcp", "sse")
    assert result["status"] == "healthy"
    assert result["server_info"] == {"transport": "sse"}


def test_mcp_forward_jsonrpc_and_invalid_header() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            headers={"mcp-session-id": "next-sess"},
            json={"jsonrpc": "2.0", "id": body["id"], "result": {"ok": True}},
        )

    adapter = _adapter(handler)
    res, sid = adapter.forward_jsonrpc(
        "http://127.0.0.1:8931/mcp",
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "ping"}},
    )
    assert res["result"] == {"ok": True}
    assert sid == "next-sess"

    with pytest.raises(ApiProblem) as exc:
        adapter.forward_jsonrpc(
            "http://127.0.0.1:8931/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            "Bad Header\r\nName",
            "val",
        )
    assert exc.value.status == 422


@pytest.mark.parametrize("value", [b"NaN", b"1e999", b'"\\ud800"'])
def test_gateway_rejects_invalid_upstream_json_values(value):
    adapter = _adapter(
        lambda _: httpx.Response(
            200, content=b'{"jsonrpc":"2.0","id":1,"result":' + value + b"}"
        )
    )
    with pytest.raises(ApiProblem) as error:
        adapter.forward_jsonrpc(
            "http://127.0.0.1:8931/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
    assert error.value.status == 502
    assert error.value.code == "mcp_response_invalid"


@pytest.mark.parametrize(
    "fields",
    [
        {"id": True, "result": {}},
        {"id": 1.0, "result": {}},
        {"id": 1, "result": {}, "error": {"code": 1, "message": "fail"}},
        {"id": 1, "error": {"code": False, "message": "fail"}},
        {"id": 1, "method": "ping", "result": {}},
    ],
)
def test_mcp_rejects_ambiguous_or_malformed_replies(fields):
    adapter = _adapter(lambda _: httpx.Response(200, json={"jsonrpc": "2.0", **fields}))
    with pytest.raises(ApiProblem) as error:
        adapter.forward_jsonrpc(
            "http://127.0.0.1:8931/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        )
    assert error.value.code == "mcp_response_invalid"


def test_mcp_streaming_stops_after_the_matching_response():
    class Events(httpx.SyncByteStream):
        def __iter__(self):
            yield b'event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\n'
            yield b'data: {"jsonrpc":"2.0","id":14,\ndata: "result":{"ok":true}}\n'
            yield b"\n"
            pytest.fail("The client waited for a persistent SSE connection to close.")

    adapter = _adapter(
        lambda _: httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, stream=Events()
        )
    )
    result, _ = adapter.forward_jsonrpc(
        "http://127.0.0.1:8931/mcp", {"jsonrpc": "2.0", "id": 14, "method": "ping"}
    )
    assert result["result"] == {"ok": True}


def test_mcp_response_limit_is_enforced_before_reading_the_rest():
    class HugeResponse(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * (MAX_RESPONSE_BYTES + 1)
            pytest.fail("Read past the response size limit.")

    adapter = _adapter(lambda _: httpx.Response(200, stream=HugeResponse()))
    with pytest.raises(ApiProblem) as error:
        adapter.probe("http://127.0.0.1:8931/mcp", "streamable_http")
    assert error.value.code == "mcp_response_invalid"


@pytest.mark.parametrize(
    "content", [b"", b"{}", b'{"error":{"message":"sensitive detail"}}']
)
def test_mcp_probe_rejects_invalid_initialization_without_echoing_details(content):
    adapter = _adapter(lambda _: httpx.Response(200, content=content))
    with pytest.raises(ApiProblem) as error:
        adapter.probe("http://127.0.0.1:8931/mcp", "streamable_http")
    assert error.value.status == 502
    assert "sensitive detail" not in error.value.message
