"""Verify Phase 1 against Docker Engine using only disposable test resources."""

import json
import os
import secrets
import shutil
import subprocess
from http.cookiejar import CookieJar
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_IMAGE = "python:3.12.16-slim-bookworm"
PROBE = "http://nexus-probe:8000/"
MARKER = "nexus-phase-one-smoke"


def wait_for(check, message, timeout=30):
    deadline = monotonic() + timeout
    last_error = None
    while monotonic() < deadline:
        try:
            if check():
                return
        except (URLError, OSError, AssertionError) as error:
            last_error = error
        sleep(0.3)
    raise AssertionError(message) from last_error


def main() -> None:
    docker = shutil.which("docker")
    if docker is None:
        raise RuntimeError("Docker CLI is required.")
    project = "nexus-smoke-" + secrets.token_hex(4)
    managed = project + "-target"
    unmanaged = project + "-outside"
    environment = {
        **os.environ,
        "NEXUS_API_PORT": "0",
        "NEXUS_WEB_PORT": "0",
        "NEXUS_HEALTH_TARGETS": PROBE,
    }
    compose_args = (
        "compose",
        "-p",
        project,
        "-f",
        "compose.yaml",
        "-f",
        "compose.docker.yaml",
    )

    def run(*args, capture=False, check=True, input_text=None):
        return subprocess.run(  # noqa: S603
            [docker, *args],
            cwd=ROOT,
            env=environment,
            check=check,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=capture,
            input=input_text,
            timeout=240,
        )

    def compose(*args, **options):
        return run(*compose_args, *args, **options)

    try:
        compose("config", "--quiet")
        compose("up", "--build", "--wait", "--wait-timeout", "90")
        address = compose("port", "web", "5173", capture=True).stdout.strip()
        opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

        def api(path, method="GET", body=None, expected=200):
            request = Request(  # noqa: S310
                f"http://{address}/api/v1{path}",
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Content-Type": "application/json", "X-Nexus-Request": "1"},
                method=method,
            )
            try:
                response = opener.open(request, timeout=12)
            except HTTPError as error:
                response = error
            with response:
                if response.status != expected:
                    try:
                        code = json.load(response).get("error", {}).get("code", "")
                    except ValueError:
                        code = ""
                    raise AssertionError(
                        f"{method} {path}: expected HTTP {expected}, got {response.status} {code}"
                    )
                return json.load(response) if response.status != 204 else None

        assert api("/health") == {"status": "ok", "database": "ready"}
        api("/apps", expected=401)
        account = {"username": "nexus-smoke", "password": secrets.token_urlsafe(24)}
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "import json, sys; from nexus_server.admin import create_admin; "
            "from nexus_server.config import Settings; from nexus_server.db import build_engine; "
            "create_admin(build_engine(Settings.from_env().database_url), **json.load(sys.stdin))",
            input_text=json.dumps(account),
        )
        assert api("/auth/login", "POST", account)["username"] == account["username"]

        container_id = run(
            "run",
            "-d",
            "--name",
            managed,
            "--network",
            project + "_default",
            "--network-alias",
            "nexus-probe",
            "--label",
            "io.nexus.managed=true",
            "-p",
            "127.0.0.1::8000",
            FIXTURE_IMAGE,
            "sh",
            "-c",
            f"printf '%s\n' {MARKER}; exec python -m http.server 8000",
            capture=True,
        ).stdout.strip()
        outside_id = run(
            "create", "--name", unmanaged, FIXTURE_IMAGE, "true", capture=True
        ).stdout.strip()
        target_address = run("port", managed, "8000", capture=True).stdout.strip()
        view = {"ui_url": f"http://{target_address}/"}
        docker_app = {
            **view,
            "name": "Managed fixture",
            "kind": "docker",
            "container_id": container_id,
        }
        plan = api("/apps/docker/containers")
        listed = {item["id"] for item in plan["containers"]}
        assert plan["enabled"] and container_id in listed and outside_id not in listed
        assert (
            api("/apps", "POST", {**docker_app, "container_id": outside_id}, 403)[
                "error"
            ]["code"]
            == "container_not_authorized"
        )
        managed_app_id = api("/apps", "POST", docker_app, 201)["id"]
        external_app_id = api(
            "/apps",
            "POST",
            {
                **view,
                "name": "External fixture",
                "kind": "external",
                "health_url": PROBE,
            },
            201,
        )["id"]
        target = f"/apps/{managed_app_id}"
        external = f"/apps/{external_app_id}/status"
        wait_for(
            lambda: api(external)["health"] == "healthy",
            "external fixture never became healthy",
        )
        assert api(target + "/status")["state"] == "running"
        assert MARKER in api(target + "/logs")["text"]

        api(target + "/stop", "POST", expected=204)
        assert api(target + "/status")["state"] == "stopped"
        offline = api(external)
        assert offline["state"] == "offline" and offline["health"] == "unreachable"
        assert api("/system/status")["memory"]["total_bytes"] > 0
        api(target + "/start", "POST", expected=204)
        wait_for(
            lambda: api(external)["health"] == "healthy",
            "Docker start did not restore the external fixture",
        )
        api(target + "/restart", "POST", expected=204)
        wait_for(
            lambda: api(target + "/logs")["text"].count(MARKER) >= 3,
            "Docker restart did not start a new process",
        )
        assert api(target + "/status")["state"] == "running"

        compose("restart", "api")
        wait_for(
            lambda: api("/health")["database"] == "ready",
            "API did not recover after restart",
        )
        assert {item["id"] for item in api("/apps")} == {
            managed_app_id,
            external_app_id,
        }
        assert {"app.register", "app.stop", "app.start", "app.restart", "app.logs"} <= {
            item["action"] for item in api("/audit")
        }
        api(target, "DELETE", expected=204)
        assert (
            run(
                "inspect", "-f", "{{.State.Running}}", managed, capture=True
            ).stdout.strip()
            == "true"
        )
        api("/auth/logout", "POST", expected=204)
        api("/apps", expected=401)
        print(
            "Compose Phase 1: authorization, registration, lifecycle, logs, probes and persistence passed."
        )
    finally:
        run("rm", "-f", managed, unmanaged, capture=True, check=False)
        compose("down", "--volumes", check=False)


if __name__ == "__main__":
    main()
