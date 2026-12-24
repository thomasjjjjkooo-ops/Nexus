"""User governance, session management, password change, and TOTP MFA endpoints."""

import hashlib
from datetime import UTC, datetime
from time import time
from typing import Annotated

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.access import RoleName
from nexus_server.admin import PASSWORD_HASHER
from nexus_server.applications import audit_event
from nexus_server.auth import AUTH_ERRORS, Admin, SignedIn, require_write_header
from nexus_server.db import (
    AppAuthSession,
    LoginSession,
    LoginSessionMeta,
    OidcAccount,
    User,
    UserMfa,
)
from nexus_server.problem import ApiProblem, ErrorResponse
from nexus_server.totp import (
    generate_recovery_codes,
    generate_secret,
    hash_recovery_code,
    provisioning_uri,
    verify_totp,
)

WRITES = [Depends(require_write_header)]
router = APIRouter(
    prefix="/api/v1",
    responses=AUTH_ERRORS
    | {
        404: {"model": ErrorResponse, "description": "User or session not found"},
        409: {"model": ErrorResponse, "description": "User conflict or safety guard"},
    },
)

Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$"
    ),
]


def _session_public_id(token_hash: str) -> str:
    return hashlib.sha256(f"sid:{token_hash}".encode()).hexdigest()[:16]


def _dt(ts: int | None) -> datetime | None:
    return datetime.fromtimestamp(ts, UTC) if ts is not None else None


class UserView(BaseModel):
    id: int
    username: str
    role: RoleName
    disabled: bool
    mfa_enabled: bool
    active_sessions: int
    oidc_linked: bool


class CreateUserInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    password: str = Field(min_length=12, max_length=256, repr=False)
    role: RoleName


class UpdateUserInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: RoleName | None = None
    disabled: bool | None = None


class SessionView(BaseModel):
    id: str
    user_id: int
    username: str
    role: RoleName
    current: bool
    created_at: datetime | None
    last_seen_at: datetime | None
    expires_at: datetime
    user_agent: str | None
    client_ip: str | None


class ChangePasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=256, repr=False)
    new_password: str = Field(min_length=12, max_length=256, repr=False)


class MfaStatusView(BaseModel):
    enabled: bool
    pending: bool
    enabled_at: datetime | None
    recovery_remaining: int
    vault_enabled: bool


class MfaSetupView(BaseModel):
    secret: str
    otpauth_uri: str
    recovery_codes: list[str]


class MfaVerifyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=32, repr=False)


class MfaDisableInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=256, repr=False)
    code: str = Field(min_length=6, max_length=32, repr=False)


def _user_view(session: Session, user: User, now: int) -> UserView:
    mfa = session.get(UserMfa, user.id)
    active_sessions = (
        session.scalar(
            select(func.count(LoginSession.token_hash)).where(
                LoginSession.user_id == user.id,
                LoginSession.expires_at > now,
            )
        )
        or 0
    )
    oidc = session.scalar(
        select(OidcAccount.user_id).where(OidcAccount.user_id == user.id).limit(1)
    )
    return UserView(
        id=user.id,
        username=user.username,
        role=user.role,  # type: ignore[arg-type]
        disabled=user.disabled,
        mfa_enabled=bool(mfa and mfa.enabled_at is not None),
        active_sessions=int(active_sessions),
        oidc_linked=oidc is not None,
    )


@router.get("/users", operation_id="listUsers")
def list_users(request: Request, _admin: Admin) -> list[UserView]:
    now = int(time())
    with Session(request.app.state.engine) as session:
        users = session.scalars(select(User).order_by(User.id)).all()
        return [_user_view(session, user, now) for user in users]


@router.post("/users", status_code=201, operation_id="createUser", dependencies=WRITES)
def create_user(payload: CreateUserInput, request: Request, admin: Admin) -> UserView:
    now = int(time())
    password_hash = PASSWORD_HASHER.hash(payload.password)
    with Session(request.app.state.engine) as session:
        user = User(
            username=payload.username,
            password_hash=password_hash,
            role=payload.role,
            disabled=False,
        )
        session.add(user)
        try:
            session.flush()
        except IntegrityError as error:
            raise ApiProblem(
                409, "user_exists", "A user with this username already exists."
            ) from error
        session.add(audit_event(admin.username, "user.create", user.username))
        view = _user_view(session, user, now)
        session.commit()
        return view


@router.put("/users/{user_id}", operation_id="updateUser", dependencies=WRITES)
def update_user(
    user_id: int, payload: UpdateUserInput, request: Request, admin: Admin
) -> UserView:
    now = int(time())
    with Session(request.app.state.engine) as session:
        user = session.get(User, user_id)
        if user is None:
            raise ApiProblem(404, "user_missing", "The user account does not exist.")
        next_role = payload.role if payload.role is not None else user.role
        next_disabled = (
            payload.disabled if payload.disabled is not None else user.disabled
        )
        was_active_admin = user.role == "administrator" and not user.disabled
        will_be_active_admin = next_role == "administrator" and not next_disabled
        if was_active_admin and not will_be_active_admin:
            active_admins = (
                session.scalar(
                    select(func.count(User.id)).where(
                        User.role == "administrator", User.disabled.is_(False)
                    )
                )
                or 0
            )
            if active_admins <= 1:
                raise ApiProblem(
                    409,
                    "last_admin_protected",
                    "Cannot disable or demote the last active administrator.",
                )
        role_changed = next_role != user.role
        user.role = next_role
        user.disabled = next_disabled
        if next_disabled or role_changed:
            session.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
            session.execute(
                delete(AppAuthSession).where(AppAuthSession.user_id == user.id)
            )
        session.add(audit_event(admin.username, "user.update", user.username))
        view = _user_view(session, user, now)
        session.commit()
        return view


@router.post(
    "/users/{user_id}/reset-mfa",
    status_code=204,
    operation_id="resetUserMfa",
    dependencies=WRITES,
)
def reset_user_mfa(user_id: int, request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as session:
        user = session.get(User, user_id)
        if user is None:
            raise ApiProblem(404, "user_missing", "The user account does not exist.")
        mfa = session.get(UserMfa, user.id)
        if mfa is not None:
            session.delete(mfa)
        session.add(audit_event(admin.username, "user.mfa.reset", user.username))
        session.commit()
    return Response(status_code=204)


@router.get("/sessions", operation_id="listSessions")
def list_sessions(request: Request, principal: SignedIn) -> list[SessionView]:
    now = int(time())
    with Session(request.app.state.engine) as session:
        stmt = (
            select(LoginSession, User, LoginSessionMeta)
            .join(User, LoginSession.user_id == User.id)
            .outerjoin(
                LoginSessionMeta,
                LoginSessionMeta.token_hash == LoginSession.token_hash,
            )
            .where(LoginSession.expires_at > now)
            .order_by(LoginSession.expires_at.desc())
        )
        if principal.role != "administrator":
            stmt = stmt.where(LoginSession.user_id == principal.id)
        rows = session.execute(stmt).all()
        return [
            SessionView(
                id=_session_public_id(item.token_hash),
                user_id=user.id,
                username=user.username,
                role=user.role,  # type: ignore[arg-type]
                current=item.token_hash == principal.token_hash,
                created_at=_dt(meta.created_at) if meta else None,
                last_seen_at=_dt(meta.last_seen_at) if meta else None,
                expires_at=datetime.fromtimestamp(item.expires_at, UTC),
                user_agent=meta.user_agent if meta else None,
                client_ip=meta.client_ip if meta else None,
            )
            for item, user, meta in rows
        ]


@router.delete(
    "/sessions/{session_id}",
    status_code=204,
    operation_id="revokeSession",
    dependencies=WRITES,
)
def revoke_session(session_id: str, request: Request, principal: SignedIn) -> Response:
    with Session(request.app.state.engine) as session:
        rows = session.scalars(select(LoginSession)).all()
        target = next(
            (row for row in rows if _session_public_id(row.token_hash) == session_id),
            None,
        )
        if target is None:
            raise ApiProblem(
                404, "session_missing", "The login session does not exist."
            )
        if principal.role != "administrator" and target.user_id != principal.id:
            raise ApiProblem(
                403,
                "permission_denied",
                "Your role cannot revoke another user's session.",
            )
        session.delete(target)
        session.add(audit_event(principal.username, "session.revoke", session_id))
        session.commit()
    return Response(status_code=204)


@router.post(
    "/auth/password",
    status_code=204,
    operation_id="changeOwnPassword",
    dependencies=WRITES,
)
def change_password(
    payload: ChangePasswordInput, request: Request, principal: SignedIn
) -> Response:
    with Session(request.app.state.engine) as session:
        user = session.get(User, principal.id)
        if user is None:
            raise ApiProblem(404, "user_missing", "The user account does not exist.")
        try:
            valid = PASSWORD_HASHER.verify(user.password_hash, payload.current_password)
        except (VerificationError, InvalidHashError):
            valid = False
        if not valid:
            session.add(
                audit_event(
                    principal.username,
                    "auth.password.change",
                    principal.username,
                    "denied",
                )
            )
            session.commit()
            raise ApiProblem(
                401,
                "invalid_current_password",
                "The current password is incorrect.",
            )
        user.password_hash = PASSWORD_HASHER.hash(payload.new_password)
        session.execute(
            delete(LoginSession).where(
                LoginSession.user_id == user.id,
                LoginSession.token_hash != principal.token_hash,
            )
        )
        session.execute(delete(AppAuthSession).where(AppAuthSession.user_id == user.id))
        session.add(
            audit_event(principal.username, "auth.password.change", principal.username)
        )
        session.commit()
    return Response(status_code=204)


@router.get("/auth/mfa", operation_id="getMfaStatus")
def mfa_status(request: Request, principal: SignedIn) -> MfaStatusView:
    with Session(request.app.state.engine) as session:
        mfa = session.get(UserMfa, principal.id)
    return MfaStatusView(
        enabled=bool(mfa and mfa.enabled_at is not None),
        pending=bool(mfa and mfa.enabled_at is None),
        enabled_at=_dt(mfa.enabled_at) if mfa else None,
        recovery_remaining=len(mfa.recovery_hashes or []) if mfa else 0,
        vault_enabled=request.app.state.ai_vault.enabled,
    )


@router.post("/auth/mfa/setup", operation_id="setupMfa", dependencies=WRITES)
def setup_mfa(request: Request, principal: SignedIn) -> MfaSetupView:
    vault = request.app.state.ai_vault
    if not vault.enabled:
        raise ApiProblem(
            503,
            "vault_disabled",
            "Configure the Nexus encryption key before enabling TOTP MFA.",
        )
    secret = generate_secret()
    codes, hashes = generate_recovery_codes()
    sealed = vault.seal(secret)
    now = int(time())
    with Session(request.app.state.engine) as session:
        existing = session.get(UserMfa, principal.id)
        if existing is not None:
            if existing.enabled_at is not None:
                raise ApiProblem(
                    409,
                    "mfa_already_enabled",
                    "Disable the current authenticator before starting a new setup.",
                )
            existing.secret_encrypted = sealed
            existing.recovery_hashes = hashes
            existing.enabled_at = None
            existing.created_at = now
        else:
            session.add(
                UserMfa(
                    user_id=principal.id,
                    secret_encrypted=sealed,
                    recovery_hashes=hashes,
                    enabled_at=None,
                    created_at=now,
                )
            )
        session.add(
            audit_event(principal.username, "auth.mfa.setup", principal.username)
        )
        session.commit()
    return MfaSetupView(
        secret=secret,
        otpauth_uri=provisioning_uri(secret, principal.username),
        recovery_codes=codes,
    )


@router.post("/auth/mfa/enable", operation_id="enableMfa", dependencies=WRITES)
def enable_mfa(
    payload: MfaVerifyInput, request: Request, principal: SignedIn
) -> MfaStatusView:
    now = int(time())
    with Session(request.app.state.engine) as session:
        mfa = session.get(UserMfa, principal.id)
        if mfa is None:
            raise ApiProblem(
                404, "mfa_not_configured", "Start MFA setup before verifying a code."
            )
        secret = request.app.state.ai_vault.open(mfa.secret_encrypted)
        if not secret or not verify_totp(secret, payload.code, for_time=now):
            session.add(
                audit_event(
                    principal.username, "auth.mfa.enable", principal.username, "denied"
                )
            )
            session.commit()
            raise ApiProblem(
                401,
                "invalid_mfa_code",
                "The verification code is invalid or expired.",
            )
        mfa.enabled_at = now
        session.add(
            audit_event(principal.username, "auth.mfa.enable", principal.username)
        )
        remaining = len(mfa.recovery_hashes or [])
        session.commit()
    return MfaStatusView(
        enabled=True,
        pending=False,
        enabled_at=_dt(now),
        recovery_remaining=remaining,
        vault_enabled=request.app.state.ai_vault.enabled,
    )


@router.post(
    "/auth/mfa/disable",
    status_code=204,
    operation_id="disableMfa",
    dependencies=WRITES,
)
def disable_mfa(
    payload: MfaDisableInput, request: Request, principal: SignedIn
) -> Response:
    now = int(time())
    with Session(request.app.state.engine) as session:
        user = session.get(User, principal.id)
        mfa = session.get(UserMfa, principal.id)
        if user is None or mfa is None:
            raise ApiProblem(404, "mfa_not_configured", "MFA is not configured.")
        try:
            valid_pw = PASSWORD_HASHER.verify(user.password_hash, payload.password)
        except (VerificationError, InvalidHashError):
            valid_pw = False
        if not valid_pw:
            raise ApiProblem(
                401, "invalid_current_password", "The current password is incorrect."
            )
        secret = request.app.state.ai_vault.open(mfa.secret_encrypted)
        valid_totp = bool(secret and verify_totp(secret, payload.code, for_time=now))
        valid_recovery = hash_recovery_code(payload.code) in (mfa.recovery_hashes or [])
        if not (valid_totp or valid_recovery):
            raise ApiProblem(
                401,
                "invalid_mfa_code",
                "The verification code is invalid or expired.",
            )
        session.delete(mfa)
        session.add(
            audit_event(principal.username, "auth.mfa.disable", principal.username)
        )
        session.commit()
    return Response(status_code=204)
