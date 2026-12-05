"""Ollama native REST API adapter and async compute executor router."""

import json
from time import monotonic

from httpx2 import AsyncClient, Client, HTTPError

from nexus_server.problem import ApiProblem

OLLAMA_CAPABILITIES = (
    "list_models",
    "running_models",
    "load_model",
    "unload_model",
    "pull_model",
    "delete_model",
    "show_model",
)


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
        try:
            response = self.client.request(
                method,
                root + path,
                headers=self._headers(token),
                json=payload,
                follow_redirects=False,
            )
        except HTTPError:
            raise ApiProblem(
                502,
                "ollama_unreachable",
                "Could not reach the Ollama server.",
            ) from None
        if response.status_code in (401, 403):
            raise ApiProblem(
                502,
                "ollama_auth_failed",
                "Ollama rejected the configured credentials.",
            )
        if response.status_code >= 400:
            detail = "Ollama rejected the request."
            try:
                body = response.json()
                if isinstance(body, dict) and isinstance(body.get("error"), str):
                    detail = body["error"][:240]
            except ValueError:
                pass
            raise ApiProblem(502, "ollama_rejected", detail)
        if allow_empty and not response.content:
            return {}
        try:
            data = response.json()
        except ValueError:
            lines = [
                line.strip()
                for line in response.text.splitlines()
                if line.strip().startswith("{")
            ]
            if lines:
                try:
                    data = json.loads(lines[-1])
                except ValueError as error:
                    raise ApiProblem(
                        502, "ollama_response", "Ollama returned invalid JSON."
                    ) from error
            elif allow_empty:
                return {}
            else:
                raise ApiProblem(
                    502, "ollama_response", "Ollama returned invalid JSON."
                ) from None
        if not isinstance(data, dict):
            raise ApiProblem(
                502, "ollama_response", "Ollama returned an unexpected response."
            )
        return data

    def inspect(self, base: str, *, token: str | None = None) -> dict:
        started = monotonic()
        version_data = self._call("GET", base, "/api/version", token=token)
        tags_data = self._call("GET", base, "/api/tags", token=token)
        ps_data = self._call("GET", base, "/api/ps", token=token)
        latency_ms = round((monotonic() - started) * 1000)

        running_by_name: dict[str, dict] = {}
        for item in ps_data.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = _str_or_none(item.get("name")) or _str_or_none(item.get("model"))
            if name:
                running_by_name[name] = item

        models: list[dict] = []
        seen: set[str] = set()
        for item in tags_data.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = _str_or_none(item.get("name")) or _str_or_none(item.get("model"))
            if not name:
                continue
            seen.add(name)
            details = (
                item.get("details") if isinstance(item.get("details"), dict) else {}
            )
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
            details = (
                live.get("details") if isinstance(live.get("details"), dict) else {}
            )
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
        try:
            response = await self.client.request(
                verb,
                self.base_url + path,
                headers=headers,
                json=payload,
                follow_redirects=False,
            )
        except HTTPError as error:
            raise ApiProblem(
                502,
                "compute_backend_unreachable",
                "Could not reach the Ollama compute backend.",
            ) from error
        if response.status_code >= 400:
            detail = "The Ollama compute backend rejected the request."
            try:
                body = response.json()
                if isinstance(body, dict) and isinstance(body.get("error"), str):
                    detail = body["error"][:240]
            except ValueError:
                pass
            if "memory" in detail.lower() or "vram" in detail.lower():
                raise ApiProblem(503, "compute_runtime_memory", detail)
            raise ApiProblem(502, "compute_backend_rejected", detail)
        try:
            data = response.json()
        except ValueError as error:
            raise ApiProblem(
                502, "compute_backend_response", "The backend returned invalid JSON."
            ) from error
        if not isinstance(data, dict):
            raise ApiProblem(
                502,
                "compute_backend_response",
                "The Ollama backend returned an unexpected payload.",
            )
        return data

    async def model_states(self) -> dict[str, str]:
        tags = await self.call("/api/tags")
        ps = await self.call("/api/ps")
        loaded = {
            item.get("name") or item.get("model")
            for item in (ps.get("models") or [])
            if isinstance(item, dict)
        }
        states: dict[str, str] = {}
        for item in tags.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            if isinstance(name, str) and name:
                states[name] = "loaded" if name in loaded else "unloaded"
        for name in loaded:
            if isinstance(name, str) and name and name not in states:
                states[name] = "loaded"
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
            embeddings = value.get("embeddings")
            if (
                not isinstance(embeddings, list)
                or len(embeddings) != len(spec.inputs)
                or not all(isinstance(row, list) for row in embeddings)
            ):
                raise ApiProblem(
                    502,
                    "compute_backend_response",
                    "The Ollama model returned no usable embeddings.",
                )
            return {"embeddings": embeddings}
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
            choices = value.get("choices")
            if not isinstance(choices, list) or not choices:
                raise ApiProblem(
                    502,
                    "compute_backend_response",
                    "The Ollama model returned no usable completion.",
                )
            content = (choices[0].get("message") or {}).get("content")
            if not isinstance(content, str):
                raise ApiProblem(
                    502,
                    "compute_backend_response",
                    "The Ollama model returned no usable completion.",
                )
            outputs.append(content[:24000])
        return {"outputs": outputs}
