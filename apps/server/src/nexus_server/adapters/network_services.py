import json
import os
import socket
import ssl
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Literal, overload

from cryptography import x509
from httpx2 import Client, HTTPError

from nexus_server.adapters.deployment_engine import DeploymentEngine, DockerCommandError
from nexus_server.network_policy import APPS, SERVICES
from nexus_server.problem import ApiProblem

COMMANDS = {
    "caddy": (
        "caddy",
        "validate",
        "--adapter",
        "caddyfile",
        "--config",
        "/nexus/candidate",
    ),
    "mihomo": ("/mihomo", "-t", "-d", "/tmp", "-f", "/nexus/candidate"),  # noqa: S108 - in its own container
    "singbox": ("sing-box", "check", "-c", "/nexus/candidate"),
}
RELOAD_CADDY = (
    "caddy",
    "reload",
    "--adapter",
    "caddyfile",
    "--config",
    "/nexus/active",
)
CONFIG_DIRECTORY = Path("/network")


def atomic_config(path: Path, contents: str):
    pending: Path | None = None
    try:
        with NamedTemporaryFile(
            dir=path.parent, mode="w", encoding="utf-8", newline="\n", delete=False
        ) as file:
            pending = Path(file.name)
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())
        os.replace(pending, path)
        pending = None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class NetworkServices:
    def __init__(
        self,
        runtime: DeploymentEngine,
        project: str,
        http: Client,
        directory=CONFIG_DIRECTORY,
    ):
        self.runtime = runtime
        self.project = project
        self.http = http
        self.directory = directory

    def path(self, kind, stage="active"):
        return self.directory / kind / stage

    @overload
    def container(self, kind: str, *, optional: Literal[False] = False) -> str: ...

    @overload
    def container(self, kind: str, *, optional: bool) -> str | None: ...

    def container(self, kind: str, *, optional: bool = False) -> str | None:
        matches = self.runtime.docker.request(
            "GET",
            "/containers/json",
            params={
                "all": "1" if optional else "0",
                "filters": json.dumps(
                    {
                        "label": [
                            f"com.docker.compose.project={self.project}",
                            f"com.docker.compose.service={SERVICES[kind]}",
                            f"io.nexus.network-engine={kind}",
                            "io.nexus.managed=true",
                        ]
                    }
                ),
            },
        ).json()
        if not matches and optional:
            return None
        if len(matches) != 1:
            raise ApiProblem(
                503,
                "network_engine_missing",
                f"Start the authorized {kind} service in this Compose project.",
            )
        return self.runtime.docker.inspect(matches[0]["Id"])["Id"]

    def command(self, kind, args, message, identity=None):
        try:
            self.runtime.run(
                "exec", identity or self.container(kind), *args, timeout=15
            )
        except (DockerCommandError, InterruptedError) as error:
            raise ApiProblem(
                422, "network_engine_rejected", f"{kind}: {message}"
            ) from error

    def validate(self, candidates):
        for kind, text in candidates.items():
            path = self.path(kind, "candidate")
            atomic_config(path, text)
            try:
                self.command(
                    kind,
                    COMMANDS[kind],
                    "The engine rejected the candidate configuration.",
                )
            finally:
                path.unlink(missing_ok=True)

    def activate(self, kind, identity=None):
        identity = identity or self.container(kind)
        container = self.runtime.docker.inspect(identity)
        if kind == "caddy" and container["State"]["Running"]:
            self.command(
                kind, RELOAD_CADDY, "Could not reload the configuration.", identity
            )
        else:
            self.runtime.docker.request(
                "POST", f"/containers/{identity}/restart", params={"t": "3"}
            )

    def reach(self, kind, contents):
        deadline = monotonic() + 7
        while monotonic() < deadline:
            try:
                if kind == "caddy":
                    result = self.http.get(f"http://{SERVICES[kind]}:19080/ready")
                    if (
                        result.is_success
                        and f'respond /ready "{result.text}"' in contents
                    ):
                        return
                else:
                    port = next(
                        port for engine, port in APPS.values() if engine == kind
                    )
                    with socket.create_connection((SERVICES[kind], port), timeout=1):
                        return
            except (HTTPError, OSError):
                pass
            sleep(0.25)
        raise ApiProblem(
            502,
            "network_probe_failed",
            f"{kind}: The managed listener did not become ready.",
        )

    def upstream(self, target):
        try:
            response = self.http.get(str(target.url).rstrip("/") + target.health_path)
            if response.status_code < 400:
                return
        except HTTPError:
            pass
        raise ApiProblem(
            502,
            "network_upstream_unreachable",
            f"Ingress target {target.name} did not pass its reachability check.",
        )

    def egress(self, app, url):
        kind, port = APPS[app]
        start = monotonic()
        try:
            with Client(
                proxy=f"http://{SERVICES[kind]}:{port}", timeout=4.0, trust_env=False
            ) as client:
                result = client.get(str(url))
            if result.status_code < 400:
                return round((monotonic() - start) * 1000)
        except HTTPError:
            pass
        raise ApiProblem(
            502,
            "network_proxy_unreachable",
            f"{app}: The configured egress probe failed.",
        )

    def certificate(self, domain) -> dict:
        try:
            context = ssl.create_default_context()
            # Status reads a peer certificate including locally issued ones. Client trust is separate.
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            with (
                socket.create_connection(
                    (SERVICES["caddy"], 443), timeout=2
                ) as channel,
                context.wrap_socket(channel, server_hostname=domain) as encrypted,
            ):
                peer = encrypted.getpeercert(binary_form=True)
                if not peer:
                    return {"state": "unavailable"}
                certificate = x509.load_der_x509_certificate(peer)
            extension = certificate.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            )
            if domain not in extension.value.get_values_for_type(x509.DNSName):
                return {"state": "mismatch"}
            now = datetime.now(UTC)
            expiry = certificate.not_valid_after_utc
            state = (
                "present"
                if certificate.not_valid_before_utc <= now < expiry
                else "invalid_dates"
            )
            return {
                "state": state,
                "expires_at": expiry.isoformat(),
                "issuer": certificate.issuer.rfc4514_string(),
            }
        except (OSError, ValueError, x509.ExtensionNotFound):
            return {"state": "unavailable"}
