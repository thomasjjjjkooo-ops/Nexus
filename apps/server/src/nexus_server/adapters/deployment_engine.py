import os
import re
import shutil
import signal
import socket
import subprocess
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic

from httpx2 import HTTPError

from nexus_server.adapters.docker import DockerAdapter
from nexus_server.catalog import DeploymentPlan, ResourceRequirements
from nexus_server.problem import ApiProblem

OWNER_LABEL = "io.nexus.deployment"
COPY_IMAGE = "alpine:3.23.4@sha256:5b10f432ef3da1b8d4c7eb6c487f2f5a8f096bc91145e68878dd4a5019afde11"


class DockerCommandError(Exception):
    pass


def error_detail(output: str) -> str:
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", output)
    text = re.sub(r"(https?://)[^/\s@]+@", r"\1[redacted]@", text)
    text = re.sub(
        r"(?i)(password|token|secret|api[_-]?key)(\s*[=:]\s*)[^\s]+",
        r"\1\2[redacted]",
        text,
    )
    return text.strip()[-1600:]


def _format_dotenv_value(value: str) -> str:
    if not any(char in value for char in "'\r\n") and not value.endswith("\\"):
        return f"'{value}'"
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "$$")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )
    return f'"{escaped}"'


class DeploymentEngine:
    def __init__(
        self, docker: DockerAdapter, docker_socket: str | None, runtime_scope: str
    ):
        self.docker = docker
        self.socket = docker_socket
        self.runtime_scope = runtime_scope
        self.closing = Event()

    def executable(self) -> str:
        candidates = [shutil.which("docker")]
        if os.name == "nt":
            local_app_data = os.environ.get("LOCALAPPDATA")
            if local_app_data:
                candidates.append(
                    str(
                        Path(local_app_data)
                        / "Programs"
                        / "DockerDesktop"
                        / "resources"
                        / "bin"
                        / "docker.exe"
                    )
                )
            candidates.append(
                r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
            )
        else:
            candidates.append("/Applications/Docker.app/Contents/Resources/bin/docker")
        path = next(
            (
                candidate
                for candidate in candidates
                if candidate and Path(candidate).is_file()
            ),
            "",
        )
        if not self.socket:
            raise ApiProblem(
                503,
                "docker_disabled",
                "Enable local Docker access before deploying from the catalog.",
            )
        if not path:
            raise ApiProblem(
                503,
                "compose_unavailable",
                "The local Docker CLI and Compose plugin are required.",
            )
        return path

    def run(
        self, *arguments: str, timeout: int = 900, private_input: bytes | None = None
    ) -> str:
        if self.closing.is_set():
            raise InterruptedError("Deployment worker is shutting down.")
        # The deployment CLI uses the same explicit Unix socket as status and capability checks.
        environment = {
            key: value
            for key, value in os.environ.items()
            if key
            not in {
                "DOCKER_CONTEXT",
                "DOCKER_TLS_VERIFY",
                "DOCKER_CERT_PATH",
                "DOCKER_API_VERSION",
            }
            and not key.startswith(("COMPOSE_", "NEXUS_"))
        }
        environment["DOCKER_HOST"] = "unix://" + str(self.socket)
        command = [self.executable(), *arguments]
        private = private_input is not None
        with subprocess.Popen(  # noqa: S603
            command,
            env=environment,
            stdin=subprocess.PIPE if private else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL if private else subprocess.PIPE,
            stderr=subprocess.DEVNULL if private else subprocess.PIPE,
            start_new_session=os.name == "posix",
        ) as process:
            deadline = monotonic() + timeout
            while True:
                try:
                    stdout, stderr = process.communicate(input=private_input, timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    private_input = None
                    if self.closing.is_set() or monotonic() >= deadline:
                        if os.name == "posix":
                            with suppress(ProcessLookupError):
                                os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                        process.communicate()
                        if self.closing.is_set():
                            raise InterruptedError(
                                "Deployment worker is shutting down."
                            ) from None
                        raise DockerCommandError(
                            f"Docker command timed out after {timeout} seconds."
                        ) from None
            if process.returncode:
                raise DockerCommandError(
                    error_detail((stderr or stdout or b"").decode("utf-8", "replace"))
                    or f"Docker exited with status {process.returncode}."
                )
            return (stdout or b"").decode("utf-8", "replace").strip()

    def reset_openlist_password(
        self, container_id: str, owner: str, password: str
    ) -> None:
        container = self.docker.inspect(container_id)
        if (
            container["Config"]["Labels"].get(OWNER_LABEL) != owner
            or not container["State"]["Running"]
        ):
            raise ApiProblem(
                409,
                "container_missing",
                "The active OpenList container is unavailable.",
            )
        if "\x00" in password:
            raise ApiProblem(
                422, "invalid_password", "OpenList passwords cannot contain NUL."
            )
        # OpenList echoes passwords and may exit zero on database errors.
        # Check the success line without returning the output or passing the
        # password in Docker arguments. Preserve trailing newlines from stdin.
        script = (
            "set -o pipefail; password=$(cat; printf .); "
            './openlist admin set -- "${password%.}" 2>/dev/null '
            '| grep -Fx "admin user has been updated:" >/dev/null'
        )
        try:
            self.run(
                "exec",
                "-i",
                container_id,
                "sh",
                "-c",
                script,
                timeout=30,
                private_input=password.encode(),
            )
        except DockerCommandError:
            raise ApiProblem(
                502,
                "openlist_password_reset_failed",
                "OpenList did not confirm the admin password change.",
            ) from None

    def compose(
        self,
        plan: DeploymentPlan,
        *arguments: str,
        timeout: int = 900,
        secrets: dict[str, str] | None = None,
    ) -> str:
        with TemporaryDirectory(prefix="nexus-compose-") as directory:
            manifest = Path(directory) / "compose.yaml"
            manifest.write_text(plan.compose_yaml, encoding="utf-8")
            env_file = Path(directory) / "compose.env"
            lines = [
                f"NEXUS_SECRET_{key}={_format_dotenv_value((secrets or {}).get(key, ''))}"
                for key in plan.secret_bindings
            ]
            env_file.write_text(
                "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
            )
            if os.name == "posix":
                with suppress(OSError):
                    os.chmod(env_file, 0o600)
            return self.run(
                "compose",
                "--ansi",
                "never",
                "--progress",
                "quiet",
                "--env-file",
                str(env_file),
                "--file",
                str(manifest),
                "--project-name",
                plan.project,
                *arguments,
                timeout=timeout,
            )

    def host_info(self) -> dict:
        self.executable()
        return self.docker.request("GET", "/info").json()

    def conflicts(self, ports: set[int], previous_id: str | None = None) -> set[int]:
        containers = self.docker.request("GET", "/containers/json").json()
        occupied = {
            binding["PublicPort"]
            for container in containers
            if container["Id"] != previous_id
            for binding in (container.get("Ports") or ())
            if binding.get("Type") == "tcp" and binding.get("PublicPort") in ports
        }
        if self.runtime_scope == "host":
            own_ports = {
                binding.get("PublicPort")
                for container in containers
                if container["Id"] == previous_id
                for binding in (container.get("Ports") or ())
                if binding.get("Type") == "tcp"
            }
            for port in ports - occupied - own_ports:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                    try:
                        listener.bind(("127.0.0.1", port))
                    except OSError:
                        occupied.add(port)
        return occupied

    def blockers(
        self,
        plan: DeploymentPlan,
        requirements: ResourceRequirements,
        architectures: set[str],
        previous_id: str | None = None,
    ) -> tuple[str | None, list[str]]:
        try:
            info = self.host_info()
            self.run("compose", "version", "--short", timeout=10)
            collisions = self.conflicts(set(plan.ports.values()), previous_id)
        except (ApiProblem, DockerCommandError) as error:
            return None, [str(error)]
        arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(
            info.get("Architecture"), info.get("Architecture")
        )
        errors = []
        if collisions:
            errors.append(
                "Host TCP ports already in use: "
                + ", ".join(map(str, sorted(collisions)))
            )
        if arch not in architectures:
            errors.append(
                f"The selected image is unavailable for Docker architecture {arch or 'unknown'}."
            )
        if (
            info.get("NCPU", 0) < requirements.cpu_cores
            or info.get("MemTotal", 0) < requirements.memory_mib * 1024**2
        ):
            errors.append(
                f"The Docker engine needs at least {requirements.cpu_cores} CPUs and {requirements.memory_mib} MiB RAM."
            )
        if requirements.gpu and "nvidia" not in info.get("Runtimes", {}):
            errors.append("This template requires the NVIDIA container runtime.")
        return arch, errors

    def volume_info(self, name: str) -> dict | None:
        try:
            response = self.docker.require_client().get(f"/volumes/{name}")
        except HTTPError as error:
            raise DockerCommandError(
                "Docker Engine is unavailable while checking the data volume."
            ) from error
        if response.status_code == 404:
            return None
        if not response.is_success:
            raise DockerCommandError(
                f"Docker volume inspection failed with HTTP {response.status_code}."
            )
        return response.json()

    def owned_volume(self, name: str, owner: str) -> bool:
        volume = self.volume_info(name)
        if volume is None:
            return False
        if (volume.get("Labels") or {}).get(OWNER_LABEL) != owner:
            raise DockerCommandError(
                f"Volume {name} is outside this deployment's ownership."
            )
        return True

    def provision_volume(self, name: str, owner: str, *, existing: bool) -> None:
        if self.owned_volume(name, owner):
            return
        if existing:
            raise DockerCommandError(f"Required retained volume {name} is missing.")
        self.run(
            "volume", "create", "--label", f"{OWNER_LABEL}={owner}", name, timeout=15
        )
        if not self.owned_volume(name, owner):
            raise DockerCommandError(
                f"Docker did not create the requested volume {name}."
            )

    def erase_volume(self, name: str, owner: str) -> None:
        if self.owned_volume(name, owner):
            self.run("volume", "rm", name, timeout=20)

    def set_volume_owner(
        self, name: str, owner: str, filesystem_owner: str, helper: str
    ) -> None:
        self.provision_volume(name, owner, existing=True)
        self.run(
            "run",
            "--rm",
            "--name",
            helper,
            "--label",
            f"{OWNER_LABEL}={owner}",
            "--network",
            "none",
            "--read-only",
            "--security-opt",
            "no-new-privileges",
            "--mount",
            f"type=volume,source={name},target=/to",
            COPY_IMAGE,
            "chown",
            filesystem_owner,
            "/to",
        )

    def snapshot_volume(
        self, source: str, target: str, owner: str, helper: str
    ) -> None:
        self.provision_volume(source, owner, existing=True)
        self.provision_volume(target, owner, existing=False)
        self.run(
            "run",
            "--rm",
            "--name",
            helper,
            "--label",
            f"{OWNER_LABEL}={owner}",
            "--network",
            "none",
            "--read-only",
            "--security-opt",
            "no-new-privileges",
            "--mount",
            f"type=volume,source={source},target=/from,readonly",
            "--mount",
            f"type=volume,source={target},target=/to",
            COPY_IMAGE,
            "cp",
            "-a",
            "/from/.",
            "/to/",
        )

    def remove_helpers(self, plan: DeploymentPlan, owner: str) -> None:
        for key in plan.volumes:
            helper = f"{plan.project}-copy-{key}"
            ids = self.run(
                "ps",
                "-aq",
                "--filter",
                f"name=^/{helper}$",
                "--filter",
                f"label={OWNER_LABEL}={owner}",
                timeout=15,
            )
            if ids:
                self.run("rm", "-f", *ids.splitlines(), timeout=20)

    def start(
        self,
        plan: DeploymentPlan,
        owner: str,
        *,
        secrets: dict[str, str] | None = None,
    ) -> str:
        self.compose(
            plan,
            "up",
            "--wait",
            "--no-build",
            "--pull",
            "never",
            "--wait-timeout",
            str(plan.wait_seconds),
            timeout=plan.wait_seconds + 30,
            secrets=secrets,
        )
        identity = self.compose(plan, "ps", "--quiet", "app", timeout=15)
        container = self.docker.inspect(identity)
        if (
            container["Config"]["Labels"].get(OWNER_LABEL) != owner
            or not container["State"]["Running"]
        ):
            raise DockerCommandError(
                "Docker did not start an owned application container."
            )
        return identity

    def down(self, plan: DeploymentPlan) -> None:
        self.compose(plan, "down", "--timeout", "5", timeout=35)
