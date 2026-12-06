"""OpenList / AList control plane API, mount health polling, alerts, tasks, and WebDAV guides."""

from __future__ import annotations

import logging
from threading import Event, Lock, Thread
from time import time
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_server.adapters.openlist import (
    OPENLIST_TASK_KINDS,
    OpenListAdapter,
    OpenListAuthMode,
    OpenListFileItem,
    OpenListStorageView,
    OpenListTaskKind,
    OpenListTaskView,
)
from nexus_server.alerts import AlertManager
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.config import Settings
from nexus_server.db import ApplicationPassword, OpenListInstance
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem, ErrorResponse
from nexus_server.secrets import Vault

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/api/v1/openlist",
    responses=AUTH_ERRORS
    | {
        403: {"model": ErrorResponse, "description": "Forbidden or target not allowed"},
        404: {"model": ErrorResponse, "description": "OpenList instance not found"},
        409: {"model": ErrorResponse, "description": "OpenList conflict"},
    },
)
WRITE = [Depends(require_write_header)]
InstanceName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class OpenListInstanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: InstanceName
    base_url: WebURL
    webdav_url: WebURL | None = None
    auth_mode: OpenListAuthMode = "token"
    username: str | None = Field(default=None, max_length=160)
    secret: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    secret_ref: UUID | None = None
    clear_secret: bool = False
    poll_enabled: bool = True


class OpenListInstanceView(BaseModel):
    id: UUID
    name: str
    base_url: str
    webdav_url: str
    auth_mode: OpenListAuthMode
    username: str | None
    has_secret: bool
    poll_enabled: bool
    last_checked_at: int | None
    last_status: str | None
    last_error: str | None
    storage_total: int
    storage_healthy: int
    storage_unhealthy: int
    unhealthy_mounts: list[str]
    created_at: int
    updated_at: int


class OpenListOverview(BaseModel):
    allowed_targets: list[str]
    poll_interval_seconds: int
    instances: list[OpenListInstanceView]


class OpenListWebdavClientGuide(BaseModel):
    client: str
    endpoint: str
    instructions: str


class OpenListWebdavGuide(BaseModel):
    instance_id: UUID
    webdav_url: str
    username_hint: str
    guides: list[OpenListWebdavClientGuide]


class OpenListCheckResult(BaseModel):
    instance: OpenListInstanceView
    reachable: bool
    latency_ms: int | None
    storages: list[OpenListStorageView]
    alerts_triggered: int


class OpenListConfigExport(BaseModel):
    instance_id: UUID
    exported_at: int
    snapshot: dict[str, Any]


def _resolved_webdav_url(row: OpenListInstance) -> str:
    if row.webdav_url:
        return row.webdav_url.rstrip("/")
    return f"{row.base_url.rstrip('/')}/dav"


def _instance_view(row: OpenListInstance) -> OpenListInstanceView:
    return OpenListInstanceView(
        id=UUID(row.id),
        name=row.name,
        base_url=row.base_url,
        webdav_url=_resolved_webdav_url(row),
        auth_mode=row.auth_mode,  # type: ignore[arg-type]
        username=row.username,
        has_secret=bool(row.token_encrypted),
        poll_enabled=bool(row.poll_enabled),
        last_checked_at=row.last_checked_at,
        last_status=row.last_status,
        last_error=row.last_error,
        storage_total=row.storage_total,
        storage_healthy=row.storage_healthy,
        storage_unhealthy=row.storage_unhealthy,
        unhealthy_mounts=list(row.unhealthy_mounts or []),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _webdav_guide(row: OpenListInstance) -> OpenListWebdavGuide:
    dav = _resolved_webdav_url(row)
    user = row.username or "admin"
    return OpenListWebdavGuide(
        instance_id=UUID(row.id),
        webdav_url=dav,
        username_hint=user,
        guides=[
            OpenListWebdavClientGuide(
                client="macOS Finder",
                endpoint=dav,
                instructions=f"Finder -> Go -> Connect to Server (Cmd+K) -> {dav} (username: {user})",
            ),
            OpenListWebdavClientGuide(
                client="Infuse / VidHub",
                endpoint=dav,
                instructions=f"Add Share -> WebDAV -> Address: {dav}, Username: {user}, Path: /dav",
            ),
            OpenListWebdavClientGuide(
                client="RaiDrive / Windows",
                endpoint=dav,
                instructions=f"Add -> NAS -> WebDAV -> URL: {dav} (Account: {user})",
            ),
            OpenListWebdavClientGuide(
                client="rclone",
                endpoint=dav,
                instructions=(
                    f"rclone config create openlist webdav url={dav} vendor=other "
                    f"user={user} pass=<password-from-vault>"
                ),
            ),
        ],
    )


def _resolve_password_ref(
    db: Session, request: Request, ref_id: UUID
) -> tuple[str | None, str]:
    vault = request.app.state.password_vault
    if not vault.enabled:
        raise ApiProblem(
            503,
            "vault_disabled",
            "Configure the Nexus encryption key before using Password Manager bindings.",
        )
    entry = db.get(ApplicationPassword, str(ref_id))
    if entry is None:
        raise ApiProblem(
            404,
            "password_missing",
            "The selected Password Manager entry does not exist.",
        )
    opened = vault.open(entry.encrypted_password)
    prefix = entry.id + ":"
    if opened is None or not opened.startswith(prefix):
        raise vault.invalid()
    return (entry.username or None), opened[len(prefix) :]


class OpenListManager:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        vault: Vault,
        adapter: OpenListAdapter,
        alerts: AlertManager | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.vault = vault
        self.adapter = adapter
        self.alerts = alerts
        self._lock = Lock()
        self._stop = Event()
        self._thread: Thread | None = None

    def _open_secret(self, row: OpenListInstance) -> str | None:
        if not row.token_encrypted:
            return None
        return self.vault.open(row.token_encrypted)

    def resolve_instance_token(self, row: OpenListInstance) -> str:
        secret_value = self._open_secret(row)
        return self.adapter.resolve_token(
            base_url=row.base_url,
            auth_mode=row.auth_mode,  # type: ignore[arg-type]
            username=row.username,
            secret_value=secret_value,
        )

    def check_instance(self, instance_id: str) -> OpenListCheckResult:
        with self._lock:
            with Session(self.engine, expire_on_commit=False) as db:
                row = db.get(OpenListInstance, instance_id)
                if row is None:
                    raise ApiProblem(
                        404, "openlist_missing", "OpenList instance not found."
                    )
                prev_status = row.last_status
                prev_unhealthy = set(row.unhealthy_mounts or [])
                now = int(time())
                latency_ms: int | None = None
                storages: list[OpenListStorageView] = []
                alerts_triggered = 0

                try:
                    reachable, latency_ms = self.adapter.ping(row.base_url)
                    if not reachable:
                        raise ApiProblem(
                            502,
                            "openlist_unreachable",
                            "OpenList /ping did not return HTTP 200.",
                        )
                    token = self.resolve_instance_token(row)
                    storages = self.adapter.list_storages(row.base_url, token)
                    enabled_storages = [s for s in storages if not s.disabled]
                    healthy_storages = [s for s in enabled_storages if s.healthy]
                    unhealthy_storages = [s for s in enabled_storages if not s.healthy]
                    unhealthy_paths = sorted(s.mount_path for s in unhealthy_storages)
                    new_status = "degraded" if unhealthy_paths else "ok"
                    error_summary = (
                        "; ".join(
                            f"{s.mount_path}: {s.status}"
                            for s in unhealthy_storages[:5]
                        )
                        if unhealthy_storages
                        else None
                    )

                    row.last_checked_at = now
                    row.last_status = new_status
                    row.last_error = error_summary[:400] if error_summary else None
                    row.storage_total = len(storages)
                    row.storage_healthy = len(healthy_storages)
                    row.storage_unhealthy = len(unhealthy_storages)
                    row.unhealthy_mounts = unhealthy_paths
                    row.updated_at = now
                    db.commit()

                    newly_broken = set(unhealthy_paths) - prev_unhealthy
                    recovered_mounts = prev_unhealthy - set(unhealthy_paths)
                    if self.alerts is not None:
                        if newly_broken:
                            details = ", ".join(
                                f"{s.mount_path} ({s.driver}: {s.status})"
                                for s in unhealthy_storages
                                if s.mount_path in newly_broken
                            )
                            self.alerts.dispatch_event(
                                "storage_unhealthy",
                                subject=f"OpenList storage degraded: {row.name}",
                                summary=(
                                    f"OpenList instance '{row.name}' detected unhealthy mounts: {details}"
                                ),
                                severity="critical",
                                target_id=row.id,
                                target_name=row.name,
                            )
                            alerts_triggered += 1
                        elif not unhealthy_paths and (
                            recovered_mounts or prev_status == "offline"
                        ):
                            self.alerts.dispatch_event(
                                "storage_recovered",
                                subject=f"OpenList storage recovered: {row.name}",
                                summary=(
                                    f"All enabled mounts on OpenList instance '{row.name}' are healthy again."
                                ),
                                severity="info",
                                target_id=row.id,
                                target_name=row.name,
                            )
                            alerts_triggered += 1

                    return OpenListCheckResult(
                        instance=_instance_view(row),
                        reachable=True,
                        latency_ms=latency_ms,
                        storages=storages,
                        alerts_triggered=alerts_triggered,
                    )
                except ApiProblem as error:
                    row.last_checked_at = now
                    row.last_status = "offline"
                    row.last_error = error.message[:400]
                    row.updated_at = now
                    db.commit()
                    if self.alerts is not None and prev_status != "offline":
                        self.alerts.dispatch_event(
                            "storage_unhealthy",
                            subject=f"OpenList instance unreachable: {row.name}",
                            summary=(
                                f"Failed to poll OpenList instance '{row.name}': {error.message}"
                            ),
                            severity="critical",
                            target_id=row.id,
                            target_name=row.name,
                        )
                        alerts_triggered += 1
                    return OpenListCheckResult(
                        instance=_instance_view(row),
                        reachable=False,
                        latency_ms=latency_ms,
                        storages=[],
                        alerts_triggered=alerts_triggered,
                    )

    def poll_all(self) -> int:
        try:
            with Session(self.engine) as db:
                ids = list(
                    db.scalars(
                        select(OpenListInstance.id).where(
                            OpenListInstance.poll_enabled.is_(True)
                        )
                    )
                )
        except SQLAlchemyError:
            return 0
        polled = 0
        for instance_id in ids:
            try:
                self.check_instance(instance_id)
                polled += 1
            except Exception:
                logger.warning("OpenList background poll failed for %s.", instance_id)
        return polled

    def start(self) -> None:
        interval = self.settings.openlist_poll_interval_seconds
        if interval <= 0 or self._thread is not None:
            return
        self._stop.clear()
        self._thread = Thread(
            target=self._loop, name="nexus-openlist-monitor", daemon=True
        )
        self._thread.start()

    def _loop(self) -> None:
        interval = max(10, self.settings.openlist_poll_interval_seconds)
        while not self._stop.wait(interval):
            self.poll_all()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None


def _manager(request: Request) -> OpenListManager:
    return request.app.state.openlist


def _get_instance(db: Session, identity: UUID) -> OpenListInstance:
    row = db.get(OpenListInstance, str(identity))
    if row is None:
        raise ApiProblem(404, "openlist_missing", "OpenList instance not found.")
    return row


def _apply_instance_fields(
    db: Session,
    row: OpenListInstance,
    payload: OpenListInstanceInput,
    request: Request,
    now: int,
) -> None:
    mgr = _manager(request)
    base_url = mgr.adapter.check_target(str(payload.base_url))
    webdav_url = str(payload.webdav_url).rstrip("/") if payload.webdav_url else None
    resolved_user = payload.username
    secret_update: str | None = None
    has_secret_update = False
    if payload.secret_ref is not None:
        v_user, v_secret = _resolve_password_ref(db, request, payload.secret_ref)
        if not resolved_user and v_user:
            resolved_user = v_user
        secret_update = v_secret
        has_secret_update = True
    elif payload.clear_secret:
        secret_update = None
        has_secret_update = True
    elif payload.secret is not None:
        secret_update = payload.secret.get_secret_value()
        has_secret_update = True

    row.name = payload.name
    row.base_url = base_url
    row.webdav_url = webdav_url
    row.auth_mode = payload.auth_mode
    row.username = resolved_user
    row.poll_enabled = payload.poll_enabled
    if has_secret_update:
        row.token_encrypted = request.app.state.ai_vault.seal(secret_update)
    row.updated_at = now


@router.get("/instances", operation_id="listOpenListInstances")
def list_instances(request: Request, _admin: Admin) -> OpenListOverview:
    with Session(request.app.state.engine) as db:
        rows = db.scalars(select(OpenListInstance).order_by(OpenListInstance.name))
        return OpenListOverview(
            allowed_targets=sorted(request.app.state.settings.openlist_targets),
            poll_interval_seconds=request.app.state.settings.openlist_poll_interval_seconds,
            instances=[_instance_view(row) for row in rows],
        )


@router.post(
    "/instances",
    operation_id="createOpenListInstance",
    status_code=201,
    dependencies=WRITE,
)
def create_instance(
    payload: OpenListInstanceInput, request: Request, admin: Admin
) -> OpenListInstanceView:
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = OpenListInstance(
            id=str(uuid4()),
            storage_total=0,
            storage_healthy=0,
            storage_unhealthy=0,
            unhealthy_mounts=[],
            created_at=now,
            updated_at=now,
        )
        _apply_instance_fields(db, row, payload, request, now)
        db.add(row)
        db.add(audit_event(admin.username, "openlist.instance.create", row.name))
        try:
            db.commit()
        except IntegrityError as error:
            raise ApiProblem(
                409,
                "openlist_conflict",
                "An OpenList instance already uses this name.",
            ) from error
        return _instance_view(row)


@router.put(
    "/instances/{identity}",
    operation_id="updateOpenListInstance",
    dependencies=WRITE,
)
def update_instance(
    identity: UUID, payload: OpenListInstanceInput, request: Request, admin: Admin
) -> OpenListInstanceView:
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        row = _get_instance(db, identity)
        _apply_instance_fields(db, row, payload, request, now)
        db.add(audit_event(admin.username, "openlist.instance.update", row.name))
        try:
            db.commit()
        except IntegrityError as error:
            raise ApiProblem(
                409,
                "openlist_conflict",
                "An OpenList instance already uses this name.",
            ) from error
        return _instance_view(row)


@router.delete(
    "/instances/{identity}",
    operation_id="deleteOpenListInstance",
    status_code=204,
    dependencies=WRITE,
)
def delete_instance(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        db.add(audit_event(admin.username, "openlist.instance.delete", row.name))
        db.delete(row)
        db.commit()
    return Response(status_code=204)


@router.post(
    "/instances/{identity}/check",
    operation_id="checkOpenListInstance",
    dependencies=WRITE,
)
def check_instance(
    identity: UUID, request: Request, _admin: Admin
) -> OpenListCheckResult:
    return _manager(request).check_instance(str(identity))


@router.get(
    "/instances/{identity}/storages",
    operation_id="listOpenListStorages",
)
def list_storages(
    identity: UUID, request: Request, _admin: Admin
) -> list[OpenListStorageView]:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        return mgr.adapter.list_storages(row.base_url, token)


@router.post(
    "/instances/{identity}/storages/{storage_id}/enable",
    operation_id="enableOpenListStorage",
    status_code=204,
    dependencies=WRITE,
)
def enable_storage(
    identity: UUID, storage_id: int, request: Request, admin: Admin
) -> Response:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        mgr.adapter.toggle_storage(row.base_url, token, storage_id, enable=True)
        db.add(
            audit_event(
                admin.username,
                "openlist.storage.enable",
                f"{row.name}:{storage_id}",
            )
        )
        db.commit()
    return Response(status_code=204)


@router.post(
    "/instances/{identity}/storages/{storage_id}/disable",
    operation_id="disableOpenListStorage",
    status_code=204,
    dependencies=WRITE,
)
def disable_storage(
    identity: UUID, storage_id: int, request: Request, admin: Admin
) -> Response:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        mgr.adapter.toggle_storage(row.base_url, token, storage_id, enable=False)
        db.add(
            audit_event(
                admin.username,
                "openlist.storage.disable",
                f"{row.name}:{storage_id}",
            )
        )
        db.commit()
    return Response(status_code=204)


@router.post(
    "/instances/{identity}/storages/reload",
    operation_id="reloadOpenListStorages",
    status_code=204,
    dependencies=WRITE,
)
def reload_storages(identity: UUID, request: Request, admin: Admin) -> Response:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        mgr.adapter.reload_storages(row.base_url, token)
        db.add(audit_event(admin.username, "openlist.storage.reload", row.name))
        db.commit()
    return Response(status_code=204)


@router.get(
    "/instances/{identity}/tasks",
    operation_id="listOpenListTasks",
)
def list_tasks(
    identity: UUID,
    request: Request,
    _admin: Admin,
    kind: Annotated[OpenListTaskKind | None, Query()] = None,
) -> list[OpenListTaskView]:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        kinds: tuple[OpenListTaskKind, ...] = (
            (kind,) if kind is not None else OPENLIST_TASK_KINDS
        )
        results: list[OpenListTaskView] = []
        for item_kind in kinds:
            results.extend(mgr.adapter.list_tasks(row.base_url, token, item_kind))
        return results


@router.post(
    "/instances/{identity}/tasks/{kind}/{task_id}/retry",
    operation_id="retryOpenListTask",
    status_code=204,
    dependencies=WRITE,
)
def retry_task(
    identity: UUID,
    kind: OpenListTaskKind,
    task_id: str,
    request: Request,
    admin: Admin,
) -> Response:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        mgr.adapter.task_action(row.base_url, token, kind, "retry", task_id)
        db.add(
            audit_event(admin.username, "openlist.task.retry", f"{row.name}:{task_id}")
        )
        db.commit()
    return Response(status_code=204)


@router.post(
    "/instances/{identity}/tasks/{kind}/{task_id}/cancel",
    operation_id="cancelOpenListTask",
    status_code=204,
    dependencies=WRITE,
)
def cancel_task(
    identity: UUID,
    kind: OpenListTaskKind,
    task_id: str,
    request: Request,
    admin: Admin,
) -> Response:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        mgr.adapter.task_action(row.base_url, token, kind, "cancel", task_id)
        db.add(
            audit_event(admin.username, "openlist.task.cancel", f"{row.name}:{task_id}")
        )
        db.commit()
    return Response(status_code=204)


@router.post(
    "/instances/{identity}/tasks/{kind}/clear-done",
    operation_id="clearOpenListDoneTasks",
    status_code=204,
    dependencies=WRITE,
)
def clear_done_tasks(
    identity: UUID,
    kind: OpenListTaskKind,
    request: Request,
    admin: Admin,
) -> Response:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        mgr.adapter.clear_done_tasks(row.base_url, token, kind)
        db.add(
            audit_event(
                admin.username, "openlist.task.clear_done", f"{row.name}:{kind}"
            )
        )
        db.commit()
    return Response(status_code=204)


@router.get(
    "/instances/{identity}/webdav",
    operation_id="getOpenListWebdavGuide",
)
def get_webdav_guide(
    identity: UUID, request: Request, _admin: Admin
) -> OpenListWebdavGuide:
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        return _webdav_guide(row)


@router.get(
    "/instances/{identity}/files",
    operation_id="listOpenListFiles",
)
def list_files(
    identity: UUID,
    request: Request,
    _admin: Admin,
    path: Annotated[str, Query(max_length=1024)] = "/",
) -> list[OpenListFileItem]:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        return mgr.adapter.list_files(row.base_url, token, path=path)


@router.post(
    "/instances/{identity}/export-config",
    operation_id="exportOpenListConfig",
    dependencies=WRITE,
)
def export_config(
    identity: UUID, request: Request, admin: Admin
) -> OpenListConfigExport:
    mgr = _manager(request)
    with Session(request.app.state.engine) as db:
        row = _get_instance(db, identity)
        token = mgr.resolve_instance_token(row)
        snapshot = mgr.adapter.export_sanitized_config(row.base_url, token)
        db.add(audit_event(admin.username, "openlist.config.export", row.name))
        db.commit()
    return OpenListConfigExport(
        instance_id=identity,
        exported_at=int(time()),
        snapshot=snapshot,
    )
