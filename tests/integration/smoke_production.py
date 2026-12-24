"""Exercise production HTTPS, Keycloak login, capacity, and backup/restore in Docker."""

import base64
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import (
    HTTPCookieProcessor,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

import yaml
from httpx2 import Client
from httpx2 import HTTPError as ClientError

ROOT = Path(__file__).resolve().parents[2]
KEYCLOAK = "quay.io/keycloak/keycloak:26.6.1@sha256:dea26401d06341095cc4ea9d66896200b55de5ca1daa1d2fcbe58493afa6e0ad"
IDP = "idp.nexus.test"
SUFFIX = "/api/v1"
ADMIN_NAME = "production-admin"
VIEWER_ID = "70403efb-b3ca-4b74-9fe7-877ccd938198"
AGENT_PID_PATH = "/run/nexus-fixture-agent.pid"


def execute(command, *, env=None, stdin=None, check=True):
    return subprocess.run(  # noqa: S603 - fixed local executables with disposable parameters
        command,
        cwd=ROOT,
        env=env,
        input=stdin,
        text=True,
        capture_output=True,
        check=check,
        timeout=300,
    )


def free_ports(count):
    with socket.socket() as first, socket.socket() as second, socket.socket() as third:
        sockets = (first, second, third)[:count]
        for listener in sockets:
            listener.bind(("127.0.0.1", 0))
        return [listener.getsockname()[1] for listener in sockets]


def fixtures(directory, issuer_port, console, oidc_secret, viewer_password):
    openssl = shutil.which("openssl")
    assert openssl
    ca, ca_key = directory / "ca.pem", directory / "ca-key.pem"
    certificate, key = directory / "server.pem", directory / "server-key.pem"
    request = directory / "server.csr"
    extensions = directory / "extensions"
    extensions.write_text(
        f"subjectAltName=DNS:localhost,DNS:{IDP},DNS:node-gateway,IP:127.0.0.1\nextendedKeyUsage=serverAuth\n"
    )
    execute(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-subj",
            "/CN=Nexus test CA",
            "-out",
            str(ca),
            "-keyout",
            str(ca_key),
        ]
    )
    execute(
        [
            openssl,
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            "/CN=localhost",
            "-out",
            str(request),
            "-keyout",
            str(key),
        ]
    )
    execute(
        [
            openssl,
            "x509",
            "-req",
            "-in",
            str(request),
            "-CA",
            str(ca),
            "-CAkey",
            str(ca_key),
            "-CAcreateserial",
            "-days",
            "2",
            "-out",
            str(certificate),
            "-extfile",
            str(extensions),
        ]
    )
    key.chmod(0o644)  # Fixture directory is 0700 on the host.
    realm_file = directory / "nexus-realm.json"
    realm_file.write_text(
        json.dumps(
            {
                "realm": "nexus",
                "enabled": True,
                "sslRequired": "all",
                "clients": [
                    {
                        "clientId": "nexus",
                        "publicClient": False,
                        "secret": oidc_secret,
                        "standardFlowEnabled": True,
                        "directAccessGrantsEnabled": False,
                        "clientAuthenticatorType": "client-secret",
                        "redirectUris": [console + SUFFIX + "/auth/oidc/callback"],
                        "attributes": {"pkce.code.challenge.method": "S256"},
                    }
                ],
                "users": [
                    {
                        "id": VIEWER_ID,
                        "username": "production-viewer",
                        "enabled": True,
                        "firstName": "Nexus",
                        "lastName": "Viewer",
                        "email": "viewer@example.test",
                        "emailVerified": True,
                        "credentials": [
                            {
                                "type": "password",
                                "value": viewer_password,
                                "temporary": False,
                            }
                        ],
                    }
                ],
            }
        )
    )
    realm_file.chmod(0o644)
    services = {
        "api": {
            "environment": {"NEXUS_OIDC_CA_FILE": "/oidc-ca.pem"},
            "volumes": [f"{ca}:/oidc-ca.pem:ro"],
        },
        "idp": {
            "image": KEYCLOAK,
            "command": [
                "start-dev",
                "--import-realm",
                "--http-enabled=false",
                "--https-port",
                str(issuer_port),
                "--hostname",
                f"https://{IDP}:{issuer_port}",
                "--https-certificate-file",
                "/fixture-cert.pem",
                "--https-certificate-key-file",
                "/fixture-key.pem",
            ],
            "volumes": [
                f"{certificate}:/fixture-cert.pem:ro",
                f"{key}:/fixture-key.pem:ro",
                f"{realm_file}:/opt/keycloak/data/import/nexus-realm.json:ro",
            ],
            "ports": [f"127.0.0.1:{issuer_port}:{issuer_port}"],
            "networks": {"default": {"aliases": [IDP]}},
        },
    }
    file = directory / "fixture.yaml"
    file.write_text(yaml.safe_dump({"services": services}))
    return file


def session(ca):
    cookies = CookieJar()
    opener = build_opener(
        ProxyHandler({}),
        HTTPSHandler(context=ssl.create_default_context(cafile=ca)),
        HTTPCookieProcessor(cookies),
    )

    def call(origin, path, *, data=None, method=None, status=200):
        request = Request(  # noqa: S310 - fixed loopback test endpoint
            origin + path,
            data=json.dumps(data).encode() if data is not None else None,
            headers={"Content-Type": "application/json", "X-Nexus-Request": "1"},
            method=method or ("POST" if data is not None else "GET"),
        )
        try:
            result = opener.open(request, timeout=12)
        except HTTPError as reply:
            result = reply
        with result:
            assert result.status == status, (
                f"{request.method} {path}: got {result.status}, expected {status}"
            )
            raw = result.read()
            return (
                json.loads(raw)
                if result.headers.get_content_type() == "application/json"
                else raw
            ), result.headers

    return call, cookies


def wait(test, timeout=90):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if test():
            return
        sleep(0.5)
    raise AssertionError("The disposable service did not reach the expected state.")


def cli_rss(output):
    return int(re.search(r"VmRSS:\s+(\d+)", output).group(1)) / 1024


def run(directory):
    docker = shutil.which("docker")
    node = shutil.which("node")
    assert docker and node
    name = "nexus-production-smoke-" + secrets.token_hex(4)
    admin = {"username": ADMIN_NAME, "password": secrets.token_urlsafe(24)}
    viewer_password, oidc_secret = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    console_port, issuer_port, gateway_port = free_ports(3)
    # The fixture binds IPv4 only. Avoid timing out on ::1 for each Windows
    # connection while measuring HTTPS management request latency.
    console = f"https://127.0.0.1:{console_port}"
    issuer = f"https://{IDP}:{issuer_port}/realms/nexus"
    fixture = fixtures(directory, issuer_port, console, oidc_secret, viewer_password)
    ca = directory / "ca.pem"
    db_key = directory / "backup-key"
    db_key.write_bytes(base64.urlsafe_b64encode(secrets.token_bytes(32)))
    oidc_key = directory / "oidc-secret"
    oidc_key.write_text(oidc_secret)
    db_key.chmod(0o644)
    oidc_key.chmod(0o644)
    backups = directory / "backups"
    backups.mkdir()
    backups.chmod(
        0o777
    )  # This private temporary fixture is shared by Docker's non-root UID.
    files = [
        "compose.yaml",
        "compose.production.yaml",
        "compose.oidc.yaml",
        "compose.backup.yaml",
        str(fixture),
    ]
    raw_agent = os.environ.get("NEXUS_SMOKE_AGENT")
    if raw_agent:
        files.append("compose.nodes.yaml")
    environment = {
        **os.environ,
        "NEXUS_PUBLIC_HOST": "127.0.0.1",
        "NEXUS_AI_ENCRYPTION_KEY": "development-only-fixture",
        "NEXUS_CONSOLE_BIND": "127.0.0.1",
        "NEXUS_HTTPS_PORT": str(console_port),
        "NEXUS_CONSOLE_TLS_CERT": str(directory / "server.pem"),
        "NEXUS_CONSOLE_TLS_KEY": str(directory / "server-key.pem"),
        "NEXUS_OIDC_ISSUER": issuer,
        "NEXUS_PUBLIC_ORIGIN": console,
        "NEXUS_OIDC_CLIENT_ID": "nexus",
        "NEXUS_OIDC_SECRET_PATH": str(oidc_key),
        "NEXUS_BACKUP_DIRECTORY": str(backups),
        "NEXUS_BACKUP_KEY_PATH": str(db_key),
        "NEXUS_NODE_PORT": str(gateway_port),
        "NEXUS_NODE_BIND": "127.0.0.1",
        "NEXUS_NODE_TLS_CERT": str(directory / "server.pem"),
        "NEXUS_NODE_TLS_KEY": str(directory / "server-key.pem"),
    }

    def docker_call(*args, **options):
        return execute([docker, *args], env=environment, **options)

    def project(project_name, *args, **options):
        flags = [item for file in files for item in ("-f", file)]
        return docker_call(
            "compose",
            "--env-file",
            os.devnull,
            "-p",
            project_name,
            *flags,
            *args,
            **options,
        )

    def compose(*args, **options):
        return project(name, *args, **options)

    def manage(*args):
        return compose(
            "exec", "-T", "api", "python", "-m", "nexus_server.accounts", *args
        )

    def ensure_idp():
        # Connect to loopback without changing DNS and verify the fixture CA and issuer host.
        try:
            with Client(
                verify=ssl.create_default_context(cafile=ca), trust_env=False, timeout=5
            ) as probe:
                response = probe.get(
                    f"https://127.0.0.1:{issuer_port}/realms/nexus/.well-known/openid-configuration",
                    headers={"Host": f"{IDP}:{issuer_port}"},
                    extensions={"sni_hostname": IDP},
                )
                return (
                    response.status_code == 200 and response.json()["issuer"] == issuer
                )
        except ClientError:
            return False

    agent_name = name + "-agents"
    restore_name = name + "-restore"
    app_ids = []
    try:
        spec = json.loads(compose("config", "--format", "json").stdout)
        assert not spec["services"]["api"].get("ports")
        assert "NEXUS_AI_ENCRYPTION_KEY" not in spec["services"]["api"]["environment"]
        assert len(spec["services"]["web"]["ports"]) == 1
        compose("up", "--build", "--wait", "--wait-timeout", "150")
        wait(ensure_idp)
        call, cookies = session(ca)
        status, headers = call(console, SUFFIX + "/health")
        assert status["database"] == "ready"
        assert "max-age" in headers["Strict-Transport-Security"]
        assert b"/@vite/client" not in call(console, "/")[0]
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            "import json,sys; from nexus_server.admin import create_admin; from nexus_server.config import Settings; "
            "from nexus_server.db import build_engine; create_admin(build_engine(Settings.from_env().database_url), **json.load(sys.stdin))",
            stdin=json.dumps(admin),
        )
        manage("enroll", "production-viewer", VIEWER_ID, "--role", "viewer")
        call(console, SUFFIX + "/auth/login", data=admin)
        assert call(console, SUFFIX + "/auth/me")[0]["role"] == "administrator"
        call(console, SUFFIX + "/openapi.json", status=404)
        rejected, _ = call(
            console,
            "/mcp/v1/00000000-0000-4000-8000-000000000000",
            data={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            status=401,
        )
        assert rejected["error"]["code"] == "mcp_unauthorized"
        snapshot, _ = call(console, SUFFIX + "/backups", method="POST", status=201)
        assert (backups / snapshot["filename"]).is_file()
        verified, _ = call(
            console, SUFFIX + f"/backups/{snapshot['id']}/verify", method="POST"
        )
        assert verified["verify_status"] == "valid"
        for index in range(100):
            registered, _ = call(
                console,
                SUFFIX + "/apps",
                status=201,
                data={
                    "name": f"Production fixture {index:03d}",
                    "kind": "external",
                    "ui_url": "https://service.example",
                    "health_url": None,
                },
            )
            app_ids.append(registered["id"])
        if raw_agent:
            agent_inputs = directory / "agent-input"
            agent_inputs.mkdir()
            for index in range(20):
                issued, _ = call(
                    console,
                    SUFFIX + "/nodes/invitations",
                    status=201,
                    data={
                        "name": f"Fixture node {index:02d}",
                        "grants": [],
                    },
                )
                (agent_inputs / f"invite-{index}").write_text(issued["token"])
                (agent_inputs / f"key-{index}").write_bytes(
                    base64.b64encode(secrets.token_bytes(32))
                )
            agent = str(Path(raw_agent).resolve())
            program = (
                "import subprocess,time\n"
                "from pathlib import Path\n"
                "agent=[]\n"
                "for i in range(20):\n"
                " agent.append(subprocess.Popen(['/fixture-agent','--server','https://node-gateway:8443',"
                "'--state-dir',f'/tmp/agent-{i}','--state-key-file',f'/fixture/key-{i}','--enroll-token-file',f'/fixture/invite-{i}',"
                "'--ca','/fixture-ca','--heartbeat','10s','--scope','container']))\n"
                " if i == 0:\n"
                f"  Path({AGENT_PID_PATH!r}).write_text(str(agent[0].pid))\n"
                " time.sleep(.25)\n"
                "agent[0].wait()\n"
            )
            docker_call(
                "run",
                "-d",
                "--name",
                agent_name,
                "--network",
                name + "_default",
                "--mount",
                f"type=bind,src={agent},dst=/fixture-agent,readonly",
                "--mount",
                f"type=bind,src={agent_inputs},dst=/fixture,readonly",
                "--mount",
                f"type=bind,src={ca},dst=/fixture-ca,readonly",
                "python:3.12.16-slim-bookworm",
                "python",
                "-c",
                program,
            )

            def twenty_online():
                nodes = call(console, SUFFIX + "/nodes")[0]["nodes"]
                return sum(row["status"] == "online" for row in nodes) == 20

            try:
                wait(twenty_online)
            except AssertionError as error:
                status = [
                    row["status"]
                    for row in call(console, SUFFIX + "/nodes")[0]["nodes"]
                ]
                agent_logs = docker_call("logs", agent_name, check=False).stderr
                raise AssertionError(
                    f"Agent status: {status}\n{agent_logs[-3000:]}"
                ) from error
            pid = docker_call("exec", agent_name, "cat", AGENT_PID_PATH).stdout.strip()
            assert pid.isdecimal()
            agent_memory = cli_rss(
                docker_call("exec", agent_name, "cat", f"/proc/{pid}/status").stdout
            )
            assert agent_memory < 50, agent_memory
            print(
                f"20 independent connected Agent identities, first idle RSS {agent_memory:.1f} MiB.",
                flush=True,
            )

        def sample(path):
            start = monotonic()
            call(console, SUFFIX + path)
            return (monotonic() - start) * 1000

        workloads = [
            ("/apps", "/nodes", "/system/status", "/apps/" + app_ids[0] + "/status")[
                index % 4
            ]
            for index in range(120)
        ]
        with ThreadPoolExecutor(max_workers=4) as executor:
            latencies = sorted(executor.map(sample, workloads))
        p95 = latencies[113]
        idle_rss = cli_rss(compose("exec", "-T", "api", "cat", "/proc/1/status").stdout)
        print(
            f"100 registered applications, 120 HTTPS management requests, P95 {p95:.1f} ms, API RSS {idle_rss:.1f} MiB.",
            flush=True,
        )
        assert idle_rss < 256 and p95 < 200

        execute(
            [node, str(ROOT / "tests/integration/smoke_production_browser.mjs")],
            stdin=json.dumps(
                {
                    "console": console,
                    "idp": IDP,
                    "certificate": str(directory / "server.pem"),
                    "viewerPassword": viewer_password,
                    "app": app_ids[0],
                }
            ),
        )
        print(
            "Chromium completed an authorization-code login against real Keycloak and enforced the viewer role.",
            flush=True,
        )

        auth_cookie = next(
            item.value for item in cookies if item.name == "nexus_session"
        )
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-m",
            "nexus_server.backup",
            "create",
            "/backups/production.nexus",
        )
        compose(
            "exec",
            "-T",
            "api",
            "python",
            "-m",
            "nexus_server.backup",
            "verify",
            "/backups/production.nexus",
        )
        restore_port = free_ports(1)[0]
        environment["NEXUS_HTTPS_PORT"] = str(restore_port)
        project(
            restore_name,
            "run",
            "--rm",
            "--no-deps",
            "api",
            "python",
            "-m",
            "nexus_server.backup",
            "restore",
            "/backups/production.nexus",
            "--destination",
            "/data/nexus.db",
        )
        project(restore_name, "up", "--wait", "--wait-timeout", "90", "api", "web")
        restored = f"https://127.0.0.1:{restore_port}"
        fresh, restored_cookies = session(ca)

        def restored_ready():
            try:
                return fresh(restored, SUFFIX + "/health")[0]["database"] == "ready"
            except (URLError, AssertionError):
                return False

        wait(restored_ready, timeout=30)
        cookie = next(item for item in cookies if item.value == auth_cookie)
        restored_cookies.set_cookie(cookie)
        fresh(restored, SUFFIX + "/auth/me", status=401)
        fresh(restored, SUFFIX + "/auth/login", data=admin)
        assert len(fresh(restored, SUFFIX + "/apps")[0]) == 100
        assert all(
            row["status"] == "revoked"
            for row in fresh(restored, SUFFIX + "/nodes")[0]["nodes"]
        )
        form = project(
            restore_name,
            "exec",
            "-T",
            "api",
            "python",
            "-m",
            "nexus_server.accounts",
            "list",
        ).stdout
        assert "production-viewer viewer disabled" in form
        project(restore_name, "kill", "-s", "SIGKILL", "api")
        project(restore_name, "up", "--wait", "--wait-timeout", "90", "api", "web")
        wait(restored_ready, timeout=30)
        assert len(fresh(restored, SUFFIX + "/apps")[0]) == 100
        logs = compose("logs", "--no-color", "api", "web").stdout
        assert all(
            value not in logs
            for value in (oidc_secret, viewer_password, admin["password"], auth_cookie)
        )
        print(
            "Verified encrypted live backup, fresh-volume restore, session and identity revocation, and forced API restart.",
            flush=True,
        )
    finally:
        docker_call("rm", "-f", agent_name, check=False)
        project(restore_name, "down", "--volumes", check=False)
        environment["NEXUS_HTTPS_PORT"] = str(console_port)
        compose("down", "--volumes", check=False)


def main():
    with TemporaryDirectory(prefix="nexus-production-smoke-") as fixture:
        try:
            run(Path(fixture))
        except subprocess.CalledProcessError as error:
            details = re.sub(
                r"((?:nexus_session|nexus_oidc|code|state)=)[A-Za-z0-9_.-]+",
                r"\1[redacted]",
                error.stderr or error.stdout or "",
            )
            raise RuntimeError(
                f"Disposable command failed ({error.returncode}):\n{details[-8000:]}"
            ) from None


if __name__ == "__main__":
    main()
