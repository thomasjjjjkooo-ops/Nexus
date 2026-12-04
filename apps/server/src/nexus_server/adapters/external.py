from httpx2 import Client, HTTPError

from nexus_server.adapters.base import Health, Runtime, ServiceStatus
from nexus_server.db import Application


class HttpProbe:
    def __init__(self, client: Client, targets: frozenset[str]) -> None:
        self.client = client
        self.targets = targets

    def check(self, url: str | None) -> Health:
        if url is None or url not in self.targets:
            return "unknown"
        try:
            with self.client.stream("GET", url, follow_redirects=False) as response:
                return "healthy" if response.is_success else "unhealthy"
        except HTTPError:
            return "unreachable"


class ExternalAdapter:
    def __init__(self, probe: HttpProbe) -> None:
        self.probe = probe

    def status(self, app: Application) -> ServiceStatus:
        health = self.probe.check(app.health_url)
        state: Runtime = "unknown"
        if health in ("healthy", "unhealthy"):
            state = "online"
        elif health == "unreachable":
            state = "offline"
        return ServiceStatus.current(state=state, health=health)
