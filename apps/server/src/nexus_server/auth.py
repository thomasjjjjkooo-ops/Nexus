import hashlib
import re
import secrets
from contextlib import suppress
from dataclasses import dataclass
from time import time
from typing import Annotated, Any

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from nexus_server.access import ROLE_CAPABILITIES, Capability, RoleName
from nexus_server.admin import PASSWORD_HASHER
from nexus_server.db import (
    AuditEvent,
    LoginSession,
    LoginSessionMeta,
    User,
    UserMfa,
)
from nexus_server.problem import ApiProblem, ErrorResponse
from nexus_server.secrets import Vault
from nexus_server.totp import hash_recovery_code, verify_totp

COOKIE = "nexus_session"
SESSION_LIFETIME = 8 * 60 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
AUTH_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse, "description": "Authentication required"},
    403: {"model": ErrorResponse, "description": "Operation forbidden"},
    429: {"model": ErrorResponse, "description": "Rate limited"},
}
router = APIRouter(prefix="/api/v1/auth", responses=AUTH_ERRORS)


class Account(BaseModel):
    username: str
    role: RoleName


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256, repr=False)
    totp_code: str | None = Field(default=None, max_length=32, repr=False)
    recovery_code: str | None = Field(default=None, max_length=32, repr=False)


@dataclass(frozen=True)
class Principal:
    id: int
    username: str
    role: RoleName
    token_hash: str

    def can(self, capability: Capability) -> bool:
        return capability in ROLE_CAPABILITIES[self.role]


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_write_header(
    marker: Annotated[str | None, Header(alias="X-Nexus-Request")] = None,
) -> None:
    if marker != "1":
        raise ApiProblem(
            403,
            "request_header_required",
            "The request is missing the Nexus write header.",
        )


def session_principal(connection: HTTPConnection) -> Principal:
    token = connection.cookies.get(COOKIE, "")
    if TOKEN.fullmatch(token):
        digest = token_digest(token)
        now = int(time())
        with Session(connection.app.state.engine) as database:
            row = database.execute(
                select(User, LoginSessionMeta.last_seen_at)
                .join(LoginSession, LoginSession.user_id == User.id)
                .outerjoin(
                    LoginSessionMeta,
                    LoginSessionMeta.token_hash == LoginSession.token_hash,
                )
                .where(
                    LoginSession.token_hash == digest,
                    LoginSession.expires_at > now,
                    User.disabled.is_(False),
                )
            ).first()
            if row:
                user, last_seen = row
                if user.role in ROLE_CAPABILITIES:
                    if last_seen is None or now - last_seen >= 60:
                        with suppress(SQLAlchemyError):
                            updated = database.scalar(
                                update(LoginSessionMeta)
                                .where(LoginSessionMeta.token_hash == digest)
                                .values(last_seen_at=now)
                                .returning(LoginSessionMeta.token_hash)
                            )
                            if updated is None:
                                database.add(
                                    LoginSessionMeta(
                                        token_hash=digest,
                                        created_at=now,
                                        last_seen_at=now,
                                    )
                                )
                            database.commit()
                    return Principal(user.id, user.username, user.role, digest)
    raise ApiProblem(401, "authentication_required", "Sign in to Nexus.")


def authenticated(request: Request) -> Principal:
    principal = session_principal(request)
    request.app.state.account_limiter.reserve(str(principal.id))
    return principal


SignedIn = Annotated[Principal, Depends(authenticated)]


def permits(capability: Capability):
    def check(principal: SignedIn) -> Principal:
        if not principal.can(capability):
            raise ApiProblem(
                403, "permission_denied", "Your role cannot perform this operation."
            )
        return principal

    return check


require_admin = permits(Capability.ADMIN)
Admin = Annotated[Principal, Depends(require_admin)]
Observe = Annotated[Principal, Depends(permits(Capability.OBSERVE))]
Operate = Annotated[Principal, Depends(permits(Capability.OPERATE))]
ComputeAccess = Annotated[Principal, Depends(permits(Capability.COMPUTE))]


def issue_session(
    database: Session,
    user: User,
    response: Response,
    *,
    secure: bool,
    now: int,
    user_agent: str | None = None,
    client_ip: str | None = None,
) -> Account:
    token = secrets.token_urlsafe(32)
    digest = token_digest(token)
    database.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
    database.add(
        LoginSession(
            token_hash=digest,
            user_id=user.id,
            expires_at=now + SESSION_LIFETIME,
        )
    )
    database.flush()
    database.add(
        LoginSessionMeta(
            token_hash=digest,
            created_at=now,
            last_seen_at=now,
            user_agent=(user_agent or "")[:256] or None,
            client_ip=(client_ip or "")[:64] or None,
        )
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_LIFETIME,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/api/v1",
    )
    return Account(username=user.username, role=user.role)


def verify_local_password(
    request: Request, username: str, password: str
) -> User | None:
    """Check Argon2 outside the SQLite write transaction."""
    with Session(request.app.state.engine) as database:
        primary_admin = database.get(User, 1)
        if primary_admin is None:
            raise ApiProblem(
                503,
                "admin_not_initialized",
                "Initialize the local administrator first.",
            )
        candidate = database.scalar(select(User).where(User.username == username))
        target_hash = (
            candidate.password_hash if candidate else primary_admin.password_hash
        )

    slots = request.app.state.password_slots
    if not slots.acquire(timeout=2):
        raise ApiProblem(
            429,
            "login_rate_limited",
            "Wait for the current login verification.",
            {"Retry-After": "1"},
        )
    try:
        valid_password = PASSWORD_HASHER.verify(target_hash, password)
    except (VerificationError, InvalidHashError):
        return None
    finally:
        slots.release()
    if not valid_password or candidate is None or candidate.disabled:
        return None
    return candidate


def current_local_user(database: Session, verified: User | None) -> User | None:
    """Recheck the credentials in the transaction that will issue the session."""
    if verified is None:
        return None
    user = database.get(User, verified.id)
    if (
        user is None
        or user.disabled
        or user.role not in ROLE_CAPABILITIES
        or user.password_hash != verified.password_hash
    ):
        return None
    return user


def consume_mfa_code(
    mfa: UserMfa, vault: Vault, code: str, recovery: str, now: int
) -> bool:
    """Consume recovery codes on the attached row, atomically with session creation."""
    if code:
        secret = vault.open(mfa.secret_encrypted)
        if secret and verify_totp(secret, code, for_time=now):
            return True
    digest = hash_recovery_code(recovery or code)
    if digest not in (mfa.recovery_hashes or []):
        return False
    mfa.recovery_hashes = [value for value in mfa.recovery_hashes if value != digest]
    return True


@router.post(
    "/login",
    operation_id="signIn",
    dependencies=[Depends(require_write_header)],
    responses={
        503: {
            "model": ErrorResponse,
            "description": "Administrator initialization required",
        },
    },
)
def login(payload: LoginRequest, request: Request, response: Response) -> Account:
    request.app.state.login_limiter.reserve("local", "login_rate_limited")
    verified = verify_local_password(request, payload.username, payload.password)
    with Session(request.app.state.engine) as database:
        user = current_local_user(database, verified)
        now = int(time())
        if user is None:
            database.add(AuditEvent(at=now, action="auth.login", outcome="denied"))
            database.commit()
            raise ApiProblem(
                401, "invalid_credentials", "Incorrect username or password."
            )

        mfa = database.get(UserMfa, user.id)
        if mfa is not None and mfa.enabled_at is not None:
            code = (payload.totp_code or "").strip()
            recovery = (payload.recovery_code or "").strip()
            if not code and not recovery:
                database.add(
                    AuditEvent(
                        at=now,
                        actor=user.username,
                        action="auth.mfa.challenge",
                        outcome="pending",
                    )
                )
                database.commit()
                raise ApiProblem(
                    401,
                    "mfa_required",
                    "Enter your 6-digit authenticator code or a recovery code.",
                )
            if not consume_mfa_code(
                mfa, request.app.state.ai_vault, code, recovery, now
            ):
                database.add(
                    AuditEvent(
                        at=now,
                        actor=user.username,
                        action="auth.login",
                        outcome="denied",
                        subject="mfa",
                    )
                )
                database.commit()
                raise ApiProblem(
                    401,
                    "invalid_mfa_code",
                    "The verification code is invalid or expired.",
                )

        account = issue_session(
            database,
            user,
            response,
            secure=request.app.state.settings.secure_cookies,
            now=now,
            user_agent=request.headers.get("user-agent"),
            client_ip=request.client.host if request.client else None,
        )
        database.add(
            AuditEvent(
                at=now, actor=user.username, action="auth.login", outcome="success"
            )
        )
        database.commit()
    return account


@router.get("/me", operation_id="getAccount")
def account(principal: SignedIn) -> Account:
    return Account(username=principal.username, role=principal.role)


@router.post(
    "/logout",
    operation_id="signOut",
    status_code=204,
    dependencies=[Depends(require_write_header)],
)
def logout(request: Request, principal: SignedIn) -> Response:
    with Session(request.app.state.engine) as database:
        database.execute(
            delete(LoginSession).where(LoginSession.token_hash == principal.token_hash)
        )
        database.add(
            AuditEvent(
                at=int(time()),
                actor=principal.username,
                action="auth.logout",
                outcome="success",
            )
        )
        database.commit()
    response = Response(status_code=204)
    response.delete_cookie(
        COOKIE,
        path="/api/v1",
        httponly=True,
        secure=request.app.state.settings.secure_cookies,
        samesite="strict",
    )
    return response
