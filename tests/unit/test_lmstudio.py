import asyncio
import json
from secrets import token_urlsafe

import pytest
from httpx2 import AsyncClient, Client, MockTransport, Response

from nexus_server.adapters.lmstudio import LmStudio, LmStudioRouter
from nexus_server.compute_policy import JobInput
from nexus_server.problem import ApiProblem


def make_adapter(handler, *, allowed=("http://lms.local:1234",)):
    client = Client(transport=MockTransport(handler))
    return LmStudio(client, frozenset(allowed)), client


def test_inspect_v1_models_and_capabilities():
    seen_headers = {}

    def handler(request):
        seen_headers.update(dict(request.headers))
        assert request.url.path == "/api/v1/models"
        return Response(
            200,
            json={
                "models": [
                    {
                        "key": "qwen/qwen3-8b",
                        "display_name": "Qwen3 8B",
                        "type": "llm",
                        "publisher": "qwen",
                        "format": "gguf",
                        "architecture": "qwen3",
                        "params_string": "8B",
                        "quantization": {"name": "Q4_K_M", "bits_per_weight": 4.5},
                        "size_bytes": 5_000_000_000,
                        "max_context_length": 40960,
                        "capabilities": {
                            "vision": False,
                            "trained_for_tool_use": True,
                        },
                        "loaded_instances": [
                            {
                                "id": "qwen/qwen3-8b:1",
                                "config": {
                                    "context_length": 16384,
                                    "eval_batch_size": 512,
                                    "flash_attention": True,
                                    "offload_kv_cache_to_gpu": True,
                                },
                            }
                        ],
                    }
                ]
            },
        )

    adapter, client = make_adapter(handler)
    bearer = token_urlsafe(12)
    try:
        result = adapter.inspect("http://lms.local:1234", token=bearer)
    finally:
        client.close()

    assert seen_headers["authorization"] == f"Bearer {bearer}"
    assert result["api_version"] == "v1"
    assert "load_model" in result["capabilities"]
    assert "download_model" in result["capabilities"]
    assert len(result["models"]) == 1
    model = result["models"][0]
    assert model["key"] == "qwen/qwen3-8b"
    assert model["quantization"] == "Q4_K_M"
    assert model["bits_per_weight"] == 4.5
    assert model["tool_use"] is True
    assert model["state"] == "loaded"
    assert model["loaded_instances"][0]["id"] == "qwen/qwen3-8b:1"
    assert model["loaded_instances"][0]["flash_attention"] is True


def test_inspect_falls_back_to_v0_and_openai_compat():
    def v0_handler(request):
        if request.url.path == "/api/v1/models":
            return Response(404)
        if request.url.path == "/api/v0/models":
            return Response(
                200,
                json={
                    "data": [
                        {
                            "id": "granite-3b",
                            "type": "llm",
                            "publisher": "ibm",
                            "compatibility_type": "gguf",
                            "arch": "granite",
                            "quantization": "Q8_0",
                            "state": "loaded",
                            "max_context_length": 8192,
                            "loaded_context_length": 4096,
                        }
                    ]
                },
            )
        return Response(404)

    adapter, client = make_adapter(v0_handler)
    try:
        result = adapter.inspect("http://lms.local:1234")
    finally:
        client.close()

    assert result["api_version"] == "v0"
    assert "load_model" not in result["capabilities"]
    assert "native_chat" in result["capabilities"]
    assert result["models"][0]["loaded_instances"][0]["context_length"] == 4096

    def openai_handler(request):
        if request.url.path in ("/api/v1/models", "/api/v0/models"):
            return Response(404)
        return Response(200, json={"data": [{"id": "local-model", "owned_by": "lms"}]})

    adapter2, client2 = make_adapter(openai_handler)
    try:
        result2 = adapter2.inspect("http://lms.local:1234")
    finally:
        client2.close()

    assert result2["api_version"] == "openai_compat"
    assert result2["capabilities"] == ["list_models"]
    assert result2["models"][0]["key"] == "local-model"


def test_allowlist_auth_and_oom_errors():
    def handler(request):
        if request.url.path == "/api/v1/models/load":
            return Response(500, text="CUDA error: out of memory while loading weights")
        return Response(401, json={"error": "unauthorized"})

    adapter, client = make_adapter(handler)
    try:
        with pytest.raises(ApiProblem) as denied:
            adapter.inspect("http://untrusted.local:1234")
        assert denied.value.code == "ai_target_not_allowed"

        with pytest.raises(ApiProblem) as auth_err:
            adapter.inspect("http://lms.local:1234")
        assert auth_err.value.code == "lmstudio_auth_failed"

        with pytest.raises(ApiProblem) as oom_err:
            adapter.load_model("http://lms.local:1234", "huge-model")
        assert oom_err.value.code == "lmstudio_runtime_memory"
    finally:
        client.close()


def test_load_unload_download_and_native_chat():
    captured = []

    def handler(request):
        body = json.loads(request.content.decode()) if request.content else None
        captured.append((request.method, request.url.path, body))
        if request.url.path == "/api/v1/models/load":
            return Response(
                200,
                json={
                    "instance_id": "qwen/qwen3-8b#1",
                    "status": "loaded",
                    "load_time_seconds": 1.42,
                    "load_config": {
                        "context_length": 16384,
                        "flash_attention": True,
                        "offload_kv_cache_to_gpu": True,
                    },
                },
            )
        if request.url.path == "/api/v1/models/unload":
            return Response(200, json={"instance_id": body["instance_id"]})
        if request.url.path == "/api/v1/models/download":
            return Response(
                200,
                json={
                    "job_id": "dl-123",
                    "status": "downloading",
                    "total_size_bytes": 1000,
                },
            )
        if request.url.path == "/api/v1/models/download/status/dl-123":
            return Response(
                200,
                json={
                    "job_id": "dl-123",
                    "status": "completed",
                    "total_size_bytes": 1000,
                    "downloaded_bytes": 1000,
                    "bytes_per_second": 250.0,
                },
            )
        if request.url.path == "/api/v1/chat":
            return Response(
                200,
                json={
                    "model_instance_id": "qwen/qwen3-8b#1",
                    "response_id": "resp_abc",
                    "output": [
                        {"type": "reasoning", "content": "Thinking step."},
                        {
                            "type": "tool_call",
                            "tool": "read_file",
                            "provider_info": {"plugin_id": "mcp/fs"},
                        },
                        {"type": "message", "content": "Final answer."},
                    ],
                    "stats": {
                        "input_tokens": 18,
                        "total_output_tokens": 42,
                        "reasoning_output_tokens": 12,
                        "tokens_per_second": 64.2,
                        "time_to_first_token_seconds": 0.125,
                        "model_load_time_seconds": 0.0,
                    },
                },
            )
        return Response(404)

    adapter, client = make_adapter(handler)
    try:
        loaded = adapter.load_model(
            "http://lms.local:1234",
            "qwen/qwen3-8b",
            context_length=16384,
            flash_attention=True,
            offload_kv_cache_to_gpu=True,
        )
        assert loaded["instance_id"] == "qwen/qwen3-8b#1"
        assert loaded["load_config"]["context_length"] == 16384

        unloaded = adapter.unload_model("http://lms.local:1234", "qwen/qwen3-8b#1")
        assert unloaded["instance_id"] == "qwen/qwen3-8b#1"

        dl = adapter.start_download(
            "http://lms.local:1234", "ibm/granite-4-micro", quantization="Q4_K_M"
        )
        assert dl["job_id"] == "dl-123"
        status = adapter.download_status("http://lms.local:1234", "dl-123")
        assert status["status"] == "completed"

        chat = adapter.chat(
            "http://lms.local:1234",
            model="qwen/qwen3-8b",
            prompt="Hello",
            system_prompt="Be concise.",
            previous_response_id="resp_prev",
            reasoning="medium",
            temperature=0.3,
            mcp_plugins=["mcp/fs"],
        )
        assert chat["response_id"] == "resp_abc"
        assert chat["reasoning"] == "Thinking step."
        assert chat["content"] == "Final answer."
        assert chat["tool_calls"] == [{"tool": "read_file", "provider": "mcp/fs"}]
        assert chat["stats"]["tokens_per_second"] == 64.2
        assert captured[-1][2]["integrations"] == [{"type": "plugin", "id": "mcp/fs"}]
    finally:
        client.close()


def test_lmstudio_router_compute_lifecycle():
    state = {"loaded": False}

    def handler(request):
        body = json.loads(request.content.decode()) if request.content else None
        if request.url.path == "/api/v1/models":
            instances = [{"id": "demo-llm#1", "config": {}}] if state["loaded"] else []
            return Response(
                200,
                json={"models": [{"key": "demo-llm", "loaded_instances": instances}]},
            )
        if request.url.path == "/api/v1/models/load":
            state["loaded"] = True
            return Response(200, json={"instance_id": "demo-llm#1", "status": "loaded"})
        if request.url.path == "/api/v1/models/unload":
            assert body == {"instance_id": "demo-llm#1"}
            state["loaded"] = False
            return Response(200, json={"instance_id": "demo-llm#1"})
        if request.url.path == "/v1/chat/completions":
            return Response(
                200, json={"choices": [{"message": {"content": "LMS reply"}}]}
            )
        if request.url.path == "/v1/embeddings":
            return Response(200, json={"data": [{"embedding": [0.1, 0.2]}]})
        return Response(404)

    async def exercise():
        async with AsyncClient(transport=MockTransport(handler)) as http:
            router = LmStudioRouter(http, "http://lms.local:1234", "tok")
            assert await router.model_states() == {"demo-llm": "unloaded"}
            assert await router.load("demo-llm") is True
            assert await router.load("demo-llm") is False
            assert await router.idle("demo-llm") is True
            chat_spec = JobInput.model_validate(
                {
                    "task_type": "llm_inference",
                    "compute": "cpu",
                    "model": "demo-llm",
                    "inputs": ["hi"],
                    "estimated_memory_mib": 128,
                }
            )
            assert await router.execute(chat_spec) == {"outputs": ["LMS reply"]}
            emb_spec = JobInput.model_validate(
                {
                    "task_type": "embeddings",
                    "compute": "cpu",
                    "model": "demo-llm",
                    "inputs": ["hi"],
                    "estimated_memory_mib": 128,
                }
            )
            assert await router.execute(emb_spec) == {"embeddings": [[0.1, 0.2]]}
            await router.unload("demo-llm")
            assert await router.model_states() == {"demo-llm": "unloaded"}

    asyncio.run(exercise())
