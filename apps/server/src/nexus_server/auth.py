import hashlib
import re
import secrets
from dataclasses import dataclass
from time import time
from typing import Annotated

from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from nexus_server.access import ROLE_CAPABILITIES, Capability, RoleName
from nexus_server.admin import PASSWORD_HASHER
from nexus_server.db import AuditEvent, LoginSession, User
from nexus_server.problem import ApiProblem, ErrorResponse

COOKIE = "nexus_session"
SESSION_LIFETIME = 8 * 60 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
AUTH_ERRORS = {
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
        with Session(connection.app.state.engine) as database:
            user = database.scalar(
                select(User)
                .join(LoginSession)
                .where(
                    LoginSession.token_hash == digest,
                    LoginSession.expires_at > int(time()),
                    User.disabled.is_(False),
                )
            )
            if user and user.role in ROLE_CAPABILITIES:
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
    database: Session, user: User, response: Response, *, secure: bool, now: int
) -> Account:
    token = secrets.token_urlsafe(32)
    database.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
    database.add(
        LoginSession(
            token_hash=token_digest(token),
            user_id=user.id,
            expires_at=now + SESSION_LIFETIME,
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
    engine = request.app.state.engine
    with Session(engine, expire_on_commit=False) as database:
        user = database.get(User, 1)
    if user is None:
        raise ApiProblem(
            503, "admin_not_initialized", "Initialize the local administrator first."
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
        valid_password = PASSWORD_HASHER.verify(user.password_hash, payload.password)
    except VerificationError:
        valid_password = False
    finally:
        slots.release()
    accepted = (
        valid_password
        and user.username == payload.username
        and not user.disabled
        and user.role == "administrator"
    )
    now = int(time())
    with Session(engine) as database:
        account = (
            issue_session(
                database,
                user,
                response,
                secure=request.app.state.settings.secure_cookies,
                now=now,
            )
            if accepted
            else None
        )
        database.add(
            AuditEvent(
                at=now,
                actor=user.username if accepted else None,
                action="auth.login",
                outcome="success" if accepted else "denied",
            )
        )
        database.commit()
    if account is None:
        raise ApiProblem(401, "invalid_credentials", "Incorrect username or password.")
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
