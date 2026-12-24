from collections.abc import Iterator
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


class ContainerStats(BaseModel):
    cpu_percent: float | None = None
    memory_used: int | None = None
    memory_limit: int | None = None
    memory_percent: float | None = None
    network_rx_bytes: int | None = None
    network_tx_bytes: int | None = None
    block_read_bytes: int | None = None
    block_write_bytes: int | None = None
    pids: int | None = None


def parse_container_stats(payload: dict) -> ContainerStats:
    cpu_stats = payload.get("cpu_stats") or {}
    pre_stats = payload.get("precpu_stats") or {}
    cpu_usage = cpu_stats.get("cpu_usage") or {}
    pre_usage = pre_stats.get("cpu_usage") or {}
    total_now = cpu_usage.get("total_usage")
    total_prev = pre_usage.get("total_usage")
    sys_now = cpu_stats.get("system_cpu_usage")
    sys_prev = pre_stats.get("system_cpu_usage")
    cpu_percent: float | None = None
    if (
        isinstance(total_now, int)
        and isinstance(total_prev, int)
        and isinstance(sys_now, int)
        and isinstance(sys_prev, int)
        and total_now >= total_prev
        and sys_now > sys_prev
    ):
        online_cpus = cpu_stats.get("online_cpus")
        if not isinstance(online_cpus, int) or online_cpus <= 0:
            percpu = cpu_usage.get("percpu_usage")
            online_cpus = len(percpu) if isinstance(percpu, list) and percpu else 1
        cpu_percent = round(
            ((total_now - total_prev) / (sys_now - sys_prev)) * online_cpus * 100.0, 2
        )

    mem_stats = payload.get("memory_stats") or {}
    mem_usage = mem_stats.get("usage")
    mem_limit = mem_stats.get("limit")
    mem_sub = mem_stats.get("stats") or {}
    memory_used: int | None = None
    memory_limit: int | None = None
    memory_percent: float | None = None
    if isinstance(mem_usage, int) and mem_usage >= 0:
        memory_used = mem_usage
        # cgroup v1, cgroup v2, then old engines. Zero is a valid reading.
        for field in ("total_inactive_file", "inactive_file", "cache"):
            cache = mem_sub.get(field)
            if isinstance(cache, int) and 0 <= cache < mem_usage:
                memory_used -= cache
                break
    if isinstance(mem_limit, int) and mem_limit > 0:
        memory_limit = mem_limit
        if memory_used is not None:
            memory_percent = round((memory_used / memory_limit) * 100.0, 2)

    networks = payload.get("networks") or {}
    rx_bytes: int | None = None
    tx_bytes: int | None = None
    if isinstance(networks, dict) and networks:
        rx_sum = 0
        tx_sum = 0
        for iface in networks.values():
            if isinstance(iface, dict):
                rx_sum += int(iface.get("rx_bytes") or 0)
                tx_sum += int(iface.get("tx_bytes") or 0)
        rx_bytes = rx_sum
        tx_bytes = tx_sum

    blkio = (payload.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
    read_bytes: int | None = None
    write_bytes: int | None = None
    if isinstance(blkio, list) and blkio:
        r_sum = 0
        w_sum = 0
        for entry in blkio:
            if not isinstance(entry, dict):
                continue
            op = str(entry.get("op") or "").lower()
            val = int(entry.get("value") or 0)
            if op == "read":
                r_sum += val
            elif op == "write":
                w_sum += val
        read_bytes = r_sum
        write_bytes = w_sum

    pids_raw = (payload.get("pids_stats") or {}).get("current")
    pids = int(pids_raw) if isinstance(pids_raw, int) and pids_raw >= 0 else None

    return ContainerStats(
        cpu_percent=cpu_percent,
        memory_used=memory_used,
        memory_limit=memory_limit,
        memory_percent=memory_percent,
        network_rx_bytes=rx_bytes,
        network_tx_bytes=tx_bytes,
        block_read_bytes=read_bytes,
        block_write_bytes=write_bytes,
        pids=pids,
    )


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

    def stats(self, container_id: str | None) -> ContainerStats:
        container = self.inspect(container_id)
        if container["State"]["Status"] != "running":
            return ContainerStats()
        payload = self.request(
            "GET",
            f"/containers/{container['Id']}/stats",
            params={"stream": "false"},
        ).json()
        return parse_container_stats(payload if isinstance(payload, dict) else {})

    def stream_logs(
        self,
        container_id: str | None,
        *,
        tail: int = 100,
        max_seconds: int = 120,
        max_bytes: int = 512 * 1024,
    ) -> Iterator[str]:
        container = self.inspect(container_id)
        if container["HostConfig"]["LogConfig"]["Type"] == "none":
            raise ApiProblem(
                409, "logs_unavailable", "Logging is disabled for this container."
            )
        tty = bool(container["Config"].get("Tty"))
        client = self.require_client()
        deadline = monotonic() + max(1, min(max_seconds, 120))
        emitted_bytes = 0
        raw_buf = bytearray()
        line_buf = ""

        def extract_lines(chunk_text: str) -> list[str]:
            nonlocal line_buf
            line_buf += chunk_text
            parts = line_buf.splitlines(keepends=False)
            if line_buf.endswith(("\n", "\r")):
                line_buf = ""
                return parts
            if parts:
                line_buf = parts.pop()
            return parts

        try:
            with client.stream(
                "GET",
                f"/containers/{container['Id']}/logs",
                params={
                    "stdout": "1",
                    "stderr": "1",
                    "follow": "1",
                    "tail": str(tail),
                    "timestamps": "1",
                },
            ) as response:
                docker_error(response)
                for chunk in response.iter_bytes():
                    if not chunk:
                        continue
                    if tty:
                        decoded = chunk.decode("utf-8", errors="replace")
                        emitted_bytes += len(chunk)
                        for line in extract_lines(decoded):
                            yield line
                    else:
                        raw_buf.extend(chunk)
                        while len(raw_buf) >= 8:
                            if raw_buf[0] not in (0, 1, 2, 3) or raw_buf[1:4] != bytes(
                                3
                            ):
                                # Fallback for plain text if engine did not multiplex
                                decoded = bytes(raw_buf).decode(
                                    "utf-8", errors="replace"
                                )
                                emitted_bytes += len(raw_buf)
                                raw_buf.clear()
                                for line in extract_lines(decoded):
                                    yield line
                                break
                            frame_size = int.from_bytes(raw_buf[4:8], "big")
                            if len(raw_buf) < 8 + frame_size:
                                break
                            payload = bytes(raw_buf[8 : 8 + frame_size])
                            del raw_buf[: 8 + frame_size]
                            emitted_bytes += len(payload)
                            decoded = payload.decode("utf-8", errors="replace")
                            for line in extract_lines(decoded):
                                yield line
                    if emitted_bytes >= max_bytes or monotonic() >= deadline:
                        break
        except HTTPError as error:
            raise ApiProblem(
                503, "docker_unreachable", "The Docker engine cannot be reached."
            ) from error
        if line_buf:
            yield line_buf
