from datetime import datetime
from time import time
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.db import ApplicationPassword
from nexus_server.problem import ApiProblem, ErrorResponse

router = APIRouter(
    prefix="/api/v1/passwords",
    responses=AUTH_ERRORS
    | {
        404: {"model": ErrorResponse, "description": "Password entry not found"},
        503: {"model": ErrorResponse, "description": "Credential storage unavailable"},
    },
)
WRITE = [Depends(require_write_header)]
Password = Annotated[SecretStr, Field(min_length=1, max_length=4096)]


class PasswordDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    username: str = Field(default="", max_length=160)


class PasswordInput(PasswordDetails):
    password: Password


class PasswordUpdate(PasswordDetails):
    password: Password | None = None


class PasswordEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    application: str
    username: str
    updated_at: datetime


class PasswordList(BaseModel):
    enabled: bool
    entries: list[PasswordEntry]


class RevealedPassword(BaseModel):
    password: str = Field(repr=False)


def get_entry(database: Session, identity: UUID) -> ApplicationPassword:
    entry = database.get(ApplicationPassword, str(identity))
    if entry is None:
        raise ApiProblem(404, "password_missing", "The password entry does not exist.")
    return entry


@router.get("", operation_id="listAppPasswords")
def list_passwords(request: Request, _admin: Admin) -> PasswordList:
    entry = ApplicationPassword
    with Session(request.app.state.engine) as database:
        rows = database.scalars(
            select(entry)
            .options(load_only(entry.application, entry.username, entry.updated_at))
            .order_by(entry.application, entry.username, entry.id)
        )
        return PasswordList(
            enabled=request.app.state.password_vault.enabled,
            entries=[PasswordEntry.model_validate(row) for row in rows],
        )


@router.post("", status_code=201, operation_id="createAppPassword", dependencies=WRITE)
def create_password(
    payload: PasswordInput, request: Request, admin: Admin
) -> PasswordEntry:
    identity = str(uuid4())
    vault = request.app.state.password_vault
    entry = ApplicationPassword(
        id=identity,
        application=payload.application,
        username=payload.username,
        encrypted_password=vault.seal(
            identity + ":" + payload.password.get_secret_value()
        ),
        updated_at=int(time()),
    )
    with Session(request.app.state.engine) as database:
        database.add(entry)
        database.add(audit_event(admin.username, "password.create", identity))
        metadata = PasswordEntry.model_validate(entry)
        database.commit()
        return metadata


@router.put("/{identity}", operation_id="updateAppPassword", dependencies=WRITE)
def update_password(
    identity: UUID, payload: PasswordUpdate, request: Request, admin: Admin
) -> PasswordEntry:
    with Session(request.app.state.engine) as database:
        entry = get_entry(database, identity)
        entry.application = payload.application
        entry.username = payload.username
        if payload.password is not None:
            entry.encrypted_password = request.app.state.password_vault.seal(
                entry.id + ":" + payload.password.get_secret_value()
            )
        entry.updated_at = int(time())
        database.add(audit_event(admin.username, "password.update", entry.id))
        metadata = PasswordEntry.model_validate(entry)
        database.commit()
        return metadata


@router.post("/{identity}/reveal", operation_id="revealAppPassword", dependencies=WRITE)
def reveal_password(identity: UUID, request: Request, admin: Admin) -> RevealedPassword:
    vault = request.app.state.password_vault
    with Session(request.app.state.engine) as database:
        entry = get_entry(database, identity)
        try:
            value = vault.open(entry.encrypted_password)
            prefix = entry.id + ":"
            if value is None or not value.startswith(prefix):
                raise vault.invalid()
        except ApiProblem:
            database.add(
                audit_event(admin.username, "password.reveal", entry.id, "failed")
            )
            database.commit()
            raise
        database.add(audit_event(admin.username, "password.reveal", entry.id))
        database.commit()
        return RevealedPassword(password=value[len(prefix) :])


@router.delete(
    "/{identity}", status_code=204, operation_id="deleteAppPassword", dependencies=WRITE
)
def delete_password(identity: UUID, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        entry = get_entry(database, identity)
        database.add(audit_event(admin.username, "password.delete", entry.id))
        database.delete(entry)
        database.commit()
    return Response(status_code=204)
