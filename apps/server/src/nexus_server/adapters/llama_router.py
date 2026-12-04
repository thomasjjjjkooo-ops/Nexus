import asyncio
import json
from time import monotonic

from httpx2 import AsyncClient, HTTPError

from nexus_server.problem import ApiProblem

RESPONSE_LIMIT = 4 * 1024**2


class LlamaRouter:
    """The official llama.cpp router APIs for one explicitly configured backend."""

    def __init__(self, client: AsyncClient, base: str, key: str | None):
        self.client = client
        self.base = base
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    async def call(self, path, *, payload=None, params=None):
        try:
            async with self.client.stream(
                "GET" if payload is None else "POST",
                self.base + path,
                json=payload,
                params=params,
                headers=self.headers,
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
                    oom = any(
                        marker in data.lower()
                        for marker in (
                            b"out of memory",
                            b"failed to allocate",
                            b"cuda error: out of memory",
                        )
                    )
                    if oom:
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
        try:
            return json.loads(data)
        except ValueError as error:
            raise ApiProblem(
                502, "compute_backend_response", "The backend returned invalid JSON."
            ) from error

    async def model_states(self):
        result = await self.call("/models")
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, list):
            raise ApiProblem(
                502,
                "compute_backend_response",
                "A llama.cpp router model list was expected.",
            )
        states = {}
        for row in data:
            if (
                isinstance(row, dict)
                and isinstance(row.get("id"), str)
                and isinstance(row.get("status"), dict)
            ):
                states[row["id"]] = row["status"].get("value")
        return states

    async def await_state(self, model, state):
        deadline = monotonic() + 60
        while monotonic() < deadline:
            try:
                if (await self.model_states()).get(model) == state:
                    return
            except ApiProblem:
                # A model process may be starting or draining while the router refreshes.
                pass
            await asyncio.sleep(0.35)
        raise ApiProblem(
            502,
            "compute_model_timeout",
            "The backend did not confirm the requested model state.",
        )

    async def load(self, model):
        state = (await self.model_states()).get(model)
        if state in ("loaded", "sleeping"):
            return False
        if state not in ("unloaded", "loading"):
            raise ApiProblem(
                409,
                "compute_model_unavailable",
                "The configured model is not ready in the router.",
            )
        if state == "loading":
            await self.await_state(model, "loaded")
            return False
        result = await self.call("/models/load", payload={"model": model})
        if not isinstance(result, dict) or result.get("success") is not True:
            raise ApiProblem(
                502, "compute_backend_response", "Model load was not acknowledged."
            )
        await self.await_state(model, "loaded")
        return True

    async def idle(self, model):
        state = (await self.model_states()).get(model)
        if state in ("unloaded", "sleeping"):
            return True
        if state != "loaded":
            return False
        # --slots is required for explicit confirmation that no request is active.
        slots = await self.call("/slots", params={"model": model, "autoload": "false"})
        return (
            isinstance(slots, list)
            and bool(slots)
            and all(
                isinstance(entry, dict) and entry.get("is_processing") is False
                for entry in slots
            )
        )

    async def unload(self, model):
        if not await self.idle(model):
            raise ApiProblem(
                409,
                "compute_model_busy",
                "The router has not confirmed that the model is idle.",
            )
        if (await self.model_states()).get(model) == "unloaded":
            return
        result = await self.call("/models/unload", payload={"model": model})
        if not isinstance(result, dict) or result.get("success") is not True:
            raise ApiProblem(
                502, "compute_backend_response", "Model unload was not acknowledged."
            )
        await self.await_state(model, "unloaded")

    async def execute(self, spec):
        if spec.task_type == "embeddings":
            value = await self.call(
                "/v1/embeddings",
                params={"autoload": "false"},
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
                params={"autoload": "false"},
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
