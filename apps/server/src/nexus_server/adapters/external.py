from time import monotonic

from httpx2 import Client, HTTPError

from nexus_server.adapters.base import Health, Runtime, ServiceStatus
from nexus_server.db import Application


class HttpProbe:
    def __init__(self, client: Client, targets: frozenset[str]) -> None:
        self.client = client
        self.targets = targets

    def probe(self, url: str | None) -> tuple[Health, int | None]:
        if url is None or url not in self.targets:
            return "unknown", None
        started = monotonic()
        try:
            with self.client.stream("GET", url, follow_redirects=False) as response:
                elapsed_ms = max(0, round((monotonic() - started) * 1000))
                return (
                    "healthy" if response.is_success else "unhealthy",
                    elapsed_ms,
                )
        except HTTPError:
            return "unreachable", None

    def check(self, url: str | None) -> Health:
        return self.probe(url)[0]


class ExternalAdapter:
    def __init__(self, probe: HttpProbe) -> None:
        self.probe = probe

    def status(self, app: Application) -> ServiceStatus:
        health, latency_ms = self.probe.probe(app.health_url)
        state: Runtime = "unknown"
        if health in ("healthy", "unhealthy"):
            state = "online"
        elif health == "unreachable":
            state = "offline"
        return ServiceStatus.current(state=state, health=health, latency_ms=latency_ms)
