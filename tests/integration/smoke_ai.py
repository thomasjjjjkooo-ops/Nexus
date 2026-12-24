"""Exercise Phase 3 with pinned images and disposable Docker Compose resources."""

import base64
import hashlib
import json
import os
import secrets
import shutil
import struct
import subprocess
from http.cookiejar import CookieJar
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from smoke_compose import ROOT, wait_for
from websockets.sync.client import connect

INFERENCE = (
    "ghcr.io/ggml-org/llama.cpp:server-b12949"
    "@sha256:df64ba4823d816624f4e14e6e79da6d1f876925905a7a4fb72a1ec868d5b5959"
)
MODEL_DIGEST = "bcc3af2849ad6095af57e9b5cd43775256efdc66e306acb529172f92d0c04b03"
MODEL = "smollm-local"
PROJECT_PREFIX = "nexus-ai-smoke-"
GRAPH = {
    "1": {
        "class_type": "EmptyImage",
        "inputs": {"width": 64, "height": 48, "batch_size": 1, "color": 1562214},
    },
    "2": {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": "NexusSmoke", "images": ["1", 0]},
    },
}


def fixture(directory: Path, model: Path, inference_key: str) -> Path:
    key = directory / "upstream.key"
    # The Linux router reads each line verbatim, including a Windows CR.
    key.write_text(inference_key + "\n", encoding="ascii", newline="\n")
    key.chmod(0o444)
    override = directory / "compose.fixture.yaml"
    override.write_text(
        json.dumps(
            {
                "services": {
                    "inference": {
                        "image": INFERENCE,
                        "command": [
                            "--host",
                            "0.0.0.0",  # noqa: S104 - private Compose network
                            "--port",
                            "8080",
                            "--model",
                            "/fixtures/smollm.gguf",
                            "--alias",
                            "smollm",
                            "--n-gpu-layers",
                            "0",
                            "--threads",
                            "2",
                            "--ctx-size",
                            "2048",
                            "--parallel",
                            "1",
                            "--api-key-file",
                            "/fixtures/upstream.key",
                        ],
                        "volumes": [
                            f"{model}:/fixtures/smollm.gguf:ro",
                            f"{key}:/fixtures/upstream.key:ro",
                        ],
                    }
                }
            }
        )
    )
    return override


def smoke(directory: Path, model_file: Path) -> dict:
    docker = shutil.which("docker")
    node = shutil.which("node")
    if not docker or not node:
        raise RuntimeError("Docker CLI and Node.js 24 must be available on PATH.")
    upstream_key = secrets.token_hex(24)
    open_webui_admin = secrets.token_urlsafe(24)
    admin = {"username": "ai-smoke", "password": secrets.token_urlsafe(24)}
    environment = {
        **os.environ,
        **{
            f"NEXUS_{name}_PORT": "0"
            for name in ("API", "WEB", "COMFY", "TAVERN", "OPENWEBUI", "CODE")
        },
        "NEXUS_AI_ALLOWED_BASES": "http://inference:8080/v1,http://comfyui:8188",
        "NEXUS_AI_ENCRYPTION_KEY": base64.urlsafe_b64encode(
            secrets.token_bytes(32)
        ).decode(),
        "NEXUS_LITELLM_KEY": "sk-" + secrets.token_hex(24),
        "NEXUS_LITELLM_SALT_KEY": "sk-" + secrets.token_hex(24),
        "NEXUS_LITELLM_DB_PASSWORD": secrets.token_hex(24),
        "NEXUS_OPENWEBUI_ADMIN_EMAIL": "smoke@example.com",
        "NEXUS_OPENWEBUI_ADMIN_PASSWORD": open_webui_admin,
        "NEXUS_OPENWEBUI_GATEWAY_KEY": "",
        "NEXUS_CODE_GATEWAY_KEY": "",
    }
    private = [
        upstream_key,
        open_webui_admin,
        admin["password"],
        *(
            environment[name]
            for name in (
                "NEXUS_AI_ENCRYPTION_KEY",
                "NEXUS_LITELLM_KEY",
                "NEXUS_LITELLM_SALT_KEY",
                "NEXUS_LITELLM_DB_PASSWORD",
            )
        ),
    ]
    project = PROJECT_PREFIX + secrets.token_hex(4)
    override = fixture(directory, model_file, upstream_key)
    jar = CookieJar()
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(jar))

    def redact(value):
        for secret in private:
            value = value.replace(secret, "[redacted]")
        return value

    def compose(*args, input_text=None, check=True):
        result = subprocess.run(  # noqa: S603 - fixed CLI and argument list
            [
                docker,
                "compose",
                "-p",
                project,
                "-f",
                "compose.yaml",
                "-f",
                "compose.ai.yaml",
                "-f",
                "compose.ai-clients.yaml",
                "-f",
                str(override),
                *args,
            ],
            cwd=ROOT,
            env=environment,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=340,
        )
        if check and result.returncode:
            raise AssertionError(
                f"Compose {args[0]} failed: {redact(result.stderr[-4500:])}"
            )
        return result.stdout

    def address(service, port):
        return "http://" + compose("port", service, str(port)).strip()

    def request(url, method="GET", body=None, bearer=None, expected=200, binary=False):
        headers = {"Content-Type": "application/json", "X-Nexus-Request": "1"}
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        req = Request(  # noqa: S310 - loopback Compose URLs
            url,
            method=method,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            response = opener.open(req, timeout=75)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            assert response.status == expected, (
                f"{method} {url}: {response.status}, {redact(str(raw[:400]))}"
            )
            return raw if binary else json.loads(raw) if raw else None

    try:
        print(
            "Starting Nexus, LiteLLM, CPU inference, ComfyUI and SillyTavern",
            flush=True,
        )
        compose(
            "up",
            "--build",
            "--wait",
            "--wait-timeout",
            "180",
            "api",
            "web",
            "litellm",
            "inference",
            "comfyui",
            "sillytavern",
        )
        web = address("web", 5173)
        api_url = web + "/api/v1"

        def api(path, *args, **kwargs):
            return request(api_url + path, *args, **kwargs)

        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "import json,sys; from nexus_server.admin import create_admin; "
            "from nexus_server.config import Settings; from nexus_server.db import build_engine; "
            "create_admin(build_engine(Settings.from_env().database_url), **json.load(sys.stdin))",
            input_text=json.dumps(admin),
        )
        api("/auth/login", "POST", admin)
        assert api("/ai/gateway")["enabled"]
        provider = api(
            "/ai/providers",
            "POST",
            {
                "name": "Local CPU",
                "kind": "openai_compatible",
                "api_base": "http://inference:8080/v1",
                "api_key": upstream_key,
            },
            expected=201,
        )
        assert provider["has_api_key"] and "api_key" not in provider
        model = api(
            "/ai/models",
            "POST",
            {"name": MODEL, "provider_id": provider["id"], "upstream_name": "smollm"},
            expected=201,
        )
        model_test_path = f"/ai/models/{model['id']}/test"
        wait_for(
            lambda: api(model_test_path, "POST")["output_tokens"] > 0,
            "LiteLLM did not complete the connection test.",
            timeout=90,
        )
        print(
            "Verified authenticated LiteLLM inference with a registered model",
            flush=True,
        )
        keys = {}
        for client in ("Open WebUI", "SillyTavern", "code-server"):
            keys[client] = api("/ai/keys", "POST", {"name": client}, expected=201)[
                "key"
            ]
            private.append(keys[client])
        assert not any("key" in entry for entry in api("/ai/keys"))
        request(web + "/llm/v1/models", expected=401)
        environment["NEXUS_OPENWEBUI_GATEWAY_KEY"] = keys["Open WebUI"]
        environment["NEXUS_CODE_GATEWAY_KEY"] = keys["code-server"]

        print(
            "Starting Open WebUI and code-server with separate application keys",
            flush=True,
        )
        compose("up", "--wait", "--wait-timeout", "180", "open-webui", "code-server")
        open_webui = address("open-webui", 8080)
        auth = request(
            open_webui + "/api/v1/auths/signin",
            "POST",
            {"email": "smoke@example.com", "password": open_webui_admin},
        )
        assert MODEL in {
            row["id"]
            for row in request(open_webui + "/api/models", bearer=auth["token"])["data"]
        }
        private.append(auth["token"])
        prompt_marker = "NexusFixture" + secrets.token_hex(10)
        private.append(prompt_marker)
        reply = request(
            open_webui + "/api/chat/completions",
            "POST",
            {
                "model": MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt_marker
                        + " is a test identifier. Say hello once.",
                    }
                ],
                "max_tokens": 24,
                "stream": False,
            },
            bearer=auth["token"],
        )
        assert reply["choices"][0]["message"]["content"].strip()
        chunks = request(
            open_webui + "/api/chat/completions",
            "POST",
            {
                "model": MODEL,
                "messages": [{"role": "user", "content": "Say hello once."}],
                "max_tokens": 16,
                "stream": True,
            },
            bearer=auth["token"],
            binary=True,
        )
        assert b"data: [DONE]" in chunks and b'"delta"' in chunks
        print(
            "Open WebUI discovered the model and received standard and SSE completions",
            flush=True,
        )

        code = address("code-server", 8080)
        health = request(code + "/healthz")
        assert health["status"] in {"alive", "expired"}, health
        models = compose(
            "exec",
            "-T",
            "code-server",
            "sh",
            "-c",
            "test -w /home/coder/project && "
            'curl -fsS -H "Authorization: Bearer $OPENAI_API_KEY" "$OPENAI_BASE_URL/models"',
        )
        assert MODEL in {row["id"] for row in json.loads(models)["data"]}
        print(
            "code-server health and gateway access from its terminal passed", flush=True
        )

        instance = api(
            "/ai/comfy/instances",
            "POST",
            {"name": "ComfyUI CPU", "base_url": "http://comfyui:8188"},
            expected=201,
        )
        workflow = api(
            "/ai/comfy/workflows",
            "POST",
            {"name": "Stock PNG", "graph": GRAPH},
            expected=201,
        )
        queued = api(
            "/ai/comfy/runs",
            "POST",
            {"instance_id": instance["id"], "workflow_id": workflow["id"]},
            expected=202,
        )
        path = "/ai/comfy/runs/" + queued["id"]
        ticket = api(path + "/ticket", "POST")["ticket"]
        cookie = next(entry.value for entry in jar if entry.name == "nexus_session")
        events = []
        with connect(
            "ws" + api_url[4:] + path + "/events",
            additional_headers={"Cookie": "nexus_session=" + cookie},
            open_timeout=10,
        ) as websocket:
            websocket.send(ticket)
            while True:
                state = json.loads(websocket.recv(timeout=45))
                events.append(state)
                if state["state"] in {"succeeded", "failed", "canceled", "interrupted"}:
                    break
        assert state["state"] == "succeeded" and state["prompt_id"], state
        assert state["event_count"] > 0 and len(state["artifacts"]) == 1, state
        image = api(path + "/results/0", binary=True)
        assert image[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", image[16:24]) == (64, 48)
        assert api(path)["artifacts"] == state["artifacts"]
        print(
            "ComfyUI submission, WebSocket node events and a 64×48 PNG passed",
            flush=True,
        )

        browser = subprocess.run(  # noqa: S603 - fixed Playwright script
            [node, str(ROOT / "tests/integration/smoke_ai_browser.mjs")],
            cwd=ROOT,
            input=json.dumps(
                {
                    "url": address("sillytavern", 8000),
                    "key": keys["SillyTavern"],
                    "model": MODEL,
                    "nexus": {
                        "url": web,
                        "account": admin,
                        "instance": instance["id"],
                        "workflow": workflow["id"],
                    },
                }
            ),
            capture_output=True,
            text=True,
            timeout=100,
        )
        assert browser.returncode == 0, redact(browser.stderr[-6000:])
        print(
            "SillyTavern Test Message and Nexus workbench browser checks passed",
            flush=True,
        )
        clients = {row["client"]: row for row in api("/ai/usage")}
        for name in ("Open WebUI", "SillyTavern"):
            row = clients[name]
            assert row["model"] == MODEL and row["failures"] == 0, row
            assert row["input_tokens"] > 0 and row["output_tokens"] > 0, row
        assert clients["Open WebUI"]["mean_first_token_ms"] is not None

        logs = compose(
            "logs",
            "--no-color",
            "--no-log-prefix",
            "api",
            "web",
            "litellm",
            "inference",
            "comfyui",
            "sillytavern",
            "open-webui",
            "code-server",
        )
        assert all(secret not in logs for secret in private), (
            "A smoke seed secret or prompt appeared in ordinary container logs."
        )
        return {
            "model": MODEL,
            "clients": {
                name: {
                    field: clients[name][field]
                    for field in (
                        "requests",
                        "input_tokens",
                        "output_tokens",
                        "mean_first_token_ms",
                    )
                }
                for name in ("Open WebUI", "SillyTavern")
            },
            "workflow": {
                "prompt_id": state["prompt_id"],
                "event_count": state["event_count"],
                "snapshots": [event["state"] for event in events],
                "file": state["artifacts"][0]["filename"],
                "png_bytes": len(image),
            },
            "logs_checked": True,
        }
    except Exception:
        print(redact(compose("ps", "-a", check=False)), flush=True)
        logs = compose("logs", "--no-color", "--tail", "14", check=False)
        print(redact(logs[-9000:]), flush=True)
        raise
    finally:
        compose("down", "--volumes", "--timeout", "10")


def main():
    model = Path(os.environ["NEXUS_SMOKE_MODEL_FILE"]).resolve()
    with model.open("rb") as file:
        assert hashlib.file_digest(file, "sha256").hexdigest() == MODEL_DIGEST
    with TemporaryDirectory(prefix=PROJECT_PREFIX) as directory:
        print(json.dumps(smoke(Path(directory), model), indent=2))


if __name__ == "__main__":
    main()
