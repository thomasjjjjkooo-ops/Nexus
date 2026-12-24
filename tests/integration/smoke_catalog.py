"""Run the catalog acceptance path with real Compose projects and disposable volumes."""

import base64
import io
import json
import os
import secrets
import shutil
import socket
import subprocess
import tarfile
from http.cookiejar import CookieJar
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from smoke_compose import FIXTURE_IMAGE, ROOT, wait_for

CADDY = "caddy:2.11.2-alpine@sha256:834468128c7696cec0ceea6172f7d692daf645ae51983ca76e39da54a97c570d"
MARKER = "catalog-volume-marker"


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def fixture_catalog(directory: Path, volume_name: str) -> tuple[Path, bytes]:
    catalog = directory / "catalog"
    shutil.copytree(ROOT / "catalog/templates", catalog)
    caddy = catalog / "caddy.yaml"
    fixture = f"""  - version: "failure-fixture"
    image: {CADDY}
    download_bytes: {{amd64: 23755423, arm64: 22603337}}
    command: [sh, -c, "printf overwritten > /srv/marker.txt; exit 19"]
"""
    original = caddy.read_text(encoding="utf-8")
    assert original.count("\nruntime:") == 1
    assert original.count("\nenvironment:") == 1
    caddy.write_text(
        original.replace("\nruntime:", "\n" + fixture + "runtime:").replace(
            "\nenvironment:",
            "\nenvironment:\n  - {key: CATALOG_TEST_SECRET, secret: true}",
        ),
        encoding="utf-8",
        newline="\n",
    )
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as bundle:
        for entry in sorted(catalog.iterdir()):
            if entry.is_file():
                data = entry.read_bytes()
                info = tarfile.TarInfo(name=entry.name)
                info.size = len(data)
                info.mode = 0o644
                bundle.addfile(info, io.BytesIO(data))
    override = directory / "compose.fixture.yaml"
    override.write_text(
        json.dumps(
            {
                "services": {
                    "api": {
                        "environment": {"NEXUS_CATALOG_DIR": "/catalog-test"},
                        "volumes": [
                            {
                                "type": "volume",
                                "source": "catalog-fixture",
                                "target": "/catalog-test",
                                "read_only": True,
                            }
                        ],
                    }
                },
                "volumes": {"catalog-fixture": {"external": True, "name": volume_name}},
            }
        ),
        encoding="utf-8",
    )
    return override, archive.getvalue()


def run_smoke(directory: Path) -> None:
    executable = shutil.which("docker")
    if not executable:
        raise RuntimeError("Run this check with Docker CLI available.")
    project = "nexus-catalog-smoke-" + secrets.token_hex(4)
    port_conflict_name = project + "-port"
    catalog_volume = project + "-catalog"
    fixture, catalog_archive = fixture_catalog(directory, catalog_volume)
    environment = {
        **os.environ,
        "NEXUS_API_PORT": "0",
        "NEXUS_WEB_PORT": "0",
        "NEXUS_AI_ENCRYPTION_KEY": base64.urlsafe_b64encode(
            secrets.token_bytes(32)
        ).decode(),
    }
    owner = None

    def docker(*arguments, input_text=None, capture=False, check=True):
        return subprocess.run(  # noqa: S603
            [executable, *arguments],
            cwd=ROOT,
            env=environment,
            text=True,
            encoding="utf-8",
            errors="replace",
            input=input_text,
            capture_output=capture,
            check=check,
            timeout=240,
        ).stdout

    def compose(*arguments, **kwargs):
        return docker(
            "compose",
            "-p",
            project,
            "-f",
            "compose.yaml",
            "-f",
            "compose.docker.yaml",
            "-f",
            str(fixture),
            *arguments,
            **kwargs,
        )

    def ids(*filters):
        return docker("ps", "-aq", *filters, capture=True).splitlines()

    def volumes():
        return docker(
            "volume",
            "ls",
            "--quiet",
            "--filter",
            f"label=io.nexus.deployment={owner}",
            capture=True,
        ).splitlines()

    try:
        docker("volume", "create", catalog_volume, capture=True)
        subprocess.run(  # noqa: S603
            [
                executable,
                "run",
                "--rm",
                "-i",
                "-v",
                f"{catalog_volume}:/catalog-test",
                FIXTURE_IMAGE,
                "python",
                "-c",
                "import sys, tarfile; "
                "tarfile.open(fileobj=sys.stdin.buffer, mode='r|').extractall('/catalog-test', filter='data')",
            ],
            cwd=ROOT,
            env=environment,
            input=catalog_archive,
            check=True,
            timeout=120,
        )
        compose("up", "--build", "--wait", "--wait-timeout", "90")
        address = compose("port", "web", "5173", capture=True).strip()
        opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

        def api(path, method="GET", body=None, expected=200):
            request = Request(  # noqa: S310
                "http://" + address + "/api/v1" + path,
                data=json.dumps(body).encode() if body is not None else None,
                method=method,
                headers={"Content-Type": "application/json", "X-Nexus-Request": "1"},
            )
            try:
                response = opener.open(request, timeout=12)
            except HTTPError as error:
                response = error
            with response:
                raw = response.read()
                assert response.status == expected, (
                    f"{method} {path}: {response.status}, {raw[:400]!r}"
                )
                return json.loads(raw) if raw else None

        account = {"username": "catalog-smoke", "password": secrets.token_urlsafe(24)}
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
        api("/auth/login", "POST", account)
        templates = api("/catalog/templates")
        assert {row["id"] for row in templates} == {
            "openlist",
            "comfyui",
            "sillytavern",
            "code-server",
            "open-webui",
            "litellm",
            "ollama",
            "caddy",
            "mihomo",
            "sing-box",
            "vllm",
            "n8n",
            "qdrant",
            "speaches",
            "kokoro-tts",
            "searxng",
        }
        docker(
            "run",
            "-d",
            "--name",
            port_conflict_name,
            "-p",
            "127.0.0.1::80",
            CADDY,
            capture=True,
        )
        blocked_port = int(
            docker("port", port_conflict_name, "80", capture=True)
            .strip()
            .rsplit(":", 1)[1]
        )
        test_password = secrets.token_urlsafe(24) + "'$TEST\\"
        credential = api(
            "/passwords",
            "POST",
            {"application": "Caddy", "username": "fixture", "password": test_password},
            201,
        )
        payload = {
            "template_id": "caddy",
            "name": "Caddy catalog fixture",
            "version": "2.10.2",
            "ports": {"http": blocked_port},
            "environment": {"CATALOG_TEST_SECRET": f"secret:{credential['id']}"},
        }
        bad = api("/catalog/preview", "POST", payload)
        assert any(str(blocked_port) in blocker for blocker in bad["blockers"]), bad
        docker("rm", "-f", port_conflict_name, capture=True)
        port = free_port()
        payload["ports"]["http"] = port
        plan = api("/catalog/preview", "POST", payload)
        assert not plan["blockers"], plan
        assert (
            plan["download_bytes"] > 0
            and "host_ip: 127.0.0.1" in plan["plan"]["compose_yaml"]
        )
        api("/catalog/deployments", "POST", payload, 422)

        def wait_operation(job, expected="succeeded"):
            path = "/catalog/operations/" + job["id"]
            wait_for(
                lambda: api(path)["state"] in ("succeeded", "failed"),
                f"operation timed out: {job['kind']}",
                timeout=180,
            )
            result = api(path)
            assert expected == result["state"], result
            return result

        job = api("/catalog/deployments", "POST", {**payload, "confirm": True}, 202)
        owner = job["deployment_id"]
        path = "/catalog/deployments/" + owner
        wait_operation(job)
        item = next(row for row in api("/apps") if row["id"] == owner)
        assert item["deployment_managed"]
        api("/apps/" + owner, "DELETE", expected=409)
        docker(
            "exec",
            item["container_id"],
            "sh",
            "-c",
            f"printf '%s' {MARKER} > /srv/marker.txt",
        )

        def marker():
            with opener.open(
                f"http://127.0.0.1:{port}/marker.txt", timeout=5
            ) as response:  # noqa: S310
                return response.read().decode()

        def verify_binding():
            app = next(row for row in api("/apps") if row["id"] == owner)
            docker(
                "exec",
                "-i",
                app["container_id"],
                "sh",
                "-c",
                'test "$CATALOG_TEST_SECRET" = "$(cat)"',
                input_text=test_password,
            )

        verify_binding()
        assert marker() == MARKER
        failure = api(
            path + "/update",
            "POST",
            {"version": "failure-fixture", "confirm": True},
            202,
        )
        result = wait_operation(failure, "failed")
        assert any(
            word in result["error"].lower()
            for word in ("unhealthy", "exit", "running", "19")
        ), result
        current = api("/catalog/deployments")[0]
        assert current["state"] == "active" and current["plan"]["version"] == "2.10.2"
        assert marker() == MARKER
        verify_binding()

        new = api(path + "/update", "POST", {"version": "2.11.2", "confirm": True}, 202)
        wait_operation(new)
        assert (
            api("/catalog/deployments")[0]["plan"]["version"] == "2.11.2"
            and marker() == MARKER
        )
        compose("restart", "api")
        wait_for(
            lambda: api("/health")["database"] == "ready",
            "API did not return after restart",
        )
        assert api("/catalog/deployments")[0]["plan"]["version"] == "2.11.2"
        before = set(volumes())
        assert before
        keep = api(
            path + "/remove", "POST", {"retain_data": True, "confirm": True}, 202
        )
        wait_operation(keep)
        assert (
            api("/catalog/deployments")[0]["state"] == "retained"
            and set(volumes()) == before
        )
        api("/apps/" + owner, expected=404)
        restore = api(path + "/restore", "POST", {"confirm": True}, 202)
        wait_operation(restore)
        assert marker() == MARKER
        verify_binding()
        erase = api(
            path + "/remove", "POST", {"retain_data": False, "confirm": True}, 202
        )
        wait_operation(erase)
        assert not api("/catalog/deployments") and not volumes()
        assert "catalog.update" in {event["action"] for event in api("/audit")}
        openlist_port = free_port()
        openlist = api(
            "/catalog/deployments",
            "POST",
            {
                "template_id": "openlist",
                "name": "OpenList catalog fixture",
                "version": "4.2.0",
                "ports": {"http": openlist_port},
                "confirm": True,
            },
            202,
        )
        owner = openlist["deployment_id"]
        wait_operation(openlist)
        openlist_app = next(row for row in api("/apps") if row["id"] == owner)
        assert (
            docker(
                "exec", openlist_app["container_id"], "id", "-u", capture=True
            ).strip()
            == "1001"
        )
        with opener.open(
            f"http://127.0.0.1:{openlist_port}/ping", timeout=10
        ) as response:  # noqa: S310
            assert response.status == 200
        # Include a leading dash and shell metacharacters in a disposable secret.
        replacement = "--quoted '$ " + secrets.token_urlsafe(20)
        binding = api(
            "/passwords",
            "POST",
            {"application": "OpenList", "username": "admin", "password": replacement},
            201,
        )
        assert api(
            f"/catalog/deployments/{owner}/openlist-password",
            "POST",
            {"password_id": binding["id"]},
        )["updated"]
        request = Request(  # noqa: S310 - disposable OpenList on loopback
            f"http://127.0.0.1:{openlist_port}/api/auth/login",
            data=json.dumps({"username": "admin", "password": replacement}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with opener.open(request, timeout=10) as response:
            assert json.load(response)["code"] == 200
        api_logs = compose("logs", "--no-color", "api", capture=True)
        assert replacement not in api_logs and test_password not in api_logs
        erase_openlist = api(
            "/catalog/deployments/" + owner + "/remove",
            "POST",
            {"retain_data": False, "confirm": True},
            202,
        )
        wait_operation(erase_openlist)
        assert not api("/catalog/deployments") and not volumes()
        print(
            "Catalog Compose smoke passed: Caddy, OpenList, preflight, failed update recovery, upgrade, restart, retain, restore and erase."
        )
    except Exception:
        compose("logs", "--no-color", "--tail", "30", check=False)
        raise
    finally:
        if owner:
            remaining = ids("--filter", f"label=io.nexus.deployment={owner}")
            if remaining:
                docker("rm", "-f", *remaining, capture=True, check=False)
            networks = docker(
                "network",
                "ls",
                "-q",
                "--filter",
                f"name=nexusapp-{owner.replace('-', '')[:12]}-",
                capture=True,
            ).splitlines()
            if networks:
                docker("network", "rm", *networks, capture=True, check=False)
            remaining_volumes = volumes()
            if remaining_volumes:
                docker("volume", "rm", *remaining_volumes, capture=True, check=False)
        docker("rm", "-f", port_conflict_name, capture=True, check=False)
        compose("down", "--volumes", check=False)
        docker("volume", "rm", "-f", catalog_volume, capture=True, check=False)


if __name__ == "__main__":
    temp_root = "/tmp" if os.name != "nt" else None  # noqa: S108 - Docker Desktop macOS bind mount
    with TemporaryDirectory(prefix="nexus-catalog-smoke-", dir=temp_root) as task:
        run_smoke(Path(task).resolve())
