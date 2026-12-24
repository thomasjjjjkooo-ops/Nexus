from secrets import token_urlsafe
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from nexus_server import __version__
from nexus_server.applications import audit_event
from nexus_server.auth import (
    AUTH_ERRORS,
    Admin,
    Observe,
    require_write_header,
    token_digest,
)
from nexus_server.db import NodeInvitation, NodeOperation, RemoteNode
from nexus_server.node_protocol import (
    INVITATION_WINDOW,
    OFFLINE_SECONDS,
    Action,
    AgentError,
    AgentReport,
    Grant,
    Name,
    NodeID,
    Tag,
    WireModel,
    action_grant,
)
from nexus_server.problem import ApiProblem

router = APIRouter(prefix="/api/v1/nodes", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]


class InviteInput(WireModel):
    name: Name
    grants: list[Grant] = Field(default_factory=list, max_length=3)

    @field_validator("grants")
    @classmethod
    def check_grants(cls, grants):
        grants = list(dict.fromkeys(grants))
        if grants and "inventory" not in grants:
            raise ValueError("Inventory is required to authorize Docker operations.")
        return grants


class InvitationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    grants: list[Grant]
    expires_at: int
    used_at: int | None
    revoked_at: int | None


class IssuedInvitation(InvitationView):
    token: str


class Metadata(WireModel):
    name: Name
    group_name: Name | None = Field(default=None, max_length=80)
    tags: list[Tag] = Field(default_factory=list, max_length=12)


MaintenanceReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]


class MaintenanceInput(WireModel):
    enabled: bool
    reason: MaintenanceReason | None = None
    cancel_running: bool = False
    unload_models: bool = False


class NodeView(Metadata):
    model_config = ConfigDict(from_attributes=True)

    id: NodeID
    grants: list[Grant]
    status: Literal["online", "offline", "revoked"]
    maintenance: bool = False
    maintenance_at: int | None = None
    maintenance_reason: str | None = None
    active_compute_jobs: int = 0
    loaded_compute_models: int = 0
    drain_state: Literal["idle", "draining", "drained"] = "idle"
    agent_version: str | None = None
    recommended_version: str = __version__
    version_outdated: bool = False
    missing_capabilities: list[Grant] = Field(default_factory=list)
    report: AgentReport | None
    registered_at: int
    last_seen: int | None


class MaintenanceResult(BaseModel):
    node: NodeView
    canceled_jobs: int = 0
    queued_unloads: int = 0


class RegistryView(BaseModel):
    enabled: bool
    recommended_agent_version: str = __version__
    nodes: list[NodeView]


class CommandInput(WireModel):
    container_id: NodeID
    action: Action


class OperationView(CommandInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    state: Literal["queued", "dispatched", "succeeded", "failed", "expired", "unknown"]
    created_at: int
    error: AgentError | None


class OperationDetail(OperationView):
    log_text: str | None
    truncated: bool


def node_status(node, now):
    if node.revoked_at is not None:
        return "revoked"
    if node.last_seen is None or node.last_seen + OFFLINE_SECONDS <= now:
        return "offline"
    return "online"


def _parse_semver(version_text: str | None) -> tuple[int, int, int] | None:
    if not version_text:
        return None
    core = version_text.split("-", 1)[0].split("+", 1)[0]
    parts = core.split(".")
    if len(parts) < 2 or len(parts) > 3:
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def node_view(node, *, db=None, compute=None):
    active_jobs, loaded_models = (
        compute.node_drain_counts(db, node.id)
        if db is not None and compute is not None
        else (0, 0)
    )
    maintenance = node.maintenance_at is not None and node.revoked_at is None
    drain_state: Literal["idle", "draining", "drained"] = (
        "idle" if not maintenance else ("draining" if active_jobs > 0 else "drained")
    )
    report_dict = node.report if isinstance(node.report, dict) else None
    agent_version = (
        str(report_dict.get("version"))
        if report_dict and report_dict.get("version")
        else None
    )
    cur_ver = _parse_semver(agent_version)
    rec_ver = _parse_semver(__version__)
    version_outdated = cur_ver is not None and rec_ver is not None and cur_ver < rec_ver
    reported_caps = set(report_dict.get("capabilities") or []) if report_dict else set()
    missing_caps = (
        [grant for grant in (node.grants or []) if grant not in reported_caps]
        if report_dict is not None
        else []
    )
    return NodeView.model_validate(
        {
            "id": node.id,
            "name": node.name,
            "group_name": node.group_name,
            "tags": node.tags,
            "grants": node.grants,
            "report": node.report,
            "registered_at": node.registered_at,
            "last_seen": node.last_seen,
            "status": node_status(node, int(time())),
            "agent_version": agent_version,
            "recommended_version": __version__,
            "version_outdated": version_outdated,
            "missing_capabilities": missing_caps,
            "maintenance": maintenance,
            "maintenance_at": node.maintenance_at if maintenance else None,
            "maintenance_reason": node.maintenance_reason if maintenance else None,
            "active_compute_jobs": active_jobs,
            "loaded_compute_models": loaded_models,
            "drain_state": drain_state,
        }
    )


def operation_state(operation, now):
    if operation.expires_at <= now:
        return {"queued": "expired", "dispatched": "unknown"}.get(
            operation.state, operation.state
        )
    return operation.state


def operation_view(operation, *, detail=False):
    schema = OperationDetail if detail else OperationView
    value = schema.model_validate(operation)
    return value.model_copy(update={"state": operation_state(operation, int(time()))})


def require_enabled(request):
    if not request.app.state.settings.nodes_enabled:
        raise ApiProblem(
            503,
            "nodes_disabled",
            "Enable the HTTPS node gateway before enrolling nodes.",
        )


def find_node(db, identity):
    node = db.get(RemoteNode, identity)
    if node is None:
        raise ApiProblem(404, "node_missing", "The registered node was not found.")
    return node


def lock_node(db, identity):
    # Updating before reading serializes control-plane writes with the separate gateway.
    db.execute(
        update(RemoteNode)
        .where(RemoteNode.id == identity)
        .values(last_seen=RemoteNode.last_seen)
    )
    return find_node(db, identity)


@router.get("", operation_id="listNodes")
def list_nodes(request: Request, _admin: Observe) -> RegistryView:
    compute = getattr(request.app.state, "compute", None)
    with Session(request.app.state.engine) as db:
        return RegistryView(
            enabled=request.app.state.settings.nodes_enabled,
            nodes=[
                node_view(node, db=db, compute=compute)
                for node in db.scalars(
                    select(RemoteNode)
                    .order_by(RemoteNode.name, RemoteNode.id)
                    .limit(200)
                )
            ],
        )


@router.get("/invitations", operation_id="listNodeInvitations")
def list_invitations(request: Request, _admin: Admin) -> list[InvitationView]:
    with Session(request.app.state.engine) as db:
        return [
            InvitationView.model_validate(row)
            for row in db.scalars(
                select(NodeInvitation)
                .order_by(NodeInvitation.created_at.desc(), NodeInvitation.id)
                .limit(50)
            )
        ]


@router.post(
    "/invitations",
    operation_id="issueNodeInvitation",
    status_code=201,
    dependencies=WRITE,
)
def invite(payload: InviteInput, request: Request, admin: Admin) -> IssuedInvitation:
    require_enabled(request)
    now = int(time())
    token = "nxi_" + token_urlsafe(32)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = NodeInvitation(
            id=str(uuid4()),
            token_hash=token_digest(token),
            name=payload.name,
            grants=payload.grants,
            created_at=now,
            expires_at=now + INVITATION_WINDOW,
        )
        db.add(row)
        db.add(audit_event(admin.username, "node.invite", row.id))
        db.commit()
        return IssuedInvitation(
            **InvitationView.model_validate(row).model_dump(), token=token
        )


@router.delete(
    "/invitations/{identity}",
    operation_id="revokeNodeInvitation",
    status_code=204,
    dependencies=WRITE,
)
def revoke_invitation(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        changed = db.scalar(
            update(NodeInvitation)
            .where(
                NodeInvitation.id == str(identity),
                NodeInvitation.used_at.is_(None),
                NodeInvitation.revoked_at.is_(None),
            )
            .values(revoked_at=int(time()))
            .returning(NodeInvitation.id)
        )
        if changed is None:
            raise ApiProblem(
                409, "node_invitation_unavailable", "This invitation cannot be revoked."
            )
        db.add(audit_event(admin.username, "node.invite.revoke", str(identity)))
        db.commit()
    return Response(status_code=204)


@router.put("/{identity}", operation_id="editNodeMetadata", dependencies=WRITE)
def edit_node(
    identity: NodeID, payload: Metadata, request: Request, admin: Admin
) -> NodeView:
    compute = getattr(request.app.state, "compute", None)
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        node = lock_node(db, identity)
        node.name = payload.name
        node.group_name = payload.group_name
        node.tags = list(dict.fromkeys(payload.tags))
        db.add(audit_event(admin.username, "node.edit", identity))
        db.commit()
        return node_view(node, db=db, compute=compute)


@router.put(
    "/{identity}/maintenance",
    operation_id="setNodeMaintenance",
    dependencies=WRITE,
)
def set_maintenance(
    identity: NodeID, payload: MaintenanceInput, request: Request, admin: Admin
) -> MaintenanceResult:
    compute = getattr(request.app.state, "compute", None)
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        node = lock_node(db, identity)
        if node.revoked_at is not None:
            raise ApiProblem(
                409,
                "node_revoked",
                "Revoked nodes cannot enter or leave maintenance mode.",
            )
        canceled_jobs = 0
        queued_unloads = 0
        if payload.enabled:
            already = node.maintenance_at is not None
            if not already:
                node.maintenance_at = now
                node.maintenance_reason = payload.reason
            elif payload.reason is not None:
                node.maintenance_reason = payload.reason
            if compute is not None:
                canceled_jobs, queued_unloads = compute.drain_node(
                    db,
                    identity,
                    admin.username,
                    cancel_running=payload.cancel_running,
                    unload_models=payload.unload_models,
                )
            action = (
                "node.maintenance.drain"
                if already and (payload.cancel_running or payload.unload_models)
                else "node.maintenance.enter"
            )
            db.add(audit_event(admin.username, action, identity))
        else:
            node.maintenance_at = None
            node.maintenance_reason = None
            db.add(audit_event(admin.username, "node.maintenance.exit", identity))
        db.commit()
        return MaintenanceResult(
            node=node_view(node, db=db, compute=compute),
            canceled_jobs=canceled_jobs,
            queued_unloads=queued_unloads,
        )


@router.delete(
    "/{identity}", operation_id="revokeNode", status_code=204, dependencies=WRITE
)
def revoke_node(identity: NodeID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        node = lock_node(db, identity)
        if node.revoked_at is None:
            now = int(time())
            node.revoked_at = now
            node.maintenance_at = None
            node.maintenance_reason = None
            db.execute(
                update(NodeOperation)
                .where(
                    NodeOperation.node_id == identity,
                    NodeOperation.state.in_(("queued", "dispatched")),
                )
                .values(expires_at=now)
            )
            db.add(audit_event(admin.username, "node.revoke", identity))
            db.commit()
    return Response(status_code=204)


@router.post(
    "/{identity}/operations",
    operation_id="queueNodeOperation",
    status_code=202,
    dependencies=WRITE,
)
def queue(
    identity: NodeID, payload: CommandInput, request: Request, admin: Admin
) -> OperationView:
    require_enabled(request)
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        node = lock_node(db, identity)
        if node_status(node, now) != "online":
            raise ApiProblem(409, "node_offline", "The node is offline or revoked.")
        report = AgentReport.model_validate(node.report)
        grant = action_grant(payload.action)
        container = next(
            (item for item in report.containers if item.id == payload.container_id),
            None,
        )
        if (
            grant not in node.grants
            or grant not in report.capabilities
            or container is None
        ):
            raise ApiProblem(
                403,
                "node_operation_forbidden",
                "This action or container is outside the node's granted capabilities.",
            )
        if payload.action == "pause" and container.state != "running":
            raise ApiProblem(
                409,
                "container_state_invalid",
                "Only running containers can be paused.",
            )
        if payload.action == "unpause" and container.state != "paused":
            raise ApiProblem(
                409,
                "container_state_invalid",
                "Only paused containers can be resumed.",
            )
        busy = db.scalar(
            select(NodeOperation.id)
            .where(
                NodeOperation.node_id == node.id,
                NodeOperation.state.in_(("queued", "dispatched")),
                NodeOperation.expires_at > now,
            )
            .limit(1)
        )
        if busy:
            raise ApiProblem(
                409, "node_busy", "Wait for this node's current operation to finish."
            )
        operation = NodeOperation(
            id=str(uuid4()),
            node_id=node.id,
            container_id=payload.container_id,
            action=payload.action,
            created_at=now,
            expires_at=now + OFFLINE_SECONDS,
            state="queued",
            truncated=False,
        )
        db.add(operation)
        db.add(
            audit_event(
                admin.username, "node.command." + payload.action, operation.id, "queued"
            )
        )
        db.commit()
        return operation_view(operation)


@router.get("/{identity}/operations", operation_id="listNodeOperations")
def operations(
    identity: NodeID, request: Request, _admin: Admin
) -> list[OperationView]:
    with Session(request.app.state.engine) as db:
        find_node(db, identity)
        return [
            operation_view(row)
            for row in db.scalars(
                select(NodeOperation)
                .where(
                    NodeOperation.node_id == identity,
                )
                .order_by(NodeOperation.created_at.desc(), NodeOperation.id)
                .limit(50)
            )
        ]


@router.get("/{identity}/operations/{operation}", operation_id="getNodeOperation")
def operation_detail(
    identity: NodeID, operation: UUID, request: Request, _admin: Admin
) -> OperationDetail:
    with Session(request.app.state.engine) as db:
        row = db.get(NodeOperation, str(operation))
        if row is None or row.node_id != identity:
            raise ApiProblem(
                404, "node_operation_missing", "The node operation was not found."
            )
        return operation_view(row, detail=True)
