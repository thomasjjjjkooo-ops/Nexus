import asyncio
import json

import pytest
from httpx2 import AsyncClient, Client, MockTransport, Response

from nexus_server.adapters.ollama import RESPONSE_LIMIT, Ollama, OllamaRouter
from nexus_server.compute_policy import Executor, JobInput, ModelBinding, compatible
from nexus_server.problem import ApiProblem


def test_ollama_adapter_inspect_load_unload_pull_and_delete():
    running = {
        "qwen3:8b": {
            "name": "qwen3:8b",
            "size": 5_000_000_000,
            "size_vram": 4_800_000_000,
        }
    }
    tags = [
        {
            "name": "qwen3:8b",
            "size": 5_000_000_000,
            "digest": "sha256:aaa",
            "modified_at": "2026-12-06T00:00:00Z",
            "details": {
                "family": "qwen3",
                "parameter_size": "8B",
                "quantization_level": "Q4_K_M",
                "format": "gguf",
            },
        }
    ]
    seen_auth: list[str | None] = []

    def handler(request):
        seen_auth.append(request.headers.get("authorization"))
        if request.url.path == "/api/version":
            return Response(200, json={"version": "0.6.5"})
        if request.url.path == "/api/tags":
            return Response(200, json={"models": tags})
        if request.url.path == "/api/ps":
            return Response(200, json={"models": list(running.values())})
        body = json.loads(request.content.decode()) if request.content else {}
        if request.url.path == "/api/generate":
            model = body["model"]
            if body.get("keep_alive") == 0:
                running.pop(model, None)
            else:
                running[model] = {
                    "name": model,
                    "size": 5_000_000_000,
                    "size_vram": 4_500_000_000,
                }
            return Response(200, json={"done": True})
        if request.url.path == "/api/pull":
            tags.append({"name": body["model"], "size": 2_000_000_000, "details": {}})
            return Response(200, json={"status": "success"})
        if request.url.path == "/api/delete":
            tags[:] = [m for m in tags if m["name"] != body["model"]]
            return Response(200)
        return Response(404)

    base = "http://ollama.local:11434"
    fixture_auth = "ollama-bearer-token"
    with Client(transport=MockTransport(handler)) as client:
        adapter = Ollama(client, frozenset({base}))
        inspected = adapter.inspect(base, token=fixture_auth)
        assert inspected["version"] == "0.6.5"
        assert inspected["running_count"] == 1
        assert inspected["models"][0]["running"] is True
        assert inspected["models"][0]["size_vram_bytes"] == 4_800_000_000
        assert seen_auth[0] == "Bearer ollama-bearer-token"

        adapter.unload_model(base, "qwen3:8b")
        assert adapter.inspect(base)["running_count"] == 0

        adapter.load_model(base, "qwen3:8b", keep_alive="15m")
        assert adapter.inspect(base)["running_count"] == 1

        pulled = adapter.pull_model(base, "llama3.2:latest")
        assert pulled["status"] == "completed"
        assert len(adapter.inspect(base)["models"]) == 2

        adapter.delete_model(base, "llama3.2:latest")
        assert len(adapter.inspect(base)["models"]) == 1

        with pytest.raises(ApiProblem) as denied:
            adapter.inspect("http://outside.local:11434")
        assert denied.value.code == "ai_target_not_allowed"


@pytest.mark.parametrize(
    "status,content,code",
    [
        (401, b'{"error":"private text"}', "ollama_auth_failed"),
        (302, b"", "ollama_rejected"),
        (502, b'{"error":"private text"}', "ollama_rejected"),
        (200, b'{"status":"checking"}\n{"error":"private text"}', "ollama_rejected"),
        (200, b'{"models":42}', "ollama_response"),
        (200, b'{"models":[{"size":NaN}]}', "ollama_response"),
    ],
)
def test_ollama_does_not_echo_errors_or_accept_invalid_data(status, content, code):
    base = "http://ollama.local:11434"
    with Client(
        transport=MockTransport(lambda _: Response(status, content=content))
    ) as client:
        with pytest.raises(ApiProblem) as exc:
            Ollama(client, frozenset({base})).inspect(base)
    assert exc.value.code == code
    assert "private text" not in exc.value.message


def test_ollama_limits_response_and_supports_ndjson():
    base = "http://ollama.local:11434"

    def handler(request):
        if request.url.path == "/api/pull":
            return Response(200, content=b'{"status":"checking"}\n{"status":"success"}')
        return Response(200, content=b"x" * (RESPONSE_LIMIT + 1))

    with Client(transport=MockTransport(handler)) as client:
        adapter = Ollama(client, frozenset({base}))
        assert adapter.pull_model(base, "demo")["status"] == "completed"
        with pytest.raises(ApiProblem) as exc:
            adapter.inspect(base)
    assert exc.value.code == "ollama_response"


def test_ollama_router_and_compute_policy():
    executor = Executor(
        id="ollama-gpu-0",
        kind="ollama",
        compute="cpu",
        base_url="http://ollama.local:11434",
        cpu_memory_mib=8192,
        models=[
            ModelBinding(name="qwen3:8b", purpose="chat"),
            ModelBinding(name="nomic-embed-text:latest", purpose="embedding"),
        ],
    )
    chat_job = JobInput(
        task_type="llm_inference",
        compute="cpu",
        estimated_memory_mib=4096,
        model="qwen3:8b",
        inputs=["hello"],
    )
    embed_job = JobInput(
        task_type="embeddings",
        compute="cpu",
        estimated_memory_mib=1024,
        model="nomic-embed-text:latest",
        inputs=["hello world"],
    )
    assert compatible(chat_job, executor)
    assert compatible(embed_job, executor)

    loaded: set[str] = set()

    def handler(request):
        if request.url.path == "/api/tags":
            return Response(
                200,
                json={
                    "models": [
                        {"name": "qwen3:8b"},
                        {"name": "nomic-embed-text:latest"},
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return Response(200, json={"models": [{"name": m} for m in loaded]})
        body = json.loads(request.content.decode()) if request.content else {}
        if request.url.path == "/api/generate":
            if body.get("keep_alive") == 0:
                loaded.discard(body["model"])
            else:
                loaded.add(body["model"])
            return Response(200, json={"done": True})
        if request.url.path == "/api/embed":
            return Response(200, json={"embeddings": [[0.1, 0.2, 0.3]]})
        if request.url.path == "/v1/chat/completions":
            return Response(
                200,
                json={"choices": [{"message": {"content": "Hello from Ollama!"}}]},
            )
        return Response(404)

    async def exercise():
        async with AsyncClient(transport=MockTransport(handler)) as client:
            router = OllamaRouter(client, "http://ollama.local:11434")
            assert (await router.model_states())["qwen3:8b"] == "unloaded"
            assert await router.load("qwen3:8b") is True
            assert await router.load("qwen3:8b") is False
            assert await router.idle("qwen3:8b") is True
            out = await router.execute(chat_job)
            assert out == {"outputs": ["Hello from Ollama!"]}
            emb = await router.execute(embed_job)
            assert emb == {"embeddings": [[0.1, 0.2, 0.3]]}
            await router.unload("qwen3:8b")
            assert (await router.model_states())["qwen3:8b"] == "unloaded"

    asyncio.run(exercise())
