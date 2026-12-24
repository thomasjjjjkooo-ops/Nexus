import base64
import hashlib
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from time import time
from typing import Never
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import FastAPI, Request, Response
from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from nexus_server.applications import audit_event
from nexus_server.auth import token_digest
from nexus_server.config import Settings
from nexus_server.db import (
    GpuDevice,
    ModelAsset,
    NodeInvitation,
    NodeNonce,
    NodeOperation,
    RemoteNode,
    build_engine,
)
from nexus_server.metrics_api import record_node_metric_samples
from nexus_server.node_protocol import (
    BODY_LIMIT,
    CLOCK_WINDOW,
    COMMAND_WINDOW,
    Enrollment,
    Heartbeat,
    HeartbeatReply,
    NodeCommand,
    action_grant,
)
from nexus_server.problem import ApiProblem, error_response
from nexus_server.rate_limit import RateLimiter

ROOT = "/agent/v1"


def decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def reject() -> Never:
    raise ApiProblem(
        401, "node_identity_invalid", "The node identity or invitation is invalid."
    )


async def body(request: Request) -> bytes:
    if request.url.scheme != "https":
        raise ApiProblem(403, "node_tls_required", "The node protocol requires HTTPS.")
    previous = bytearray()
    async for chunk in request.stream():
        if len(previous) + len(chunk) > BODY_LIMIT:
            raise ApiProblem(
                413, "node_payload_too_large", "The node request exceeds 512 KiB."
            )
        previous.extend(chunk)
    return bytes(previous)


def verify(public_key: str, proof: str, message: bytes):
    try:
        Ed25519PublicKey.from_public_bytes(decode(public_key)).verify(
            decode(proof), message
        )
    except (ValueError, InvalidSignature):
        reject()


def enroll(engine, payload: Enrollment, now: int):
    verify(
        payload.public_key,
        payload.proof,
        f"NEXUS-ENROLL-1\n{payload.invitation}\n{payload.public_key}".encode(),
    )
    identity = hashlib.sha256(decode(payload.public_key)).hexdigest()
    with Session(engine) as db:
        invitation = db.execute(
            update(NodeInvitation)
            .where(
                NodeInvitation.token_hash == token_digest(payload.invitation),
                NodeInvitation.used_at.is_(None),
                NodeInvitation.revoked_at.is_(None),
                NodeInvitation.expires_at > now,
            )
            .values(used_at=now)
            .returning(NodeInvitation.name, NodeInvitation.grants)
        ).first()
        if invitation is None:
            reject()
        if db.get(RemoteNode, identity) is not None:
            raise ApiProblem(
                409,
                "node_already_registered",
                "This node identity is already registered.",
            )
        db.add(
            RemoteNode(
                id=identity,
                public_key=payload.public_key,
                name=invitation.name,
                grants=invitation.grants,
                tags=[],
                registered_at=now,
            )
        )
        db.add(audit_event("agent", "node.enroll", identity))
        db.commit()


def authenticate(engine, headers, content: bytes, now: int):
    identity = headers.get("X-Nexus-Node", "")
    timestamp = headers.get("X-Nexus-Timestamp", "")
    nonce = headers.get("X-Nexus-Nonce", "")
    signature = headers.get("X-Nexus-Signature", "")
    if (
        not re.fullmatch(r"[0-9a-f]{64}", identity)
        or not re.fullmatch(r"[0-9]{1,12}", timestamp)
        or not re.fullmatch(r"[A-Za-z0-9_-]{22}", nonce)
        or not re.fullmatch(r"[A-Za-z0-9_-]{86}", signature)
        or abs(now - int(timestamp)) > CLOCK_WINDOW
    ):
        reject()
    with Session(engine) as db:
        key = db.scalar(
            select(RemoteNode.public_key).where(
                RemoteNode.id == identity, RemoteNode.revoked_at.is_(None)
            )
        )
    if key is None:
        reject()
    digest = hashlib.sha256(content).hexdigest()
    message = f"NEXUS-AGENT-1\nPOST\n{ROOT}/heartbeat\n{identity}\n{timestamp}\n{nonce}\n{digest}"
    verify(key, signature, message.encode())
    return identity, nonce


def apply_result(db, identity, result, now):
    if result is None:
        return None
    operation = db.get(NodeOperation, str(result.id))
    if (
        operation is not None
        and operation.node_id == identity
        and operation.state == "dispatched"
    ):
        operation.finished_at = now
        operation.error = result.error
        operation.state = "failed" if result.error else "succeeded"
        if operation.action == "logs" and not result.error:
            operation.log_text = result.log_text
            operation.truncated = result.truncated
        db.add(
            audit_event("agent", "node.command.finish", operation.id, operation.state)
        )
    return result.id


def next_command(db, identity, report, now):
    active = db.scalar(
        select(NodeOperation.id)
        .where(
            NodeOperation.node_id == identity,
            NodeOperation.state == "dispatched",
            NodeOperation.expires_at > now,
        )
        .limit(1)
    )
    if active is not None:
        return None
    command = db.scalar(
        select(NodeOperation)
        .where(
            NodeOperation.node_id == identity,
            NodeOperation.state == "queued",
            NodeOperation.expires_at > now,
        )
        .order_by(NodeOperation.created_at, NodeOperation.id)
        .limit(1)
    )
    if command is None:
        return None
    if action_grant(command.action) not in report.capabilities or all(
        container.id != command.container_id for container in report.containers
    ):
        command.state = "failed"
        command.finished_at = now
        command.error = "docker_denied"
        db.add(audit_event("agent", "node.command.finish", command.id, "failed"))
        return None
    command.state = "dispatched"
    command.dispatched_at = now
    command.expires_at = now + COMMAND_WINDOW
    return NodeCommand(
        id=command.id,
        container_id=command.container_id,
        action=command.action,
        expires_at=command.expires_at,
    )


def record_gpu_samples(db, identity, report, now):
    for sample in report.gpus:
        if not now - 45 <= sample.sampled_at <= now + CLOCK_WINDOW:
            continue
        if (sample.backend == "metal") != (sample.memory_kind == "unified"):
            continue
        if sample.memory_kind == "unified":
            sample.total_mib = sample.used_mib = sample.free_mib = None
        row = db.get(GpuDevice, (identity, sample.id))
        if row is None:
            row = GpuDevice(node_id=identity, identity=sample.id, sampled_at=0)
            db.add(row)
        if sample.sampled_at > row.sampled_at:
            row.sampled_at = sample.sampled_at
            row.metrics = sample.model_dump(mode="json")


def record_model_assets(db, identity: str, node_name: str, report, now: int):
    existing = {
        (row.root_label, row.rel_path): row
        for row in db.scalars(select(ModelAsset).where(ModelAsset.node_id == identity))
    }
    seen_keys: set[tuple[str, str]] = set()
    for item in report.models:
        key = (item.root_label, item.rel_path)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        row = existing.get(key)
        if row is None:
            db.add(
                ModelAsset(
                    id=str(uuid4()),
                    source="node",
                    node_id=identity,
                    node_name=node_name,
                    root_label=item.root_label,
                    rel_path=item.rel_path,
                    name=item.name,
                    extension=item.extension,
                    category=item.category,
                    size_bytes=item.size_bytes,
                    modified_at=item.modified_at,
                    fingerprint=item.fingerprint,
                    scanned_at=now,
                )
            )
        else:
            row.node_name = node_name
            row.name = item.name
            row.extension = item.extension
            row.category = item.category
            row.size_bytes = item.size_bytes
            row.modified_at = item.modified_at
            row.fingerprint = item.fingerprint
            row.scanned_at = now
    for key, row in existing.items():
        if key not in seen_keys:
            db.delete(row)


def heartbeat(engine, headers, content, now):
    identity, nonce = authenticate(engine, headers, content, now)
    payload = Heartbeat.model_validate_json(content)
    with Session(engine) as db:
        updated = db.execute(
            update(RemoteNode)
            .where(RemoteNode.id == identity, RemoteNode.revoked_at.is_(None))
            .values(last_seen=now)
            .returning(RemoteNode.grants, RemoteNode.name)
        ).first()
        if updated is None:
            reject()
        db.execute(delete(NodeNonce).where(NodeNonce.expires_at <= now))
        db.add(
            NodeNonce(
                node_id=identity, nonce=nonce, expires_at=now + 2 * CLOCK_WINDOW + 1
            )
        )
        try:
            db.flush()
        except IntegrityError as error:
            raise ApiProblem(
                409, "node_nonce_reused", "This signed request was already processed."
            ) from error
        report = payload.report
        grants = set(updated.grants)
        report.capabilities = [
            capability
            for capability in dict.fromkeys(report.capabilities)
            if capability in grants
        ]
        if "inventory" not in report.capabilities:
            report.containers = []
            report.capabilities = []
        record_gpu_samples(db, identity, report, now)
        record_model_assets(db, identity, updated.name, report, now)
        record_node_metric_samples(db, identity, report, now)
        db.execute(
            update(RemoteNode)
            .where(RemoteNode.id == identity)
            .values(report=report.model_dump(mode="json"))
        )
        acknowledged = apply_result(db, identity, payload.result, now)
        command = next_command(db, identity, report, now)
        db.commit()
        return HeartbeatReply(acknowledged=acknowledged, command=command)


def create_gateway(settings: Settings | None = None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        app.state.engine = build_engine(settings.database_url)
        try:
            yield
        finally:
            app.state.engine.dispose()

    app = FastAPI(
        title="Nexus agent gateway",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    peers = RateLimiter(settings.api_peer_per_minute)
    enrollments = RateLimiter(30)

    @app.exception_handler(ApiProblem)
    async def problem(_request: Request, error: ApiProblem):
        return error_response(error.status, error.code, error.message, error.headers)

    @app.exception_handler(ValidationError)
    async def bad_payload(_request: Request, _error: ValidationError):
        return error_response(
            422, "node_payload_invalid", "The node payload failed validation."
        )

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(_request: Request, _error: SQLAlchemyError):
        return error_response(
            503, "database_unavailable", "The node registry is temporarily unavailable."
        )

    @app.get(ROOT + "/health")
    async def health(request: Request):
        await body(request)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @app.post(ROOT + "/enroll", status_code=204)
    async def enrollment(request: Request):
        enrollments.reserve(request.client.host if request.client else "unknown")
        payload = Enrollment.model_validate_json(await body(request))
        await run_in_threadpool(enroll, app.state.engine, payload, int(time()))
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @app.post(ROOT + "/heartbeat")
    async def record_heartbeat(request: Request, response: Response) -> HeartbeatReply:
        peers.reserve(request.client.host if request.client else "unknown")
        content = await body(request)
        response.headers["Cache-Control"] = "no-store"
        return await run_in_threadpool(
            heartbeat, app.state.engine, request.headers, content, int(time())
        )

    return app


app = create_gateway()
