"""Ollama native REST API adapter and async compute executor router."""

from time import monotonic

from httpx2 import AsyncClient, Client, HTTPError

from nexus_server.adapters.model_responses import (
    completion_text,
    embedding_vectors,
    optional_object,
)
from nexus_server.network import gateway_json
from nexus_server.problem import ApiProblem

RESPONSE_LIMIT = 4 * 1024 * 1024
OLLAMA_CAPABILITIES = (
    "list_models",
    "running_models",
    "load_model",
    "unload_model",
    "pull_model",
    "delete_model",
    "show_model",
)


def _append_chunk(data: bytearray, chunk: bytes, *, code: str) -> None:
    if len(data) + len(chunk) > RESPONSE_LIMIT:
        raise ApiProblem(502, code, "Ollama response exceeds 4 MiB.")
    data.extend(chunk)


def _decode_response(
    status: int, data: bytearray, *, compute: bool = False, allow_empty: bool = False
) -> dict:
    invalid = "compute_backend_response" if compute else "ollama_response"
    rejected = "compute_backend_rejected" if compute else "ollama_rejected"
    if not 200 <= status < 300:
        if not compute and status in (401, 403):
            raise ApiProblem(
                502, "ollama_auth_failed", "Ollama rejected the configured credentials."
            )
        if compute and (
            b"out of memory" in data.lower() or b"insufficient memory" in data.lower()
        ):
            raise ApiProblem(
                503, "compute_runtime_memory", "Ollama reported insufficient memory."
            )
        raise ApiProblem(502, rejected, f"Ollama rejected the request (HTTP {status}).")
    if allow_empty and not data.strip():
        return {}
    try:
        try:
            result = gateway_json(data)
        except ValueError:
            # Some Ollama versions send a final NDJSON status even when
            # streaming is disabled. Only accept a sequence of JSON objects.
            lines = [line for line in data.splitlines() if line.strip()]
            if len(lines) < 2:
                raise
            for line in lines:
                result = gateway_json(line)
                if not isinstance(result, dict) or "error" in result:
                    break
    except (ValueError, RecursionError) as error:
        raise ApiProblem(502, invalid, "Ollama returned invalid JSON.") from error
    if not isinstance(result, dict):
        raise ApiProblem(502, invalid, "Ollama returned an unexpected response.")
    if "error" in result:
        raise ApiProblem(502, rejected, "Ollama reported a request error.")
    return result


def _models(payload: dict) -> list[dict]:
    models = payload.get("models")
    if models is None:
        return []
    if not isinstance(models, list):
        raise ApiProblem(
            502, "ollama_response", "Ollama returned an invalid model list."
        )
    return [item for item in models if isinstance(item, dict)]


def _str_or_none(value: object, *, limit: int = 240) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text[:limit] if text else None
    return None


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


class Ollama:
    def __init__(self, client: Client, allowed_bases: frozenset[str]) -> None:
        self.client = client
        self.allowed_bases = allowed_bases

    def require_allowed(self, base: str) -> str:
        normalized = base.rstrip("/")
        if normalized not in self.allowed_bases:
            raise ApiProblem(
                403,
                "ai_target_not_allowed",
                "The Ollama base URL is not in NEXUS_AI_ALLOWED_BASES.",
            )
        return normalized

    def _headers(self, token: str | None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _call(
        self,
        method: str,
        base: str,
        path: str,
        *,
        token: str | None = None,
        payload: dict | None = None,
        allow_empty: bool = False,
    ) -> dict:
        root = self.require_allowed(base)
        data = bytearray()
        try:
            with self.client.stream(
                method,
                root + path,
                headers=self._headers(token),
                json=payload,
                follow_redirects=False,
            ) as response:
                for chunk in response.iter_bytes():
                    _append_chunk(data, chunk, code="ollama_response")
        except HTTPError:
            raise ApiProblem(
                502, "ollama_unreachable", "Could not reach the Ollama server."
            ) from None
        return _decode_response(response.status_code, data, allow_empty=allow_empty)

    def inspect(self, base: str, *, token: str | None = None) -> dict:
        started = monotonic()
        version_data = self._call("GET", base, "/api/version", token=token)
        tags_data = self._call("GET", base, "/api/tags", token=token)
        ps_data = self._call("GET", base, "/api/ps", token=token)
        latency_ms = round((monotonic() - started) * 1000)

        running_by_name: dict[str, dict] = {}
        for item in _models(ps_data):
            name = _str_or_none(item.get("name")) or _str_or_none(item.get("model"))
            if name:
                running_by_name[name] = item

        models: list[dict] = []
        seen: set[str] = set()
        for item in _models(tags_data):
            name = _str_or_none(item.get("name")) or _str_or_none(item.get("model"))
            if not name:
                continue
            seen.add(name)
            details = optional_object(item.get("details"))
            live = running_by_name.get(name)
            models.append(
                {
                    "name": name,
                    "size_bytes": _int_or_none(item.get("size")),
                    "size_vram_bytes": _int_or_none(live.get("size_vram"))
                    if live
                    else None,
                    "digest": _str_or_none(item.get("digest"), limit=128),
                    "modified_at": _str_or_none(item.get("modified_at"), limit=64),
                    "expires_at": _str_or_none(live.get("expires_at"), limit=64)
                    if live
                    else None,
                    "family": _str_or_none(details.get("family"), limit=64),
                    "parameter_size": _str_or_none(
                        details.get("parameter_size"), limit=32
                    ),
                    "quantization_level": _str_or_none(
                        details.get("quantization_level"), limit=32
                    ),
                    "format": _str_or_none(details.get("format"), limit=32),
                    "running": live is not None,
                }
            )

        for name, live in running_by_name.items():
            if name in seen:
                continue
            details = optional_object(live.get("details"))
            models.append(
                {
                    "name": name,
                    "size_bytes": _int_or_none(live.get("size")),
                    "size_vram_bytes": _int_or_none(live.get("size_vram")),
                    "digest": _str_or_none(live.get("digest"), limit=128),
                    "modified_at": None,
                    "expires_at": _str_or_none(live.get("expires_at"), limit=64),
                    "family": _str_or_none(details.get("family"), limit=64),
                    "parameter_size": _str_or_none(
                        details.get("parameter_size"), limit=32
                    ),
                    "quantization_level": _str_or_none(
                        details.get("quantization_level"), limit=32
                    ),
                    "format": _str_or_none(details.get("format"), limit=32),
                    "running": True,
                }
            )

        return {
            "version": _str_or_none(version_data.get("version"), limit=64) or "unknown",
            "capabilities": list(OLLAMA_CAPABILITIES),
            "latency_ms": latency_ms,
            "running_count": len(running_by_name),
            "models": models,
        }

    def load_model(
        self,
        base: str,
        model: str,
        *,
        keep_alive: str = "5m",
        token: str | None = None,
    ) -> dict:
        self._call(
            "POST",
            base,
            "/api/generate",
            token=token,
            payload={
                "model": model,
                "prompt": "",
                "keep_alive": keep_alive,
                "stream": False,
            },
        )
        return {"model": model, "status": "loaded", "keep_alive": keep_alive}

    def unload_model(self, base: str, model: str, *, token: str | None = None) -> dict:
        self._call(
            "POST",
            base,
            "/api/generate",
            token=token,
            payload={
                "model": model,
                "prompt": "",
                "keep_alive": 0,
                "stream": False,
            },
        )
        return {"model": model, "status": "unloaded"}

    def pull_model(self, base: str, model: str, *, token: str | None = None) -> dict:
        data = self._call(
            "POST",
            base,
            "/api/pull",
            token=token,
            payload={"model": model, "stream": False},
        )
        status_text = _str_or_none(data.get("status"), limit=120) or "success"
        return {
            "model": model,
            "status": "completed" if status_text == "success" else status_text,
            "detail": status_text,
            "total_bytes": _int_or_none(data.get("total")),
            "completed_bytes": _int_or_none(data.get("completed")),
        }

    def delete_model(self, base: str, model: str, *, token: str | None = None) -> None:
        self._call(
            "DELETE",
            base,
            "/api/delete",
            token=token,
            payload={"model": model},
            allow_empty=True,
        )


class OllamaRouter:
    """Async compute scheduler router for Ollama executors."""

    def __init__(
        self, client: AsyncClient, base_url: str, api_key: str | None = None
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    async def call(
        self, path: str, *, payload: dict | None = None, method: str | None = None
    ) -> dict:
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        verb = method or ("POST" if payload is not None else "GET")
        data = bytearray()
        try:
            async with self.client.stream(
                verb,
                self.base_url + path,
                headers=headers,
                json=payload,
                follow_redirects=False,
            ) as response:
                async for chunk in response.aiter_bytes():
                    _append_chunk(data, chunk, code="compute_backend_response")
        except HTTPError as error:
            raise ApiProblem(
                502,
                "compute_backend_unreachable",
                "Could not reach the Ollama compute backend.",
            ) from error
        return _decode_response(response.status_code, data, compute=True)

    async def model_states(self) -> dict[str, str]:
        states: dict[str, str] = {}
        for path, state in (("/api/tags", "unloaded"), ("/api/ps", "loaded")):
            for item in _models(await self.call(path)):
                name = _str_or_none(item.get("name")) or _str_or_none(item.get("model"))
                if name:
                    states[name] = state
        return states

    async def load(self, model: str) -> bool:
        states = await self.model_states()
        if model not in states:
            raise ApiProblem(
                409,
                "compute_model_unavailable",
                "The configured model is not pulled in Ollama.",
            )
        if states[model] == "loaded":
            return False
        await self.call(
            "/api/generate",
            payload={
                "model": model,
                "prompt": "",
                "keep_alive": "10m",
                "stream": False,
            },
        )
        return True

    async def idle(self, model: str) -> bool:
        states = await self.model_states()
        return states.get(model) in ("loaded", "unloaded")

    async def unload(self, model: str) -> None:
        states = await self.model_states()
        if states.get(model) != "loaded":
            return
        await self.call(
            "/api/generate",
            payload={"model": model, "prompt": "", "keep_alive": 0, "stream": False},
        )

    async def execute(self, spec) -> dict:
        if spec.task_type == "embeddings":
            value = await self.call(
                "/api/embed",
                payload={"model": spec.model, "input": spec.inputs},
            )
            return {
                "embeddings": embedding_vectors(
                    value, len(spec.inputs), native_ollama=True
                )
            }
        outputs = []
        for prompt in spec.inputs:
            value = await self.call(
                "/v1/chat/completions",
                payload={
                    "model": spec.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": spec.max_tokens,
                    "temperature": 0,
                    "stream": False,
                },
            )
            outputs.append(completion_text(value)[:24000])
        return {"outputs": outputs}
