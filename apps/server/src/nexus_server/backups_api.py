"""Web-managed encrypted online backups, integrity verification, and scheduled retention."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from alembic.config import Config
from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, SecretStr, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_server import backup as backup_core
from nexus_server.adapters.backup_storage import BackupStorageAdapter, RemoteStorageKind
from nexus_server.alerts import AlertManager
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.config import Settings
from nexus_server.db import BackupRecord, BackupSchedule
from nexus_server.network import WebURL
from nexus_server.problem import NO_CACHE, ApiProblem
from nexus_server.secrets import Vault

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/backups", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{4,199}\.nxsbak$")
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


class BackupStatusView(BaseModel):
    configured: bool
    backup_dir: str | None
    allowed_targets: list[str]
    total_records: int
    total_size_bytes: int
    last_backup_at: int | None


class BackupRecordView(BaseModel):
    id: UUID
    schedule_id: UUID | None
    filename: str
    size_bytes: int
    sha256: str
    db_revision: str
    trigger: Literal["manual", "scheduled"]
    status: Literal["ready", "failed", "pruned"]
    verified_at: int | None
    verify_status: Literal["valid", "invalid"] | None
    remote_synced_at: int | None
    remote_status: Literal["synced", "failed"] | None
    error: str | None
    created_by: str | None
    created_at: int


class BackupScheduleInput(BaseModel):
    name: Name
    enabled: bool = True
    interval_hours: int = Field(default=24, ge=1, le=720)
    retention_count: int = Field(default=7, ge=1, le=100)
    remote_kind: RemoteStorageKind | None = None
    remote_url: WebURL | None = None
    remote_username: str | None = Field(default=None, max_length=200)
    remote_secret: SecretStr | None = Field(default=None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def validate_remote(self) -> BackupScheduleInput:
        if self.remote_kind and not self.remote_url:
            raise ValueError("Remote URL is required when remote storage is enabled.")
        if self.remote_url and not self.remote_kind:
            raise ValueError("Remote storage kind is required when remote URL is set.")
        return self


class BackupScheduleView(BaseModel):
    id: UUID
    name: str
    enabled: bool
    interval_hours: int
    retention_count: int
    remote_kind: RemoteStorageKind | None
    remote_url: str | None
    remote_username: str | None
    has_remote_secret: bool
    last_run_at: int | None
    next_run_at: int | None
    last_status: str | None
    last_error: str | None
    created_at: int
    updated_at: int


def _record_view(item: BackupRecord) -> BackupRecordView:
    return BackupRecordView(
        id=UUID(item.id),
        schedule_id=UUID(item.schedule_id) if item.schedule_id else None,
        filename=item.filename,
        size_bytes=item.size_bytes,
        sha256=item.sha256,
        db_revision=item.db_revision,
        trigger=item.trigger,  # type: ignore[arg-type]
        status=item.status,  # type: ignore[arg-type]
        verified_at=item.verified_at,
        verify_status=item.verify_status,  # type: ignore[arg-type]
        remote_synced_at=item.remote_synced_at,
        remote_status=item.remote_status,  # type: ignore[arg-type]
        error=item.error,
        created_by=item.created_by,
        created_at=item.created_at,
    )


def _schedule_view(item: BackupSchedule) -> BackupScheduleView:
    return BackupScheduleView(
        id=UUID(item.id),
        name=item.name,
        enabled=item.enabled,
        interval_hours=item.interval_hours,
        retention_count=item.retention_count,
        remote_kind=item.remote_kind,  # type: ignore[arg-type]
        remote_url=item.remote_url,
        remote_username=item.remote_username,
        has_remote_secret=bool(item.remote_secret_encrypted),
        last_run_at=item.last_run_at,
        next_run_at=item.next_run_at,
        last_status=item.last_status,
        last_error=item.last_error,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class BackupManager:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        vault: Vault,
        storage: BackupStorageAdapter,
        alerts: AlertManager | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.vault = vault
        self.storage = storage
        self.alerts = alerts
        self._lock = Lock()
        self._stop = Event()
        self._thread: Thread | None = None

    def configured_key(self) -> bytes | None:
        if not self.settings.backup_key:
            return None
        try:
            return backup_core.backup_key(self.settings.backup_key)
        except ValueError:
            return None

    def resolved_dir(self) -> Path | None:
        if self.settings.backup_dir is not None:
            return self.settings.backup_dir.absolute()
        try:
            db_path = backup_core.database_path(self.settings.database_url)
        except ValueError:
            return None
        return (db_path.parent / "backups").absolute()

    def is_configured(self) -> bool:
        return self.configured_key() is not None and self.resolved_dir() is not None

    def _require_ready(self) -> tuple[bytes, Path, Path]:
        key = self.configured_key()
        if key is None:
            raise ApiProblem(
                503,
                "backup_not_configured",
                "Configure a 32-byte base64url NEXUS_BACKUP_KEY to enable encrypted backups.",
            )
        try:
            source = backup_core.database_path(self.settings.database_url)
        except ValueError as error:
            raise ApiProblem(503, "backup_not_configured", str(error)) from error
        directory = self.resolved_dir()
        if directory is None:
            raise ApiProblem(
                503, "backup_not_configured", "Backup directory is not configured."
            )
        directory.mkdir(parents=True, exist_ok=True)
        return key, source, directory

    def _safe_archive_path(self, filename: str) -> Path:
        if not SAFE_FILENAME_RE.fullmatch(filename):
            raise ApiProblem(400, "backup_invalid_name", "Invalid backup filename.")
        directory = self.resolved_dir()
        if directory is None:
            raise ApiProblem(
                503, "backup_not_configured", "Backup directory is not configured."
            )
        target = (directory / filename).resolve()
        if target.parent != directory.resolve():
            raise ApiProblem(400, "backup_invalid_name", "Invalid backup filename.")
        return target

    def create_snapshot(
        self,
        *,
        actor: str | None,
        trigger: Literal["manual", "scheduled"] = "manual",
        schedule_id: str | None = None,
    ) -> BackupRecord:
        with self._lock:
            key, source, directory = self._require_ready()
            now = int(time())
            stamp = datetime.fromtimestamp(now, tz=UTC).strftime("%Y%m%d-%H%M%S")
            record_id = str(uuid4())
            filename = f"nexus-backup-{stamp}-{record_id[:8]}.nxsbak"
            target = directory / filename
            try:
                revision = backup_core.create(source, target, key)
                size_bytes = target.stat().st_size
                sha256 = _file_sha256(target)
            except (ValueError, OSError, sqlite3.Error) as error:
                err_msg = str(error)[:400]
                if self.alerts is not None:
                    try:
                        self.alerts.dispatch_event(
                            "backup_failed",
                            subject="Backup failed",
                            summary=f"Encrypted backup failed: {err_msg}",
                            severity="critical",
                            target_id=schedule_id or "manual",
                            target_name=filename,
                        )
                    except Exception:
                        logger.warning("Could not dispatch backup_failed alert.")
                raise ApiProblem(500, "backup_failed", err_msg) from error

            remote_status: str | None = None
            remote_synced_at: int | None = None
            remote_error: str | None = None
            retention_count: int | None = None

            if schedule_id is not None:
                with Session(self.engine) as db:
                    sched = db.get(BackupSchedule, schedule_id)
                    if sched is not None:
                        retention_count = sched.retention_count
                        if sched.remote_kind and sched.remote_url:
                            secret_val = (
                                self.vault.open(sched.remote_secret_encrypted)
                                if sched.remote_secret_encrypted
                                else None
                            )
                            try:
                                self.storage.upload(
                                    kind=sched.remote_kind,  # type: ignore[arg-type]
                                    base_url=sched.remote_url,
                                    filename=filename,
                                    archive_path=target,
                                    username=sched.remote_username,
                                    secret_value=secret_val,
                                )
                                remote_status = "synced"
                                remote_synced_at = int(time())
                            except ApiProblem as problem:
                                remote_status = "failed"
                                remote_error = problem.message[:400]

            with Session(self.engine, expire_on_commit=False) as db:
                record = BackupRecord(
                    id=record_id,
                    schedule_id=schedule_id,
                    filename=filename,
                    size_bytes=size_bytes,
                    sha256=sha256,
                    db_revision=revision,
                    trigger=trigger,
                    status="ready",
                    verified_at=None,
                    verify_status=None,
                    remote_synced_at=remote_synced_at,
                    remote_status=remote_status,
                    error=remote_error,
                    created_by=actor,
                    created_at=now,
                )
                db.add(record)
                if actor:
                    db.add(audit_event(actor, "backup.create", filename))
                if schedule_id is not None:
                    sched = db.get(BackupSchedule, schedule_id)
                    if sched is not None:
                        sched.last_run_at = now
                        sched.next_run_at = now + sched.interval_hours * 3600
                        sched.last_status = (
                            "failed" if remote_status == "failed" else "success"
                        )
                        sched.last_error = remote_error
                        sched.updated_at = now
                db.commit()

            if schedule_id is not None and retention_count is not None:
                self._apply_retention(schedule_id, retention_count)

            if remote_status == "failed" and self.alerts is not None:
                try:
                    self.alerts.dispatch_event(
                        "backup_failed",
                        subject="Remote backup sync failed",
                        summary=f"Backup {filename} created locally, but remote sync failed: {remote_error}",
                        severity="warning",
                        target_id=schedule_id or record_id,
                        target_name=filename,
                    )
                except Exception:
                    logger.warning("Could not dispatch remote backup_failed alert.")

            return record

    def _apply_retention(self, schedule_id: str, keep: int) -> None:
        with Session(self.engine) as db:
            ready = list(
                db.scalars(
                    select(BackupRecord)
                    .where(
                        BackupRecord.schedule_id == schedule_id,
                        BackupRecord.status == "ready",
                    )
                    .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
                )
            )
            expired = ready[keep:]
            for old in expired:
                try:
                    path = self._safe_archive_path(old.filename)
                    if path.exists():
                        path.unlink()
                except (ApiProblem, OSError):
                    logger.warning(
                        "Could not remove expired backup file %s.", old.filename
                    )
                old.status = "pruned"
            if expired:
                db.commit()

    def verify_snapshot(self, record_id: str, actor: str) -> BackupRecord:
        with self._lock:
            key, _, _ = self._require_ready()
            with Session(self.engine, expire_on_commit=False) as db:
                record = db.get(BackupRecord, record_id)
                if record is None:
                    raise ApiProblem(404, "backup_missing", "Backup record not found.")
                archive = self._safe_archive_path(record.filename)
                if not archive.is_file():
                    record.verify_status = "invalid"
                    record.verified_at = int(time())
                    record.error = "Archive file is missing on disk."
                    db.add(
                        audit_event(
                            actor, "backup.verify", record.filename, outcome="failed"
                        )
                    )
                    db.commit()
                    raise ApiProblem(
                        404,
                        "backup_file_missing",
                        "Backup archive file is missing on disk.",
                    )
                now = int(time())
                try:
                    with TemporaryDirectory(prefix="nexus-verify-") as tmp:
                        backup_core.restore(
                            archive,
                            Path(tmp) / "verified.db",
                            key,
                            config=Config(str(ALEMBIC_INI)),
                            verify_only=True,
                        )
                    record.verify_status = "valid"
                    record.verified_at = now
                    record.error = None
                    db.add(audit_event(actor, "backup.verify", record.filename))
                    db.commit()
                    return record
                except (InvalidTag, ValueError, OSError, sqlite3.Error) as error:
                    record.verify_status = "invalid"
                    record.verified_at = now
                    record.error = str(error)[:400]
                    db.add(
                        audit_event(
                            actor, "backup.verify", record.filename, outcome="failed"
                        )
                    )
                    db.commit()
                    raise ApiProblem(
                        422, "backup_corrupted", f"Backup verification failed: {error}"
                    ) from error

    def delete_snapshot(self, record_id: str, actor: str) -> None:
        with self._lock, Session(self.engine) as db:
            record = db.get(BackupRecord, record_id)
            if record is None:
                raise ApiProblem(404, "backup_missing", "Backup record not found.")
            try:
                archive = self._safe_archive_path(record.filename)
                if archive.exists():
                    archive.unlink()
            except (ApiProblem, OSError):
                logger.warning(
                    "Backup archive %s could not be unlinked.", record.filename
                )
            db.add(audit_event(actor, "backup.delete", record.filename))
            db.delete(record)
            db.commit()

    def tick_schedules(self) -> int:
        if not self.is_configured():
            return 0
        now = int(time())
        due_ids: list[str] = []
        try:
            with Session(self.engine) as db:
                due_ids = list(
                    db.scalars(
                        select(BackupSchedule.id).where(
                            BackupSchedule.enabled.is_(True),
                            BackupSchedule.next_run_at.is_not(None),
                            BackupSchedule.next_run_at <= now,
                        )
                    )
                )
        except SQLAlchemyError:
            return 0
        ran = 0
        for sched_id in due_ids:
            try:
                self.create_snapshot(
                    actor="scheduler", trigger="scheduled", schedule_id=sched_id
                )
                ran += 1
            except ApiProblem as error:
                with Session(self.engine) as db:
                    sched = db.get(BackupSchedule, sched_id)
                    if sched is not None:
                        sched.last_run_at = now
                        sched.next_run_at = now + sched.interval_hours * 3600
                        sched.last_status = "failed"
                        sched.last_error = error.message[:400]
                        sched.updated_at = now
                        db.commit()
        return ran

    def start(self) -> None:
        interval = self.settings.backup_check_interval_seconds
        if interval <= 0 or self._thread is not None:
            return
        self._stop.clear()
        self._thread = Thread(
            target=self._run_loop, name="nexus-backup-scheduler", daemon=True
        )
        self._thread.start()

    def _run_loop(self) -> None:
        interval = max(5, self.settings.backup_check_interval_seconds)
        while not self._stop.wait(interval):
            try:
                self.tick_schedules()
            except Exception:
                logger.warning("Scheduled backup check encountered an error.")

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)
            self._thread = None


def _manager(request: Request) -> BackupManager:
    return request.app.state.backups


@router.get("/status", operation_id="getBackupStatus")
def backup_status(request: Request, _admin: Admin) -> BackupStatusView:
    manager = _manager(request)
    with Session(request.app.state.engine) as db:
        count, total_size, last_at = db.execute(
            select(
                func.count(BackupRecord.id),
                func.sum(BackupRecord.size_bytes),
                func.max(BackupRecord.created_at),
            ).where(BackupRecord.status == "ready")
        ).one()
    resolved = manager.resolved_dir()
    return BackupStatusView(
        configured=manager.is_configured(),
        backup_dir=os.fspath(resolved) if resolved is not None else None,
        allowed_targets=sorted(request.app.state.settings.backup_targets),
        total_records=int(count or 0),
        total_size_bytes=int(total_size or 0),
        last_backup_at=last_at,
    )


@router.get("", operation_id="listBackups")
def list_backups(request: Request, _admin: Admin) -> list[BackupRecordView]:
    with Session(request.app.state.engine) as db:
        rows = db.scalars(
            select(BackupRecord)
            .order_by(BackupRecord.created_at.desc(), BackupRecord.id.desc())
            .limit(200)
        )
        return [_record_view(item) for item in rows]


@router.post("", operation_id="createBackup", status_code=201, dependencies=WRITE)
def create_backup(request: Request, admin: Admin) -> BackupRecordView:
    record = _manager(request).create_snapshot(actor=admin.username, trigger="manual")
    return _record_view(record)


@router.post(
    "/{identity}/verify",
    operation_id="verifyBackup",
    dependencies=WRITE,
)
def verify_backup(identity: UUID, request: Request, admin: Admin) -> BackupRecordView:
    record = _manager(request).verify_snapshot(str(identity), actor=admin.username)
    return _record_view(record)


@router.get("/{identity}/download", operation_id="downloadBackup")
def download_backup(identity: UUID, request: Request, admin: Admin) -> FileResponse:
    manager = _manager(request)
    with Session(request.app.state.engine) as db:
        record = db.get(BackupRecord, str(identity))
        if record is None:
            raise ApiProblem(404, "backup_missing", "Backup record not found.")
        filename = record.filename
        db.add(audit_event(admin.username, "backup.download", filename))
        db.commit()
    archive = manager._safe_archive_path(filename)
    if not archive.is_file():
        raise ApiProblem(
            404, "backup_file_missing", "Backup archive file is missing on disk."
        )
    return FileResponse(
        path=archive,
        filename=filename,
        media_type="application/octet-stream",
        headers=dict(NO_CACHE),
    )


@router.delete(
    "/{identity}",
    operation_id="deleteBackup",
    status_code=204,
    dependencies=WRITE,
)
def delete_backup(identity: UUID, request: Request, admin: Admin) -> Response:
    _manager(request).delete_snapshot(str(identity), actor=admin.username)
    return Response(status_code=204)


@router.get("/schedules", operation_id="listBackupSchedules")
def list_schedules(request: Request, _admin: Admin) -> list[BackupScheduleView]:
    with Session(request.app.state.engine) as db:
        rows = db.scalars(select(BackupSchedule).order_by(BackupSchedule.name))
        return [_schedule_view(item) for item in rows]


def _apply_schedule_fields(
    item: BackupSchedule,
    payload: BackupScheduleInput,
    request: Request,
    now: int,
) -> None:
    remote_url: str | None = None
    if payload.remote_url is not None:
        remote_url = _manager(request).storage.check_target(str(payload.remote_url))
    item.name = payload.name
    item.enabled = payload.enabled
    item.interval_hours = payload.interval_hours
    item.retention_count = payload.retention_count
    item.remote_kind = payload.remote_kind
    item.remote_url = remote_url
    item.remote_username = payload.remote_username
    if "remote_secret" in payload.model_fields_set:
        item.remote_secret_encrypted = request.app.state.ai_vault.seal(
            payload.remote_secret.get_secret_value() if payload.remote_secret else None
        )
    item.next_run_at = (
        (now + payload.interval_hours * 3600) if payload.enabled else None
    )
    item.updated_at = now


@router.post(
    "/schedules",
    operation_id="createBackupSchedule",
    status_code=201,
    dependencies=WRITE,
)
def create_schedule(
    payload: BackupScheduleInput, request: Request, admin: Admin
) -> BackupScheduleView:
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        item = BackupSchedule(
            id=str(uuid4()),
            created_at=now,
            updated_at=now,
        )
        _apply_schedule_fields(item, payload, request, now)
        db.add(item)
        db.add(audit_event(admin.username, "backup.schedule.create", item.name))
        try:
            db.commit()
        except IntegrityError as error:
            raise ApiProblem(
                409,
                "backup_schedule_conflict",
                "A backup schedule already uses this name.",
            ) from error
        return _schedule_view(item)


@router.put(
    "/schedules/{identity}",
    operation_id="updateBackupSchedule",
    dependencies=WRITE,
)
def update_schedule(
    identity: UUID, payload: BackupScheduleInput, request: Request, admin: Admin
) -> BackupScheduleView:
    now = int(time())
    with Session(request.app.state.engine, expire_on_commit=False) as db:
        item = db.get(BackupSchedule, str(identity))
        if item is None:
            raise ApiProblem(
                404, "backup_schedule_missing", "Backup schedule not found."
            )
        _apply_schedule_fields(item, payload, request, now)
        db.add(audit_event(admin.username, "backup.schedule.update", item.name))
        try:
            db.commit()
        except IntegrityError as error:
            raise ApiProblem(
                409,
                "backup_schedule_conflict",
                "A backup schedule already uses this name.",
            ) from error
        return _schedule_view(item)


@router.post(
    "/schedules/{identity}/run",
    operation_id="runBackupSchedule",
    status_code=201,
    dependencies=WRITE,
)
def run_schedule_now(
    identity: UUID, request: Request, admin: Admin
) -> BackupRecordView:
    with Session(request.app.state.engine) as db:
        item = db.get(BackupSchedule, str(identity))
        if item is None:
            raise ApiProblem(
                404, "backup_schedule_missing", "Backup schedule not found."
            )
    record = _manager(request).create_snapshot(
        actor=admin.username, trigger="scheduled", schedule_id=str(identity)
    )
    return _record_view(record)


@router.delete(
    "/schedules/{identity}",
    operation_id="deleteBackupSchedule",
    status_code=204,
    dependencies=WRITE,
)
def delete_schedule(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as db:
        item = db.get(BackupSchedule, str(identity))
        if item is None:
            raise ApiProblem(
                404, "backup_schedule_missing", "Backup schedule not found."
            )
        db.add(audit_event(admin.username, "backup.schedule.delete", item.name))
        db.delete(item)
        db.commit()
    return Response(status_code=204)
