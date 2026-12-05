import json
from time import monotonic
from urllib.parse import quote

from httpx2 import AsyncClient, Client, HTTPError

from nexus_server.problem import ApiProblem

RESPONSE_LIMIT = 4 * 1024**2
V1_CAPABILITIES = [
    "list_models",
    "load_model",
    "unload_model",
    "download_model",
    "native_chat",
    "stateful_chat",
    "reasoning",
    "mcp_integrations",
    "rich_metadata",
]
V0_CAPABILITIES = [
    "list_models",
    "native_chat",
    "rich_metadata",
]
OPENAI_CAPABILITIES = ["list_models"]
OOM_MARKERS = (
    b"out of memory",
    b"failed to allocate",
    b"cuda error: out of memory",
    b"insufficient system resources",
    b"insufficient memory",
)


def _int_or_none(value: object) -> int | None:
    if type(value) is int and 0 <= value <= 2**63 - 1:
        return value
    if isinstance(value, float) and value.is_integer() and 0 <= value <= 2**63 - 1:
        return int(value)
    return None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _bool_or_none(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _str_or_none(value: object, *, limit: int = 240) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _parse_load_config(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    return {
        "context_length": _int_or_none(raw.get("context_length")),
        "eval_batch_size": _int_or_none(raw.get("eval_batch_size")),
        "flash_attention": _bool_or_none(raw.get("flash_attention")),
        "offload_kv_cache_to_gpu": _bool_or_none(raw.get("offload_kv_cache_to_gpu")),
        "num_experts": _int_or_none(raw.get("num_experts")),
    }


def _parse_v1_models(payload: dict) -> list[dict]:
    rows = payload.get("models")
    if not isinstance(rows, list):
        raise ApiProblem(
            502,
            "lmstudio_response",
            "LM Studio did not return a valid v1 model list.",
        )
    models = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _str_or_none(row.get("key")) or _str_or_none(row.get("id"))
        if not key:
            continue
        quant = row.get("quantization")
        if isinstance(quant, dict):
            quant_name = _str_or_none(quant.get("name"), limit=64)
            bits = _float_or_none(quant.get("bits_per_weight"))
        else:
            quant_name = _str_or_none(quant, limit=64)
            bits = None
        caps = row.get("capabilities")
        vision = bool(caps.get("vision")) if isinstance(caps, dict) else False
        tool_use = (
            bool(caps.get("trained_for_tool_use")) if isinstance(caps, dict) else False
        )
        instances = []
        for entry in row.get("loaded_instances") or []:
            if not isinstance(entry, dict):
                continue
            instance_id = _str_or_none(entry.get("id")) or _str_or_none(
                entry.get("instance_id")
            )
            if not instance_id:
                continue
            config = _parse_load_config(entry.get("config"))
            instances.append(
                {
                    "id": instance_id,
                    "context_length": config["context_length"],
                    "eval_batch_size": config["eval_batch_size"],
                    "flash_attention": config["flash_attention"],
                    "offload_kv_cache_to_gpu": config["offload_kv_cache_to_gpu"],
                    "num_experts": config["num_experts"],
                }
            )
        models.append(
            {
                "key": key,
                "display_name": _str_or_none(row.get("display_name")) or key,
                "model_type": _str_or_none(row.get("type"), limit=32) or "llm",
                "publisher": _str_or_none(row.get("publisher"), limit=120),
                "format": _str_or_none(row.get("format"), limit=32),
                "architecture": _str_or_none(row.get("architecture"), limit=64),
                "params_string": _str_or_none(row.get("params_string"), limit=32),
                "quantization": quant_name,
                "bits_per_weight": bits,
                "size_bytes": _int_or_none(row.get("size_bytes")),
                "max_context_length": _int_or_none(row.get("max_context_length")),
                "vision": vision,
                "tool_use": tool_use,
                "state": "loaded" if instances else "not-loaded",
                "loaded_instances": instances,
            }
        )
    return models


def _parse_v0_models(payload: dict) -> list[dict]:
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ApiProblem(
            502,
            "lmstudio_response",
            "LM Studio did not return a valid v0 model list.",
        )
    models = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _str_or_none(row.get("id"))
        if not key:
            continue
        state = "loaded" if row.get("state") == "loaded" else "not-loaded"
        instances = (
            [
                {
                    "id": key,
                    "context_length": _int_or_none(row.get("loaded_context_length")),
                    "eval_batch_size": None,
                    "flash_attention": None,
                    "offload_kv_cache_to_gpu": None,
                    "num_experts": None,
                }
            ]
            if state == "loaded"
            else []
        )
        models.append(
            {
                "key": key,
                "display_name": key,
                "model_type": _str_or_none(row.get("type"), limit=32) or "llm",
                "publisher": _str_or_none(row.get("publisher"), limit=120),
                "format": _str_or_none(row.get("compatibility_type"), limit=32),
                "architecture": _str_or_none(row.get("arch"), limit=64),
                "params_string": None,
                "quantization": _str_or_none(row.get("quantization"), limit=64),
                "bits_per_weight": None,
                "size_bytes": None,
                "max_context_length": _int_or_none(row.get("max_context_length")),
                "vision": row.get("type") == "vlm",
                "tool_use": False,
                "state": state,
                "loaded_instances": instances,
            }
        )
    return models


def _parse_openai_models(payload: dict) -> list[dict]:
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise ApiProblem(
            502,
            "lmstudio_response",
            "LM Studio did not return a valid OpenAI-compatible model list.",
        )
    models = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _str_or_none(row.get("id"))
        if not key:
            continue
        models.append(
            {
                "key": key,
                "display_name": key,
                "model_type": "llm",
                "publisher": _str_or_none(row.get("owned_by"), limit=120),
                "format": None,
                "architecture": None,
                "params_string": None,
                "quantization": None,
                "bits_per_weight": None,
                "size_bytes": None,
                "max_context_length": None,
                "vision": False,
                "tool_use": False,
                "state": "loaded",
                "loaded_instances": [
                    {
                        "id": key,
                        "context_length": None,
                        "eval_batch_size": None,
                        "flash_attention": None,
                        "offload_kv_cache_to_gpu": None,
                        "num_experts": None,
                    }
                ],
            }
        )
    return models


class LmStudio:
    """Official LM Studio REST API adapter (native v1 with v0/OpenAI fallback)."""

    def __init__(self, client: Client, allowed: frozenset[str]):
        self.client = client
        self.allowed = allowed

    def ensure(self, base: str) -> str:
        if base not in self.allowed:
            raise ApiProblem(
                403,
                "ai_target_not_allowed",
                "The LM Studio address is outside the configured AI allowlist.",
            )
        return base

    def _headers(self, token: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _raw_call(
        self,
        method: str,
        base: str,
        path: str,
        *,
        token: str | None = None,
        payload: dict | None = None,
        allow_404: bool = False,
    ) -> tuple[int, dict]:
        url = self.ensure(base) + path
        data = bytearray()
        try:
            with self.client.stream(
                method,
                url,
                json=payload,
                headers=self._headers(token),
                follow_redirects=False,
            ) as response:
                for chunk in response.iter_bytes():
                    if len(data) + len(chunk) > RESPONSE_LIMIT:
                        raise ApiProblem(
                            502,
                            "lmstudio_response",
                            "LM Studio response exceeded 4 MiB.",
                        )
                    data.extend(chunk)
                status = response.status_code
        except HTTPError as error:
            raise ApiProblem(
                502,
                "lmstudio_unreachable",
                "The LM Studio server could not be reached.",
            ) from error

        if allow_404 and status == 404:
            return status, {}

        if not 200 <= status < 300:
            lowered = bytes(data).lower()
            if status in (401, 403):
                raise ApiProblem(
                    502,
                    "lmstudio_auth_failed",
                    f"LM Studio rejected the API token (HTTP {status}).",
                )
            if any(marker in lowered for marker in OOM_MARKERS):
                raise ApiProblem(
                    502,
                    "lmstudio_runtime_memory",
                    "LM Studio reported insufficient VRAM or system memory.",
                )
            raise ApiProblem(
                502,
                "lmstudio_rejected",
                f"LM Studio rejected the request (HTTP {status}).",
            )
        if not data:
            return status, {}
        try:
            parsed = json.loads(data)
        except ValueError as error:
            raise ApiProblem(
                502,
                "lmstudio_response",
                "LM Studio returned invalid JSON.",
            ) from error
        if not isinstance(parsed, dict):
            raise ApiProblem(
                502,
                "lmstudio_response",
                "LM Studio returned an unexpected response structure.",
            )
        return status, parsed

    def inspect(self, base: str, *, token: str | None = None) -> dict:
        started = monotonic()
        status, body = self._raw_call(
            "GET", base, "/api/v1/models", token=token, allow_404=True
        )
        if status != 404:
            models = _parse_v1_models(body)
            return {
                "api_version": "v1",
                "capabilities": list(V1_CAPABILITIES),
                "latency_ms": round((monotonic() - started) * 1000),
                "models": models,
            }
        status, body = self._raw_call(
            "GET", base, "/api/v0/models", token=token, allow_404=True
        )
        if status != 404:
            models = _parse_v0_models(body)
            return {
                "api_version": "v0",
                "capabilities": list(V0_CAPABILITIES),
                "latency_ms": round((monotonic() - started) * 1000),
                "models": models,
            }
        _, body = self._raw_call("GET", base, "/v1/models", token=token)
        models = _parse_openai_models(body)
        return {
            "api_version": "openai_compat",
            "capabilities": list(OPENAI_CAPABILITIES),
            "latency_ms": round((monotonic() - started) * 1000),
            "models": models,
        }

    def load_model(
        self,
        base: str,
        model: str,
        *,
        context_length: int | None = None,
        eval_batch_size: int | None = None,
        flash_attention: bool | None = None,
        offload_kv_cache_to_gpu: bool | None = None,
        num_experts: int | None = None,
        token: str | None = None,
    ) -> dict:
        payload: dict[str, object] = {"model": model, "echo_load_config": True}
        if context_length is not None:
            payload["context_length"] = context_length
        if eval_batch_size is not None:
            payload["eval_batch_size"] = eval_batch_size
        if flash_attention is not None:
            payload["flash_attention"] = flash_attention
        if offload_kv_cache_to_gpu is not None:
            payload["offload_kv_cache_to_gpu"] = offload_kv_cache_to_gpu
        if num_experts is not None:
            payload["num_experts"] = num_experts
        _, body = self._raw_call(
            "POST", base, "/api/v1/models/load", token=token, payload=payload
        )
        instance_id = _str_or_none(body.get("instance_id")) or model
        return {
            "model": model,
            "instance_id": instance_id,
            "status": _str_or_none(body.get("status"), limit=32) or "loaded",
            "load_time_seconds": _float_or_none(body.get("load_time_seconds")),
            "load_config": _parse_load_config(body.get("load_config")),
        }

    def unload_model(
        self, base: str, instance_id: str, *, token: str | None = None
    ) -> dict:
        _, body = self._raw_call(
            "POST",
            base,
            "/api/v1/models/unload",
            token=token,
            payload={"instance_id": instance_id},
        )
        return {
            "instance_id": _str_or_none(body.get("instance_id")) or instance_id,
        }

    def start_download(
        self,
        base: str,
        model: str,
        *,
        quantization: str | None = None,
        token: str | None = None,
    ) -> dict:
        payload: dict[str, object] = {"model": model}
        if quantization:
            payload["quantization"] = quantization
        _, body = self._raw_call(
            "POST", base, "/api/v1/models/download", token=token, payload=payload
        )
        job_id = _str_or_none(body.get("job_id"), limit=128)
        status = _str_or_none(body.get("status"), limit=32) or "downloading"
        if not job_id and status != "already_downloaded":
            raise ApiProblem(
                502,
                "lmstudio_response",
                "LM Studio did not return a download job identifier.",
            )
        return {
            "job_id": job_id or "",
            "status": status,
            "total_size_bytes": _int_or_none(body.get("total_size_bytes")),
            "downloaded_bytes": _int_or_none(body.get("downloaded_bytes")),
            "bytes_per_second": _float_or_none(body.get("bytes_per_second")),
        }

    def download_status(
        self, base: str, job_id: str, *, token: str | None = None
    ) -> dict:
        encoded = quote(job_id, safe="")
        _, body = self._raw_call(
            "GET", base, f"/api/v1/models/download/status/{encoded}", token=token
        )
        return {
            "job_id": _str_or_none(body.get("job_id"), limit=128) or job_id,
            "status": _str_or_none(body.get("status"), limit=32) or "downloading",
            "total_size_bytes": _int_or_none(body.get("total_size_bytes")),
            "downloaded_bytes": _int_or_none(body.get("downloaded_bytes")),
            "bytes_per_second": _float_or_none(body.get("bytes_per_second")),
        }

    def chat(
        self,
        base: str,
        *,
        model: str,
        prompt: str,
        system_prompt: str | None = None,
        previous_response_id: str | None = None,
        reasoning: str | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        top_k: int | None = None,
        min_p: float | None = None,
        repeat_penalty: float | None = None,
        max_output_tokens: int | None = None,
        context_length: int | None = None,
        store: bool = True,
        mcp_plugins: list[str] | None = None,
        token: str | None = None,
    ) -> dict:
        started = monotonic()
        payload: dict[str, object] = {
            "model": model,
            "input": prompt,
            "store": store,
        }
        if system_prompt:
            payload["system_prompt"] = system_prompt
        if previous_response_id:
            payload["previous_response_id"] = previous_response_id
        if reasoning:
            payload["reasoning"] = reasoning
        if temperature is not None:
            payload["temperature"] = temperature
        if top_p is not None:
            payload["top_p"] = top_p
        if top_k is not None:
            payload["top_k"] = top_k
        if min_p is not None:
            payload["min_p"] = min_p
        if repeat_penalty is not None:
            payload["repeat_penalty"] = repeat_penalty
        if max_output_tokens is not None:
            payload["max_output_tokens"] = max_output_tokens
        if context_length is not None:
            payload["context_length"] = context_length
        if mcp_plugins:
            payload["integrations"] = [
                {"type": "plugin", "id": plugin_id} for plugin_id in mcp_plugins
            ]

        status, body = self._raw_call(
            "POST", base, "/api/v1/chat", token=token, payload=payload, allow_404=True
        )
        duration_ms = round((monotonic() - started) * 1000)
        if status != 404:
            output_blocks = body.get("output")
            if not isinstance(output_blocks, list):
                raise ApiProblem(
                    502,
                    "lmstudio_response",
                    "LM Studio returned no usable chat output.",
                )
            messages: list[str] = []
            reasonings: list[str] = []
            tool_calls: list[dict] = []
            for block in output_blocks:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "message" and isinstance(block.get("content"), str):
                    messages.append(block["content"])
                elif kind == "reasoning" and isinstance(block.get("content"), str):
                    reasonings.append(block["content"])
                elif kind == "tool_call":
                    tool_calls.append(
                        {
                            "tool": _str_or_none(block.get("tool"), limit=120)
                            or "tool",
                            "provider": _str_or_none(
                                (block.get("provider_info") or {}).get("plugin_id")
                                if isinstance(block.get("provider_info"), dict)
                                else None,
                                limit=120,
                            ),
                        }
                    )
            stats = body.get("stats") if isinstance(body.get("stats"), dict) else {}
            return {
                "api_version": "v1",
                "model_instance_id": _str_or_none(body.get("model_instance_id"))
                or model,
                "response_id": _str_or_none(body.get("response_id"), limit=160),
                "content": "\n".join(messages)[:48000],
                "reasoning": "\n".join(reasonings)[:48000] if reasonings else None,
                "tool_calls": tool_calls[:32],
                "duration_ms": duration_ms,
                "stats": {
                    "input_tokens": _int_or_none(stats.get("input_tokens")),
                    "total_output_tokens": _int_or_none(
                        stats.get("total_output_tokens")
                    ),
                    "reasoning_output_tokens": _int_or_none(
                        stats.get("reasoning_output_tokens")
                    ),
                    "tokens_per_second": _float_or_none(stats.get("tokens_per_second")),
                    "time_to_first_token_seconds": _float_or_none(
                        stats.get("time_to_first_token_seconds")
                    ),
                    "model_load_time_seconds": _float_or_none(
                        stats.get("model_load_time_seconds")
                    ),
                },
            }

        # Fallback to LM Studio v0 chat completions when running LM Studio 0.3.x.
        v0_messages = []
        if system_prompt:
            v0_messages.append({"role": "system", "content": system_prompt})
        v0_messages.append({"role": "user", "content": prompt})
        v0_payload: dict[str, object] = {
            "model": model,
            "messages": v0_messages,
            "stream": False,
        }
        if temperature is not None:
            v0_payload["temperature"] = temperature
        if top_p is not None:
            v0_payload["top_p"] = top_p
        if max_output_tokens is not None:
            v0_payload["max_tokens"] = max_output_tokens
        _, body = self._raw_call(
            "POST",
            base,
            "/api/v0/chat/completions",
            token=token,
            payload=v0_payload,
        )
        duration_ms = round((monotonic() - started) * 1000)
        choices = body.get("choices") if isinstance(body, dict) else None
        content = (
            (choices[0].get("message") or {}).get("content")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict)
            else None
        )
        if not isinstance(content, str):
            raise ApiProblem(
                502,
                "lmstudio_response",
                "LM Studio returned no usable completion text.",
            )
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        stats = body.get("stats") if isinstance(body.get("stats"), dict) else {}
        return {
            "api_version": "v0",
            "model_instance_id": _str_or_none(body.get("model")) or model,
            "response_id": None,
            "content": content[:48000],
            "reasoning": None,
            "tool_calls": [],
            "duration_ms": duration_ms,
            "stats": {
                "input_tokens": _int_or_none(usage.get("prompt_tokens")),
                "total_output_tokens": _int_or_none(usage.get("completion_tokens")),
                "reasoning_output_tokens": None,
                "tokens_per_second": _float_or_none(stats.get("tokens_per_second")),
                "time_to_first_token_seconds": _float_or_none(
                    stats.get("time_to_first_token")
                ),
                "model_load_time_seconds": None,
            },
        }


class LmStudioRouter:
    """Async LM Studio compute router compatible with ComputeScheduler."""

    def __init__(self, client: AsyncClient, base: str, key: str | None):
        self.client = client
        self.base = base
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    async def call(self, path: str, *, payload: dict | None = None):
        try:
            async with self.client.stream(
                "GET" if payload is None else "POST",
                self.base + path,
                json=payload,
                headers=self.headers,
                follow_redirects=False,
            ) as response:
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > RESPONSE_LIMIT:
                        raise ApiProblem(
                            502,
                            "compute_backend_response",
                            "The backend response exceeded 4 MiB.",
                        )
                    data.extend(chunk)
                if not response.is_success:
                    if any(marker in data.lower() for marker in OOM_MARKERS):
                        raise ApiProblem(
                            502,
                            "compute_runtime_memory",
                            "The backend reported insufficient memory.",
                        )
                    raise ApiProblem(
                        502,
                        "compute_backend_rejected",
                        f"The backend rejected the request (HTTP {response.status_code}).",
                    )
        except HTTPError as error:
            raise ApiProblem(
                502,
                "compute_backend_unreachable",
                "The compute backend could not complete the request.",
            ) from error
        if not data:
            return {}
        try:
            return json.loads(data)
        except ValueError as error:
            raise ApiProblem(
                502, "compute_backend_response", "The backend returned invalid JSON."
            ) from error

    async def _v1_models(self) -> list[dict]:
        result = await self.call("/api/v1/models")
        if not isinstance(result, dict) or not isinstance(result.get("models"), list):
            raise ApiProblem(
                502,
                "compute_backend_response",
                "An LM Studio v1 model list was expected.",
            )
        return _parse_v1_models(result)

    async def model_states(self) -> dict[str, str]:
        models = await self._v1_models()
        return {
            item["key"]: "loaded" if item["loaded_instances"] else "unloaded"
            for item in models
        }

    async def load(self, model: str) -> bool:
        models = await self._v1_models()
        target = next((item for item in models if item["key"] == model), None)
        if target is None:
            raise ApiProblem(
                409,
                "compute_model_unavailable",
                "The configured model is not downloaded in LM Studio.",
            )
        if target["loaded_instances"]:
            return False
        await self.call(
            "/api/v1/models/load",
            payload={"model": model, "echo_load_config": True},
        )
        return True

    async def idle(self, model: str) -> bool:
        # Verify the LM Studio server is responsive and inspect model state.
        states = await self.model_states()
        return states.get(model) in ("loaded", "unloaded")

    async def unload(self, model: str) -> None:
        models = await self._v1_models()
        target = next((item for item in models if item["key"] == model), None)
        if target is None or not target["loaded_instances"]:
            return
        for instance in target["loaded_instances"]:
            await self.call(
                "/api/v1/models/unload",
                payload={"instance_id": instance["id"]},
            )

    async def execute(self, spec) -> dict:
        if spec.task_type == "embeddings":
            value = await self.call(
                "/v1/embeddings",
                payload={"model": spec.model, "input": spec.inputs},
            )
            data = value.get("data") if isinstance(value, dict) else None
            if (
                not isinstance(data, list)
                or len(data) != len(spec.inputs)
                or not all(
                    isinstance(row, dict) and isinstance(row.get("embedding"), list)
                    for row in data
                )
            ):
                raise ApiProblem(
                    502,
                    "compute_backend_response",
                    "The model returned no usable embeddings.",
                )
            return {"embeddings": [row["embedding"] for row in data]}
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
            choices = value.get("choices") if isinstance(value, dict) else None
            if not choices or not isinstance(
                (choices[0].get("message") or {}).get("content"), str
            ):
                raise ApiProblem(
                    502,
                    "compute_backend_response",
                    "The model returned no usable completion.",
                )
            outputs.append(choices[0]["message"]["content"][:24000])
        return {"outputs": outputs}
