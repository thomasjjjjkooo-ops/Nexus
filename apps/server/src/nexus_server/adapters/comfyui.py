import copy
import json
import re
from urllib.parse import urlencode

from httpx2 import Client, HTTPError
from websockets.sync.client import connect

from nexus_server.problem import ApiProblem

IMAGE_LIMIT = 24 * 1024**2
EVENT_TYPES = {
    "execution_start",
    "execution_cached",
    "executing",
    "executed",
    "progress",
    "execution_success",
    "execution_error",
    "execution_interrupted",
}


def image_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_entry(entry: object) -> dict | None:
    if not isinstance(entry, dict) or entry.get("type") not in ("output", "temp"):
        return None
    filename = entry.get("filename")
    folder = entry.get("subfolder", "")
    if not isinstance(filename, str) or not isinstance(folder, str):
        return None
    if (
        not filename
        or len(filename) > 255
        or len(folder) > 500
        or re.search(r"[\\:\x00-\x1f\x7f]", filename + folder)
    ):
        return None
    if (
        "/" in filename
        or filename in (".", "..")
        or (folder and any(part in ("", ".", "..") for part in folder.split("/")))
    ):
        return None
    return {"filename": filename, "subfolder": folder, "type": entry["type"]}


def history_images(history: dict) -> list[dict]:
    images = []
    for node in (history.get("outputs") or {}).values():
        if not isinstance(node, dict):
            continue
        for item in node.get("images", []):
            entry = image_entry(item)
            if entry is not None and entry not in images:
                images.append(entry)
    return images[:100]


def progress_event(message: str | bytes, prompt_id: str) -> dict | None:
    if isinstance(message, bytes):
        return None
    try:
        packet = json.loads(message)
    except ValueError:
        return None
    if not isinstance(packet, dict) or packet.get("type") not in EVENT_TYPES:
        return None
    data = packet.get("data")
    if not isinstance(data, dict) or data.get("prompt_id") != prompt_id:
        return None
    result = {"event": packet["type"]}
    if packet["type"] in ("executing", "executed", "progress"):
        node = data.get("node", data.get("display_node"))
        result["node"] = str(node)[:100] if isinstance(node, (int, str)) else None
    if packet["type"] == "executing":
        result.update(progress_value=None, progress_max=None)
    if packet["type"] == "progress":
        value, maximum = data.get("value"), data.get("max")
        if (
            type(value) is int
            and type(maximum) is int
            and 0 <= value <= maximum <= 2**31 - 1
            and maximum > 0
        ):
            result.update(progress_value=value, progress_max=maximum)
    return result


class ComfyUI:
    def __init__(self, client: Client, allowed: frozenset[str]):
        self.client = client
        self.allowed = allowed

    def ensure(self, base: str) -> str:
        if base not in self.allowed:
            raise ApiProblem(
                403,
                "ai_target_not_allowed",
                "The ComfyUI address is outside the configured AI allowlist.",
            )
        return base

    def call(self, base: str, path: str, payload: dict | None = None) -> dict | list:
        try:
            address = self.ensure(base) + path
            response = (
                self.client.get(address)
                if payload is None
                else self.client.post(address, json=payload)
            )
        except HTTPError as error:
            raise ApiProblem(
                502, "comfy_unreachable", "The ComfyUI server could not be reached."
            ) from error
        if not response.is_success:
            # Upstream errors can contain node settings and absolute storage paths.
            raise ApiProblem(
                502,
                "comfy_rejected",
                f"ComfyUI rejected the request (HTTP {response.status_code}). Check the workflow in the native editor.",
            )
        try:
            return response.json() if response.content else {}
        except ValueError as error:
            raise ApiProblem(
                502, "comfy_response", "ComfyUI returned an unexpected response."
            ) from error

    def socket(self, base: str, identity: str):
        base = self.ensure(base)
        scheme, destination = base.split("://", 1)
        ws_scheme = "wss" if scheme == "https" else "ws"
        query = urlencode({"clientId": identity})
        return connect(
            f"{ws_scheme}://{destination}/ws?{query}",
            proxy=None,
            open_timeout=5,
            close_timeout=1,
            max_size=8 * 1024**2,
        )

    def submit(self, base: str, workflow: dict, identity: str) -> str:
        result = self.call(base, "/prompt", {"prompt": workflow, "client_id": identity})
        prompt = result.get("prompt_id") if isinstance(result, dict) else None
        if not isinstance(prompt, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,80}", prompt
        ):
            raise ApiProblem(
                502, "comfy_response", "ComfyUI did not confirm a prompt identifier."
            )
        return prompt

    def history(self, base: str, prompt: str) -> dict | None:
        result = self.call(base, f"/history/{prompt}")
        item = result.get(prompt) if isinstance(result, dict) else None
        return item if isinstance(item, dict) else None

    def cancel_queued(self, base: str, prompt: str) -> None:
        queue = self.call(base, "/queue")
        pending = queue.get("queue_pending", []) if isinstance(queue, dict) else []
        if not any(
            isinstance(item, list) and len(item) > 1 and item[1] == prompt
            for item in pending
        ):
            raise ApiProblem(
                409,
                "comfy_not_queued",
                "The run is no longer waiting in the upstream queue.",
            )
        self.call(base, "/queue", {"delete": [prompt]})
        current = self.call(base, "/queue")
        running = current.get("queue_running", []) if isinstance(current, dict) else []
        if any(
            isinstance(item, list) and len(item) > 1 and item[1] == prompt
            for item in running
        ):
            raise ApiProblem(
                409, "comfy_not_queued", "The run started before it could be canceled."
            )

    def image(self, base: str, entry: dict) -> tuple[bytes, str]:
        params = image_entry(entry)
        if params is None:
            raise ApiProblem(
                404, "comfy_image_missing", "The result image is unavailable."
            )
        data = bytearray()
        try:
            with self.client.stream(
                "GET", self.ensure(base) + "/view", params=params
            ) as response:
                if not response.is_success:
                    raise ApiProblem(
                        404,
                        "comfy_image_missing",
                        "The result image is unavailable on this ComfyUI instance.",
                    )
                for chunk in response.iter_bytes():
                    if len(data) + len(chunk) > IMAGE_LIMIT:
                        raise ApiProblem(
                            413,
                            "comfy_image_large",
                            "The result exceeds the 24 MiB preview limit.",
                        )
                    data.extend(chunk)
        except HTTPError as error:
            raise ApiProblem(
                502, "comfy_unreachable", "The ComfyUI server could not be reached."
            ) from error
        raw = bytes(data)
        content_type = image_type(raw)
        if content_type is None:
            raise ApiProblem(
                415, "comfy_image_type", "This result is not a supported image."
            )
        return raw, content_type


def validate_parameter_schema(graph: dict, schema: list[dict]) -> None:
    seen: set[str] = set()
    for spec in schema:
        key = spec["key"]
        if key in seen:
            raise ValueError(f"Duplicate workflow parameter key: {key}")
        seen.add(key)
        node_id = spec["node_id"]
        input_key = spec["input_key"]
        node = graph.get(node_id)
        if not isinstance(node, dict):
            raise ValueError(f"Parameter '{key}' references unknown node '{node_id}'.")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict) or input_key not in inputs:
            raise ValueError(
                f"Parameter '{key}' references unknown input '{node_id}.{input_key}'."
            )
        if isinstance(inputs[input_key], list):
            raise ValueError(
                f"Parameter '{key}' cannot bind to node link '{node_id}.{input_key}'."
            )
        if spec["kind"] == "select" and not spec.get("options"):
            raise ValueError(f"Select parameter '{key}' must define options.")


def apply_workflow_parameters(
    graph: dict,
    schema: list[dict],
    overrides: dict[str, str | int | float | bool] | None,
) -> tuple[dict, dict[str, str | int | float | bool]]:
    patched = copy.deepcopy(graph)
    if not overrides:
        return patched, {}
    by_key = {spec["key"]: spec for spec in schema}
    unknown = [key for key in overrides if key not in by_key]
    if unknown:
        raise ApiProblem(
            422,
            "comfy_invalid_parameter",
            f"Unknown workflow parameter(s): {', '.join(sorted(unknown))}.",
        )
    resolved: dict[str, str | int | float | bool] = {}
    for key, value in overrides.items():
        spec = by_key[key]
        kind = spec["kind"]
        if kind == "bool":
            if not isinstance(value, bool):
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' expects a boolean.",
                )
            coerced: str | int | float | bool = value
        elif kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' expects an integer.",
                )
            coerced = value
        elif kind == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' expects a number.",
                )
            coerced = float(value)
        else:
            if not isinstance(value, str) or len(value) > 16384:
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' expects text under 16 KiB.",
                )
            if kind == "select" and value not in (spec.get("options") or []):
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' value is not in allowed options.",
                )
            coerced = value

        if kind in ("int", "float") and isinstance(coerced, (int, float)):
            min_val = spec.get("min_value")
            max_val = spec.get("max_value")
            if min_val is not None and coerced < min_val:
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' must be >= {min_val}.",
                )
            if max_val is not None and coerced > max_val:
                raise ApiProblem(
                    422,
                    "comfy_invalid_parameter",
                    f"Parameter '{key}' must be <= {max_val}.",
                )

        node = patched.get(spec["node_id"])
        if not isinstance(node, dict) or not isinstance(node.get("inputs"), dict):
            raise ApiProblem(
                422,
                "comfy_invalid_parameter",
                f"Parameter '{key}' target node is missing.",
            )
        if isinstance(node["inputs"].get(spec["input_key"]), list):
            raise ApiProblem(
                422,
                "comfy_invalid_parameter",
                f"Parameter '{key}' target is a node link.",
            )
        node["inputs"][spec["input_key"]] = coerced
        resolved[key] = coerced
    return patched, resolved
