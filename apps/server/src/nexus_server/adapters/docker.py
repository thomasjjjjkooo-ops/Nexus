from time import monotonic
from typing import cast

from httpx2 import Client, HTTPError, Response
from pydantic import BaseModel

from nexus_server.adapters.base import (
    Capability,
    Health,
    Operation,
    Runtime,
    ServiceStatus,
)
from nexus_server.adapters.external import HttpProbe
from nexus_server.db import Application
from nexus_server.problem import ApiProblem

MANAGED_LABEL = "io.nexus.managed"
LOG_LIMIT = 256 * 1024
RUNTIMES: dict[str, Runtime] = {
    "created": "stopped",
    "running": "running",
    "paused": "paused",
    "restarting": "restarting",
    "exited": "stopped",
    "dead": "stopped",
}
OPERATIONS: dict[str, tuple[Operation, ...]] = {
    "created": ("start",),
    "running": ("stop", "restart"),
    "restarting": ("stop",),
    "exited": ("start",),
}


class ContainerSummary(BaseModel):
    id: str
    name: str
    image: str
    state: str


class LogOutput(BaseModel):
    text: str
    truncated: bool


def docker_error(response: Response) -> None:
    if response.status_code == 404:
        raise ApiProblem(
            404, "container_missing", "The registered container no longer exists."
        )
    if not response.is_success and response.status_code != 304:
        raise ApiProblem(
            502, "docker_request_failed", "Docker rejected the requested operation."
        )


def decode_multiplexed_logs(data: bytes) -> str:
    content = bytearray()
    cursor = 0
    while len(data) - cursor >= 8:
        if data[cursor] not in (0, 1, 2, 3) or data[cursor + 1 : cursor + 4] != bytes(
            3
        ):
            raise ApiProblem(
                502, "docker_log_format", "Docker returned an unsupported log format."
            )
        size = int.from_bytes(data[cursor + 4 : cursor + 8], "big")
        cursor += 8
        content.extend(data[cursor : cursor + size])
        cursor += size
    return content.decode("utf-8", errors="replace")


class DockerAdapter:
    def __init__(self, client: Client | None, probe: HttpProbe) -> None:
        self.client = client
        self.probe = probe

    def require_client(self) -> Client:
        if self.client is None:
            raise ApiProblem(
                503, "docker_disabled", "Docker is disabled on this Nexus instance."
            )
        return self.client

    def request(self, method: str, endpoint: str, **parameters) -> Response:
        try:
            response = self.require_client().request(method, endpoint, **parameters)
        except HTTPError as error:
            raise ApiProblem(
                503, "docker_unreachable", "The Docker engine cannot be reached."
            ) from error
        docker_error(response)
        return response

    def containers(self) -> list[ContainerSummary]:
        response = self.request(
            "GET",
            "/containers/json",
            params={"all": "1", "filters": '{"label":["io.nexus.managed=true"]}'},
        )
        return [
            ContainerSummary(
                id=item["Id"],
                name=(item.get("Names") or [item["Id"][:12]])[0].lstrip("/"),
                image=item["Image"],
                state=item["State"],
            )
            for item in response.json()
            if (item.get("Labels") or {}).get(MANAGED_LABEL) == "true"
            and not (item.get("Labels") or {}).get("io.nexus.deployment")
        ]

    def inspect(self, container_id: str | None) -> dict:
        if (
            container_id is None
            or len(container_id) != 64
            or any(c not in "0123456789abcdef" for c in container_id)
        ):
            raise ApiProblem(
                403,
                "container_not_authorized",
                "A full authorized Docker container ID is required.",
            )
        data = self.request("GET", f"/containers/{container_id}/json").json()
        labels = data["Config"].get("Labels") or {}
        if data["Id"] != container_id or labels.get(MANAGED_LABEL) != "true":
            raise ApiProblem(
                403,
                "container_not_authorized",
                "The container is outside the Nexus management scope.",
            )
        return data

    def status(self, app: Application) -> ServiceStatus:
        started = monotonic()
        try:
            container = self.inspect(app.container_id)
        except ApiProblem as error:
            return ServiceStatus.current(
                state="missing" if error.code == "container_missing" else "unknown"
            )
        inspect_ms = max(0, round((monotonic() - started) * 1000))
        state = container["State"]
        runtime = RUNTIMES.get(state["Status"], "unknown")
        capabilities: list[Capability] = list(OPERATIONS.get(state["Status"], ()))
        if container["HostConfig"]["LogConfig"]["Type"] != "none":
            capabilities.append("logs")
        health: Health = "unknown"
        latency_ms: int | None = None
        if runtime == "running":
            health, probe_ms = self.probe.probe(app.health_url)
            if health == "unknown":
                health_status = (state.get("Health") or {}).get("Status")
                if health_status in ("healthy", "unhealthy", "starting"):
                    health = cast(Health, health_status)
                latency_ms = inspect_ms
            else:
                latency_ms = probe_ms
        return ServiceStatus.current(
            runtime, health, capabilities, latency_ms=latency_ms
        )

    def operate(self, container_id: str | None, operation: Operation) -> None:
        container = self.inspect(container_id)
        if operation not in OPERATIONS.get(container["State"]["Status"], ()):
            raise ApiProblem(
                409,
                "operation_unavailable",
                "The container state does not allow this operation.",
            )
        self.request(
            "POST",
            f"/containers/{container['Id']}/{operation}",
            params={"t": "5"} if operation != "start" else None,
        )

    def logs(self, container_id: str | None, tail: int) -> LogOutput:
        container = self.inspect(container_id)
        if container["HostConfig"]["LogConfig"]["Type"] == "none":
            raise ApiProblem(
                409, "logs_unavailable", "Logging is disabled for this container."
            )
        client = self.require_client()
        data = bytearray()
        deadline = monotonic() + 8
        truncated = False
        try:
            with client.stream(
                "GET",
                f"/containers/{container['Id']}/logs",
                params={"stdout": "1", "stderr": "1", "tail": tail, "timestamps": "1"},
            ) as response:
                docker_error(response)
                for chunk in response.iter_bytes():
                    data.extend(chunk[: LOG_LIMIT + 1 - len(data)])
                    if len(data) > LOG_LIMIT or monotonic() >= deadline:
                        truncated = True
                        break
        except HTTPError as error:
            raise ApiProblem(
                503, "docker_unreachable", "The Docker engine cannot be reached."
            ) from error
        payload = bytes(data[:LOG_LIMIT])
        output = (
            payload.decode("utf-8", errors="replace")
            if container["Config"]["Tty"]
            else decode_multiplexed_logs(payload)
        )
        return LogOutput(text=output, truncated=truncated)
