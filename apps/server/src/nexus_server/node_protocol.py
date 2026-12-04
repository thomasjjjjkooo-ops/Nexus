from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress, StringConstraints

OFFLINE_SECONDS = 25
CLOCK_WINDOW = 60
COMMAND_WINDOW = 45
INVITATION_WINDOW = 10 * 60
BODY_LIMIT = 512 * 1024
NodeID = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Tag = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)
]
Bytes = Annotated[int, Field(ge=0, le=2**63 - 1)]
Grant = Literal["inventory", "logs", "lifecycle"]
Action = Literal["start", "stop", "restart", "logs"]
AgentError = Literal[
    "docker_denied", "docker_unavailable", "docker_rejected", "command_expired"
]
ContainerState = Literal[
    "created",
    "running",
    "paused",
    "restarting",
    "exited",
    "dead",
    "removing",
    "unknown",
]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Enrollment(WireModel):
    invitation: str = Field(pattern=r"^nxi_[a-zA-Z0-9_-]{43}$", repr=False)
    public_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")
    proof: str = Field(pattern=r"^[a-zA-Z0-9_-]{86}$")


class Resources(WireModel):
    cpu_count: int = Field(ge=1, le=65535)
    cpu_percent: float | None = Field(default=None, ge=0, le=100)
    memory_total: Bytes | None = None
    memory_used: Bytes | None = None
    disk_total: Bytes | None = None
    disk_used: Bytes | None = None


class NodeContainer(WireModel):
    id: NodeID
    name: str = Field(min_length=1, max_length=128)
    image: str = Field(min_length=1, max_length=240)
    state: ContainerState


class AgentReport(WireModel):
    hostname: Name
    os: Literal["linux", "darwin", "windows"]
    arch: Literal["amd64", "arm64"]
    version: str = Field(pattern=r"^[0-9][A-Za-z0-9.+-]{0,31}$")
    scope: Literal["host", "container"]
    addresses: list[IPvAnyAddress] = Field(default_factory=list, max_length=16)
    resources: Resources
    capabilities: list[Grant] = Field(default_factory=list, max_length=3)
    containers: list[NodeContainer] = Field(default_factory=list, max_length=100)


class CommandResult(WireModel):
    id: UUID
    error: AgentError | None = None
    log_text: str | None = Field(default=None, max_length=16384)
    truncated: bool = False


class Heartbeat(WireModel):
    report: AgentReport
    result: CommandResult | None = None


class NodeCommand(BaseModel):
    id: UUID
    container_id: NodeID
    action: Action
    expires_at: int


class HeartbeatReply(BaseModel):
    acknowledged: UUID | None = None
    command: NodeCommand | None = None


def action_grant(action: Action) -> Grant:
    return "logs" if action == "logs" else "lifecycle"
