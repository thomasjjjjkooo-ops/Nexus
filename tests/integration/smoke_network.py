"""Verify ingress, egress, validation and recovery with real Docker components."""

import base64
import json
import os
import secrets
import shutil
import subprocess
from http.client import HTTPConnection
from http.cookiejar import CookieJar
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from smoke_compose import ROOT, wait_for

DOMAIN = "nexus-ingress.test"
TLS_DOMAIN = "nexus-tls.test"
PRIVATE_DOMAIN = "nexus-private.test"
COMFY_DOMAIN = "nexus-comfy.test"
COMFY_PRESET_DOMAIN = "comfy.nexus.localhost"


def fixture(directory, credential):
    image = "python:3.12.16-slim-bookworm"
    fixture_code = ROOT / "tests/integration/network_fixture.py"
    private = directory / "credentials.json"
    private.write_text(json.dumps({"local-auth": credential}))
    spec = {
        "api": {
            "environment": {
                "NEXUS_NETWORK_CREDENTIALS_FILE": "/fixtures/credentials.json"
            },
            "volumes": [f"{private}:/fixtures/credentials.json:ro"],
        },
        **{
            "network-" + mode: {
                "image": image,
                "command": ["python", "/fixtures/network_fixture.py"],
                "volumes": [f"{fixture_code}:/fixtures/network_fixture.py:ro"],
                "environment": {
                    "FIXTURE_MODE": mode,
                    **(
                        {
                            "FIXTURE_PROXY_AUTH": credential["username"]
                            + ":"
                            + credential["password"]
                        }
                        if mode == "proxy"
                        else {}
                    ),
                },
            }
            for mode in ("origin", "proxy")
        },
    }
    overlay = directory / "compose.fixture.yaml"
    overlay.write_text(json.dumps({"services": spec}))
    return overlay


def run(directory):
    docker = shutil.which("docker")
    node = shutil.which("node")
    curl = shutil.which("curl")
    if not docker or not node or not curl:
        raise RuntimeError("Docker CLI, curl and Node.js are required.")
    project = "nexus-net-smoke-" + secrets.token_hex(4)
    credential = {
        "username": "fixture-" + secrets.token_hex(8),
        "password": secrets.token_hex(24),
    }
    account = {"username": "net-smoke", "password": secrets.token_urlsafe(24)}
    private = [*credential.values(), account["password"]]
    override = fixture(directory, credential)
    environment = {
        **os.environ,
        **{
            f"NEXUS_{key}_PORT": "0"
            for key in ("API", "WEB", "INGRESS_HTTP", "INGRESS_HTTPS", "COMFY", "CODE")
        },
        "NEXUS_INGRESS_BIND": "127.0.0.1",
        "NEXUS_NETWORK_TARGETS": json.dumps(
            {
                "origin": {
                    "name": "Fixture origin",
                    "url": "http://network-origin:8080",
                    "health_path": "/probe",
                },
                "offline": {
                    "name": "Offline fixture",
                    "url": "http://network-origin:8099",
                    "health_path": "/probe",
                },
                "comfy": {
                    "name": "ComfyUI",
                    "url": "http://comfyui:8188",
                    "health_path": "/system_stats",
                },
            }
        ),
        "NEXUS_NETWORK_PROXY_ENDPOINTS": '[{"host":"network-proxy","port":8080}]',
        "NEXUS_NETWORK_PROBE": "http://network-origin:8080/probe",
    }
    options = [
        "-p",
        project,
        "-f",
        "compose.yaml",
        "-f",
        "compose.docker.yaml",
        "-f",
        "compose.ai-clients.yaml",
        "-f",
        "compose.network.yaml",
        "-f",
        "compose.network-apps.yaml",
        "-f",
        str(override),
    ]
    opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def redact(value):
        for secret in private:
            value = value.replace(secret, "[redacted]")
        return value

    def compose(*args, input_text=None, check=True):
        result = subprocess.run(  # noqa: S603 - fixed Docker CLI and arguments
            [docker, "compose", *options, *args],
            env=environment,
            cwd=ROOT,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=240,
        )
        if check and result.returncode:
            raise AssertionError(f"{args[0]} failed: {redact(result.stderr[-4500:])}")
        return result.stdout.strip()

    def request(
        url, method="GET", body=None, expected=200, host=None, raw=False, extra=None
    ):
        headers = {
            "Content-Type": "application/json",
            "X-Nexus-Request": "1",
            **(extra or {}),
        }
        if host:
            headers["Host"] = host
        req = Request(  # noqa: S310 - loopback acceptance URLs
            url,
            method=method,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        try:
            response = opener.open(req, timeout=70)
        except HTTPError as error:
            response = error
        with response:
            text = response.read().decode()
            assert response.status == expected, (
                url,
                response.status,
                redact(text[:800]),
            )
            return text if raw else json.loads(text)

    def browser_check(url, *, egress=False):
        browser = subprocess.run(  # noqa: S603 - fixed Playwright script
            [node, str(ROOT / "tests/integration/smoke_network_browser.mjs")],
            cwd=ROOT,
            input=json.dumps(
                {"url": url, "account": account, "domain": DOMAIN, "egress": egress}
            ),
            text=True,
            timeout=90,
            capture_output=True,
        )
        assert browser.returncode == 0, redact(browser.stderr[-4500:])

    try:
        print(
            "Starting real Caddy, Mihomo, sing-box, ComfyUI and code-server", flush=True
        )
        compose(
            "up",
            "--build",
            "--wait",
            "--wait-timeout",
            "150",
            "api",
            "web",
            "nexus-ingress",
            "comfyui",
            "code-server",
            "network-origin",
            "network-proxy",
        )
        web = "http://" + compose("port", "web", "5173")
        ingress = "http://" + compose("port", "nexus-ingress", "80")
        port = compose("port", "nexus-ingress", "443").rsplit(":", 1)[1]
        api_root = web + "/api/v1"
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
        request(api_root + "/network", expected=401)
        request(api_root + "/auth/login", "POST", account)

        def api(path="", method="GET", body=None, expected=200):
            return request(api_root + "/network" + path, method, body, expected)

        assert api()["enabled"]
        browser_check(web)
        initial = api()
        assert (
            initial["revision"] == 1
            and initial["policy"]["routes"][0]["domain"] == DOMAIN
        ), initial
        preset = next(
            route
            for route in initial["policy"]["routes"]
            if route["domain"] == COMFY_PRESET_DOMAIN
        )
        assert preset["auth_required"] and preset["auth_roles"] == ["administrator"]
        assert request(ingress + "/probe", host=DOMAIN, raw=True)
        print("Caddy route was validated and applied from the Nexus GUI", flush=True)

        protected = {
            "domain": PRIVATE_DOMAIN,
            "target": "origin",
            "path": "/",
            "tls": "http",
            "allow": ["203.0.113.0/24"],
        }
        tls_rule = {
            "domain": TLS_DOMAIN,
            "target": "origin",
            "path": "/",
            "tls": "internal",
        }
        policy = {
            **initial["policy"],
            "routes": [
                *initial["policy"]["routes"],
                protected,
                tls_rule,
                {**protected, "domain": DOMAIN, "path": "/guard"},
                {"domain": COMFY_DOMAIN, "target": "comfy", "path": "/", "tls": "http"},
            ],
            "nodes": [
                {
                    "name": "test-node",
                    "host": "network-proxy",
                    "port": 8080,
                    "protocol": "http",
                    "credential": "local-auth",
                }
            ],
            "groups": [
                {
                    "name": "test-group",
                    "members": ["direct", "test-node"],
                    "selected": "test-node",
                }
            ],
            "assignments": {"comfyui": "test-group", "code-server": "test-group"},
        }
        proposal = {"revision": 1, "policy": policy}
        diff = api("/preview", "POST", proposal)
        assert {change["engine"] for change in diff if change["text"]} == {
            "caddy",
            "mihomo",
            "singbox",
        }
        assert all(secret not in json.dumps(diff) for secret in private)
        assert "[redacted]" in json.dumps(diff)
        api("/apply", "POST", proposal, 422)
        applied = api("/apply", "POST", {**proposal, "confirm": True})
        assert applied["revision"] == 2
        request(ingress + "/guard", host=DOMAIN, expected=403, raw=True)
        assert request(ingress + "/guardian", host=DOMAIN, raw=True)
        assert (
            request(
                ingress,
                host=PRIVATE_DOMAIN,
                expected=403,
                raw=True,
                extra={"X-Forwarded-For": "203.0.113.10"},
            )
            is not None
        )
        wait_for(
            lambda: api("/tls/" + TLS_DOMAIN)["state"] == "present",
            "Caddy's local certificate did not become available.",
        )
        authority = directory / "ca.crt"
        authority.write_text(
            compose(
                "exec",
                "-T",
                "nexus-ingress",
                "cat",
                "/data/caddy/pki/authorities/local/root.crt",
            )
            + "\n"
        )
        tls = subprocess.run(  # noqa: S603 - fixed curl request to the fixture
            [
                curl,
                "--noproxy",
                "*",
                "--fail",
                "--silent",
                "--show-error",
                "--cacert",
                str(authority),
                "--resolve",
                f"{TLS_DOMAIN}:{port}:127.0.0.1",
                f"https://{TLS_DOMAIN}:{port}/probe",
            ],
            env=environment,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert tls.returncode == 0 and tls.stdout, tls.stderr
        preset_https = subprocess.run(  # noqa: S603 - fixed curl request to the fixture
            [
                curl,
                "--noproxy",
                "*",
                "--silent",
                "--show-error",
                "--cacert",
                str(authority),
                "--resolve",
                f"{COMFY_PRESET_DOMAIN}:{port}:127.0.0.1",
                "--header",
                "Accept: text/html",
                "--output",
                os.devnull,
                "--write-out",
                "%{http_code} %{redirect_url}",
                f"https://{COMFY_PRESET_DOMAIN}:{port}/system_stats",
            ],
            env=environment,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert preset_https.returncode == 0, preset_https.stderr
        assert preset_https.stdout.startswith("302 "), preset_https.stdout
        assert "/__nexus_auth/login?app=comfy&" in preset_https.stdout
        connection = HTTPConnection(ingress.removeprefix("http://"), timeout=8)
        try:
            connection.request(
                "GET",
                "/ws?clientId=nexus-network-smoke",
                headers={
                    "Host": COMFY_DOMAIN,
                    "Connection": "Upgrade",
                    "Upgrade": "websocket",
                    "Sec-WebSocket-Version": "13",
                    "Sec-WebSocket-Key": base64.b64encode(
                        secrets.token_bytes(16)
                    ).decode(),
                },
            )
            assert connection.getresponse().status == 101
        finally:
            connection.close()
        print(
            "Caddy path priority, CIDR, HTTPS and the real ComfyUI WebSocket passed",
            flush=True,
        )

        proxy_ip = compose(
            "exec",
            "-T",
            "network-proxy",
            "python",
            "-c",
            "import socket; print(socket.gethostbyname(socket.gethostname()))",
        )
        response_comfy = compose(
            "exec",
            "-T",
            "comfyui",
            "/opt/venv/bin/python",
            "-c",
            "from urllib.request import urlopen; print(urlopen('http://network-origin:8080/probe').read().decode())",
        )
        response_code = compose(
            "exec",
            "-T",
            "code-server",
            "curl",
            "-fsS",
            "http://network-origin:8080/probe",
        )
        assert response_comfy == response_code == proxy_ip, (
            response_comfy,
            response_code,
            proxy_ip,
        )
        for app in ("comfyui", "code-server"):
            assert api("/test/" + app, "POST")["duration_ms"] >= 0
        print(
            "Real application egress passed via Mihomo and sing-box with proxy authentication",
            flush=True,
        )

        browser_check(web, egress=True)
        applied = api()
        assert applied["revision"] == 3
        policy = applied["policy"]
        assert policy["assignments"] == {
            "comfyui": "test-group",
            "code-server": "direct",
        }
        assert (
            compose(
                "exec",
                "-T",
                "code-server",
                "curl",
                "-fsS",
                "http://network-origin:8080/probe",
            )
            != proxy_ip
        )
        assert (
            compose(
                "exec",
                "-T",
                "comfyui",
                "/opt/venv/bin/python",
                "-c",
                "from urllib.request import urlopen; print(urlopen('http://network-origin:8080/probe').read().decode())",
            )
            == proxy_ip
        )
        print("The GUI changed only code-server to direct egress", flush=True)

        invalid = {**policy, "routes": [*policy["routes"], policy["routes"][0]]}
        api("/preview", "POST", {"revision": 3, "policy": invalid}, 422)
        api("/preview", "POST", {"revision": 2, "policy": policy}, 409)
        assert api()["revision"] == 3 and request(ingress, host=DOMAIN, raw=True)
        before = compose("exec", "-T", "nexus-ingress", "sha256sum", "/nexus/active")
        broken = {
            **policy,
            "routes": [
                {**policy["routes"][0], "target": "offline"},
                *policy["routes"][1:],
            ],
        }
        changed = {"revision": 3, "policy": broken}
        api("/preview", "POST", changed)
        failed = api("/apply", "POST", {**changed, "confirm": True}, 502)
        assert failed["error"]["code"] == "network_rolled_back", failed
        current = api()
        assert (
            current["revision"] == 3
            and current["result"] == "rolled_back"
            and not current["pending"]
        )
        assert current["policy"] == applied["policy"]
        assert (
            compose("exec", "-T", "nexus-ingress", "sha256sum", "/nexus/active")
            == before
        )
        assert request(ingress + "/probe", host=DOMAIN, raw=True)
        compose("restart", "api")
        wait_for(
            lambda: api()["revision"] == 3,
            "The active network revision did not survive restart.",
        )
        assert api("/tls/" + TLS_DOMAIN)["state"] == "present"
        print(
            "Invalid draft was blocked and an unreachable candidate rolled back to the prior live route",
            flush=True,
        )

        assert compose("port", "nexus-ingress", "2019", check=False) == ""
        assert compose("port", "nexus-mihomo", "17891", check=False) == ""
        assert compose("port", "nexus-singbox", "17892", check=False) == ""
        logs = compose("logs", "--no-color")
        assert all(secret not in logs for secret in private), (
            "A fixture credential appeared in ordinary logs."
        )
        print("Network management smoke passed on Docker Desktop", flush=True)
    except Exception:
        print(redact(compose("ps", "-a", check=False)), flush=True)
        output = compose("logs", "--tail", "8", "--no-color", check=False)
        print(redact(output[-8500:]), flush=True)
        raise
    finally:
        compose("down", "--volumes", "--timeout", "8")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="nexus-network-") as root:
        run(Path(root))
