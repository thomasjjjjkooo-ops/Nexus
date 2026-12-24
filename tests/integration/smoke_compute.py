"""Exercise the scheduler, CPU router, ComfyUI, and a signed Metal or CUDA sample."""

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
from http.cookiejar import CookieJar
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from smoke_compose import ROOT, wait_for

from nexus_server.node_tls import create_tls_files

MODEL_SHA256 = "bcc3af2849ad6095af57e9b5cd43775256efdc66e306acb529172f92d0c04b03"
GRAPH = {
    "1": {
        "class_type": "EmptyImage",
        "inputs": {"width": 64, "height": 48, "batch_size": 1, "color": 1251360},
    },
    "2": {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": "NexusCompute", "images": ["1", 0]},
    },
}
TERMINAL = {"succeeded", "failed", "canceled", "interrupted"}


def fixture_identity(directory):
    directory.mkdir(mode=0o700)
    state = directory / "state"
    state.mkdir(mode=0o700)
    key, seed, nonce = (
        secrets.token_bytes(32),
        secrets.token_bytes(32),
        secrets.token_bytes(12),
    )
    (directory / "key").write_bytes(base64.b64encode(key))
    plain = json.dumps({"seed": base64.b64encode(seed).decode()}).encode()
    (state / "identity.bin").write_bytes(
        nonce + AESGCM(key).encrypt(nonce, plain, b"nexus-agent-state-v1")
    )
    return hashlib.sha256(
        Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw()
    ).hexdigest()


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def smoke(directory):
    docker, node = shutil.which("docker"), shutil.which("node")
    go_agent = Path(os.environ["NEXUS_SMOKE_GPU_AGENT"]).resolve(strict=True)
    native_llama = os.environ.get("NEXUS_SMOKE_METAL_ROUTER")
    backend = os.environ.get("NEXUS_SMOKE_GPU_BACKEND", "metal")
    if backend not in ("metal", "cuda") or (native_llama and backend != "metal"):
        raise ValueError(
            "Choose metal or cuda. The native Metal router requires metal."
        )
    model_source = Path(os.environ["NEXUS_SMOKE_MODEL_FILE"]).resolve(strict=True)
    if not docker or not node:
        raise RuntimeError("The smoke requires Docker CLI and Node.js.")
    with model_source.open("rb") as file:
        assert hashlib.file_digest(file, "sha256").hexdigest() == MODEL_SHA256
    models = directory / "models"
    models.mkdir()
    overrides = []
    if os.name == "nt":
        # Avoid Docker Desktop stalling on binds under the Windows temp directory.
        # Only the isolated fixture service writes these project-scoped volumes.
        override = directory / "compose.model.yaml"
        override.write_text(
            """services:
  llama-router:
    volumes: !override
      - smoke-model:/models:ro
  node-gateway:
    secrets: !reset []
    volumes:
      - smoke-tls:/run/secrets:ro
  smoke-fixtures:
    image: python:3.12.16-slim-bookworm
    network_mode: none
    volumes: [smoke-model:/models, smoke-tls:/tls]
secrets: !reset {}
volumes:
  smoke-model:
  smoke-tls:
""",
            encoding="utf-8",
        )
        overrides = ["-f", str(override)]
    else:
        shutil.copyfile(model_source, models / "smollm.gguf")
    tls = directory / "tls"
    create_tls_files(tls, ["127.0.0.1"])
    identity_dir = directory / "native-agent"
    identity = fixture_identity(identity_dir)
    metal_port = free_port()
    executors = [
        {
            "id": "cpu-model",
            "compute": "cpu",
            "kind": "llama",
            "base_url": "http://llama-router:8080",
            "cpu_memory_mib": 512,
            "models": [{"name": "smollm", "idle_seconds": 9}],
        },
        {
            "id": "cpu-image",
            "compute": "cpu",
            "kind": "comfy",
            "base_url": "http://comfyui:8188",
            "cpu_memory_mib": 768,
        },
    ]
    if native_llama:
        executors.append(
            {
                "id": "m3-metal",
                "compute": "metal",
                "kind": "llama",
                "base_url": f"http://host.docker.internal:{metal_port}",
                "node_id": identity,
                "device_id": "apple-metal-0",
                "models": [{"name": "smollm", "idle_seconds": 9}],
            }
        )
    account = {"username": "compute-smoke", "password": secrets.token_urlsafe(24)}
    exported = {
        **os.environ,
        **{f"NEXUS_{name}_PORT": "0" for name in ("API", "WEB", "COMFY", "NODE")},
        "NEXUS_NODE_BIND": "127.0.0.1",
        "NEXUS_NODE_TLS_CERT": str(tls / "server.pem"),
        "NEXUS_NODE_TLS_KEY": str(tls / "server-key.pem"),
        "NEXUS_GPU_MODEL_DIR": str(models),
        "NEXUS_GPU_EXECUTORS": json.dumps(executors),
        "NEXUS_AI_ALLOWED_BASES": "http://comfyui:8188",
    }
    project = "nexus-compute-smoke-" + secrets.token_hex(4)
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    processes = []
    agent_args = []
    private = [account["password"]]

    def redact(value):
        for item in private:
            value = value.replace(item, "[redacted]")
        return value

    def compose(*args, input_text=None, stdin=None, check=True):
        response = subprocess.run(  # noqa: S603 - fixed Docker command
            [
                docker,
                "compose",
                "-p",
                project,
                "-f",
                "compose.yaml",
                "-f",
                "compose.ai-clients.yaml",
                "-f",
                "compose.nodes.yaml",
                "-f",
                "compose.compute.yaml",
                *overrides,
                "--profile",
                "local-llama",
                *args,
            ],
            cwd=ROOT,
            env=exported,
            stdin=stdin,
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        if check and response.returncode:
            raise AssertionError(redact(response.stderr[-5500:]))
        return response.stdout.strip()

    def request(url, method="GET", payload=None, expected=200, *, binary=False):
        req = Request(  # noqa: S310 - fixture loopback address
            url,
            method=method,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json", "X-Nexus-Request": "1"},
        )
        try:
            response = opener.open(req, timeout=50)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            assert response.status == expected, (
                url,
                response.status,
                redact(str(raw[:600])),
            )
            return raw if binary else json.loads(raw) if raw else None

    def launch(args, path):
        with path.open("ab") as log:
            process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)  # noqa: S603 - fixed local fixtures
        processes.append(process)
        return process

    try:
        if overrides:
            # The gateway runs as UID 10001. Never copy the test CA key.
            for source, command in (
                (
                    model_source,
                    "cat > /models/smollm.gguf && "
                    f"echo '{MODEL_SHA256}  /models/smollm.gguf' | sha256sum -c -",
                ),
                (tls / "server.pem", "cat > /tls/node-cert"),
                (
                    tls / "server-key.pem",
                    "umask 077 && cat > /tls/node-key && chown 10001:10001 /tls/node-key",
                ),
            ):
                with source.open("rb") as fixture:
                    compose(
                        "run",
                        "--rm",
                        "-T",
                        "smoke-fixtures",
                        "sh",
                        "-ec",
                        command,
                        stdin=fixture,
                    )
        if native_llama:
            launch(
                [
                    native_llama,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(metal_port),
                    "--models-dir",
                    str(models),
                    "--models-max",
                    "0",
                    "--no-models-autoload",
                    "--slots",
                    "--ctx-size",
                    "1024",
                    "--parallel",
                    "1",
                    "--threads",
                    "2",
                    "--n-gpu-layers",
                    "99",
                    "--device",
                    "MTL0",
                    "--verbose",
                ],
                directory / "metal.log",
            )
        print(
            "Starting Nexus, node gateway, ComfyUI and the pinned CPU model router",
            flush=True,
        )
        compose(
            "up",
            "--build",
            "--wait",
            "--wait-timeout",
            "150",
            "api",
            "web",
            "node-gateway",
            "llama-router",
            "comfyui",
        )
        web = "http://" + compose("port", "web", "5173")
        gateway = "https://" + compose("port", "node-gateway", "8443")
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "import json,sys; from nexus_server.admin import create_admin; "
            "from nexus_server.config import Settings; from nexus_server.db import build_engine; "
            "create_admin(build_engine(Settings.from_env().database_url), **json.load(sys.stdin))",
            input_text=json.dumps(account),
        )
        root = web + "/api/v1"
        request(root + "/gpu", expected=401)
        request(root + "/auth/login", "POST", account)

        def api(path, *args, **kwargs):
            return request(root + path, *args, **kwargs)

        token = api(
            "/nodes/invitations",
            "POST",
            {"name": f"{backend} runtime", "grants": []},
            201,
        )["token"]
        private.append(token)
        (identity_dir / "invite").write_text(token)
        agent_args = [
            str(go_agent),
            "--server",
            gateway,
            "--ca",
            str(tls / "ca.pem"),
            "--state-dir",
            str(identity_dir / "state"),
            "--state-key-file",
            str(identity_dir / "key"),
            "--enroll-token-file",
            str(identity_dir / "invite"),
            "--heartbeat",
            "2s",
        ]
        agent = launch(agent_args, directory / "agent.log")

        def reported_gpu():
            return next(
                (
                    item
                    for item in api("/gpu")["devices"]
                    if item["node_id"] == identity
                    and item["metrics"]["backend"] == backend
                ),
                None,
            )

        wait_for(
            lambda: (device := reported_gpu()) and device["online"],
            f"No genuine {backend} GPU sample was received.",
        )
        gpu = reported_gpu()
        metrics = gpu["metrics"]
        if backend == "metal":
            assert metrics["memory_kind"] == "unified"
            assert all(
                metrics[key] is None for key in ("total_mib", "used_mib", "free_mib")
            )
            assert gpu["available_system_mib"] > 0
        else:
            assert metrics["memory_kind"] == "dedicated"
            assert metrics["total_mib"] > 0
            for key in ("used_mib", "free_mib"):
                assert 0 <= metrics[key] <= metrics["total_mib"]
        print(f"Signed {backend} GPU inventory and memory metrics passed", flush=True)

        def job_options(**options):
            return {
                "task_type": "llm_inference",
                "compute": "cpu",
                "model": "smollm",
                "inputs": ["Say hello briefly."],
                "max_tokens": 16,
                "estimated_memory_mib": 128,
                **options,
            }

        def job(start, **options):
            return api("/gpu/jobs", "POST", job_options(**options), start)

        def state(row):
            return api("/gpu/jobs/" + row["id"])

        def completed(row, expected="succeeded"):
            wait_for(
                lambda: state(row)["state"] in TERMINAL,
                f"Task did not finish: {row['id']}",
                timeout=80,
            )
            result = state(row)
            assert result["state"] == expected, result
            return result

        too_large = job(202, estimated_memory_mib=4000, priority="high")
        wait_for(
            lambda: state(too_large)["message"] == "insufficient_memory",
            "No insufficient memory hold.",
        )
        job(409, estimated_memory_mib=4000, allow_queue=False)
        model_path = "/gpu/executors/cpu-model/models"
        assert api(model_path)[0]["state"] == "unloaded"
        managed = {"executor": "cpu-model", "inputs": []}
        loaded = job(202, task_type="model_load", **managed)
        assert completed(loaded)["result"]["model_state"] == "loaded"
        assert api(model_path)[0]["owned"]
        unloaded = job(202, task_type="model_unload", estimated_memory_mib=0, **managed)
        assert completed(unloaded)["result"]["model_state"] == "unloaded"
        assert api(model_path)[0]["state"] == "unloaded"
        print(
            "Official router load, managed ownership and safe idle unload passed",
            flush=True,
        )

        browser = subprocess.run(  # noqa: S603 - fixed Playwright script
            [node, str(ROOT / "tests/integration/smoke_compute_browser.mjs")],
            cwd=ROOT,
            input=json.dumps(
                {"url": web, "account": account, "gpuName": gpu["metrics"]["name"]}
            ),
            text=True,
            capture_output=True,
            timeout=80,
        )
        assert browser.returncode == 0, redact(browser.stderr[-4500:])
        assert state(too_large)["state"] == "queued"
        canceled = api("/gpu/jobs/" + too_large["id"] + "/cancel", "POST")
        assert canceled["state"] == "canceled"
        workflow = api(
            "/ai/comfy/workflows",
            "POST",
            {"name": "Compute smoke PNG", "graph": GRAPH},
            201,
        )
        api(
            "/ai/comfy/instances",
            "POST",
            {"name": "Compute Comfy", "base_url": "http://comfyui:8188"},
            201,
        )
        graphic = api(
            "/gpu/jobs",
            "POST",
            {
                "task_type": "image_generation",
                "compute": "cpu",
                "estimated_memory_mib": 128,
                "workflow_id": workflow["id"],
            },
            202,
        )
        output = completed(graphic)
        run = api("/ai/comfy/runs/" + output["comfy_run_id"])
        assert run["event_count"] > 0 and output["result"]["images"] == 1
        png = api(
            "/ai/comfy/runs/" + output["comfy_run_id"] + "/results/0", binary=True
        )
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (
            64,
            48,
        )
        wait_for(
            lambda: api(model_path)[0]["state"] == "unloaded",
            "Idle policy did not unload the model.",
        )
        print(
            "CPU GUI inference, queued cancellation, idle release and real ComfyUI PNG passed",
            flush=True,
        )

        if native_llama:
            metal = completed(
                job(202, compute="metal", preferred_node=identity, executor="m3-metal")
            )
            assert metal["executor_id"] == "m3-metal" and metal["device"].endswith(
                ":apple-metal-0"
            )
            assert metal["result"]["outputs"][0].strip()
            offload = re.search(
                r"offloaded [1-9][0-9]*/[0-9]+ layers to GPU",
                (directory / "metal.log").read_text(),
            )
            assert offload, "No GPU layer offload was reported by the native router."
            print(f"Real Metal inference passed ({offload.group()})", flush=True)
            unavailable = job(
                202, compute="metal", executor="m3-metal", estimated_memory_mib=1048576
            )
            wait_for(
                lambda: state(unavailable)["message"] == "insufficient_memory",
                "Metal memory guard did not engage.",
            )
            agent.terminate()
            agent.wait(timeout=12)
            wait_for(
                lambda: state(unavailable)["message"] == "node_offline",
                "Offline placement guard failed.",
                timeout=40,
            )
            assert reported_gpu()["online"] is False
            (identity_dir / "invite").unlink()
            launch(agent_args, directory / "agent.log")
            wait_for(
                lambda: reported_gpu()["online"],
                "The Apple GPU was not restored after the agent reconnected.",
            )
            api("/gpu/jobs/" + unavailable["id"] + "/cancel", "POST")
            print("GPU node offline and recovery guards passed", flush=True)

        compose("restart", "api")
        wait_for(
            lambda: state(graphic)["state"] == "succeeded",
            "The job result was not durable.",
        )
        assert state(too_large)["state"] == "canceled"
        assert all(value not in compose("logs", "--no-color") for value in private)
        print(
            "Task history survived API restart and temporary credentials stayed out of logs",
            flush=True,
        )
    except Exception:
        print(redact(compose("ps", "-a", check=False)), flush=True)
        print(
            redact(compose("logs", "--tail", "10", "--no-color", check=False)[-6500:]),
            flush=True,
        )
        for path in (directory / "agent.log", directory / "metal.log"):
            if path.exists():
                print(redact(path.read_text()[-4800:]), flush=True)
        raise
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        compose("down", "--volumes", "--timeout", "8")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="nexus-compute-") as directory:
        smoke(Path(directory))
