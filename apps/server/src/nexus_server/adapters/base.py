from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel

from nexus_server.db import Application

Operation = Literal["start", "stop", "restart"]
Capability = Literal["start", "stop", "restart", "logs"]
Health = Literal["healthy", "unhealthy", "starting", "unreachable", "unknown"]
Runtime = Literal[
    "online",
    "offline",
    "running",
    "stopped",
    "paused",
    "restarting",
    "missing",
    "unknown",
]


class ServiceStatus(BaseModel):
    state: Runtime = "unknown"
    health: Health = "unknown"
    checked_at: datetime
    capabilities: list[Capability] = []

    @classmethod
    def current(
        cls,
        state: Runtime = "unknown",
        health: Health = "unknown",
        capabilities: list[Capability] | None = None,
    ) -> "ServiceStatus":
        return cls(
            state=state,
            health=health,
            checked_at=datetime.now(UTC),
            capabilities=capabilities or [],
        )


class ServiceAdapter(Protocol):
    def status(self, app: Application) -> ServiceStatus: ...
