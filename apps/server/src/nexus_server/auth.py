import hashlib
import re
import secrets
from collections import deque
from dataclasses import dataclass
from threading import Lock
from time import monotonic, time
from typing import Annotated, Literal

from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.requests import HTTPConnection

from nexus_server.admin import PASSWORD_HASHER
from nexus_server.db import AuditEvent, LoginSession, User
from nexus_server.problem import ApiProblem, ErrorResponse

COOKIE = "nexus_session"
SESSION_LIFETIME = 8 * 60 * 60
AUTH_ERRORS = {
    401: {"model": ErrorResponse, "description": "Authentication required"},
    403: {"model": ErrorResponse, "description": "Operation forbidden"},
}
router = APIRouter(prefix="/api/v1/auth", responses=AUTH_ERRORS)


class LoginLimiter:
    def __init__(self) -> None:
        self.attempts: deque[float] = deque()
        self.lock = Lock()

    def reserve(self) -> None:
        with self.lock:
            now = monotonic()
            while self.attempts and now - self.attempts[0] >= 60:
                self.attempts.popleft()
            if len(self.attempts) >= 8:
                raise ApiProblem(
                    429, "login_rate_limited", "Wait one minute before trying again."
                )
            self.attempts.append(now)


class Account(BaseModel):
    username: str
    role: Literal["administrator"] = "administrator"


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256, repr=False)


@dataclass(frozen=True)
class Principal:
    username: str
    token_hash: str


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


def session_admin(connection: HTTPConnection) -> Principal:
    token = connection.cookies.get(COOKIE, "")
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        digest = token_digest(token)
        with Session(connection.app.state.engine) as database:
            username = database.scalar(
                select(User.username)
                .join(LoginSession)
                .where(
                    LoginSession.token_hash == digest,
                    LoginSession.expires_at > int(time()),
                    User.role == "administrator",
                )
            )
        if username:
            return Principal(username, digest)
    raise ApiProblem(
        401, "authentication_required", "Sign in as the local administrator."
    )


def require_admin(request: Request) -> Principal:
    return session_admin(request)


Admin = Annotated[Principal, Depends(require_admin)]


@router.post(
    "/login",
    operation_id="signIn",
    dependencies=[Depends(require_write_header)],
    responses={
        429: {"model": ErrorResponse, "description": "Login rate limited"},
        503: {
            "model": ErrorResponse,
            "description": "Administrator initialization required",
        },
    },
)
def login(payload: LoginRequest, request: Request, response: Response) -> Account:
    request.app.state.login_limiter.reserve()
    engine = request.app.state.engine
    with Session(engine, expire_on_commit=False) as database:
        user = database.get(User, 1)
    if user is None:
        raise ApiProblem(
            503, "admin_not_initialized", "Initialize the local administrator first."
        )
    try:
        valid_password = PASSWORD_HASHER.verify(user.password_hash, payload.password)
    except VerificationError:
        valid_password = False
    authenticated = (
        valid_password
        and user.username == payload.username
        and user.role == "administrator"
    )
    now = int(time())
    token = secrets.token_urlsafe(32)
    with Session(engine) as database:
        if authenticated:
            database.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
            database.add(
                LoginSession(
                    token_hash=token_digest(token),
                    user_id=user.id,
                    expires_at=now + SESSION_LIFETIME,
                )
            )
        database.add(
            AuditEvent(
                at=now,
                actor=user.username if authenticated else None,
                action="auth.login",
                outcome="success" if authenticated else "denied",
            )
        )
        database.commit()
    if not authenticated:
        raise ApiProblem(401, "invalid_credentials", "Incorrect username or password.")
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_LIFETIME,
        httponly=True,
        secure=request.app.state.settings.secure_cookies,
        samesite="strict",
        path="/api/v1",
    )
    return Account(username=user.username)


@router.get("/me", operation_id="getAccount")
def account(admin: Admin) -> Account:
    return Account(username=admin.username)


@router.post(
    "/logout",
    operation_id="signOut",
    status_code=204,
    dependencies=[Depends(require_write_header)],
)
def logout(request: Request, admin: Admin) -> Response:
    with Session(request.app.state.engine) as database:
        database.execute(
            delete(LoginSession).where(LoginSession.token_hash == admin.token_hash)
        )
        database.add(
            AuditEvent(
                at=int(time()),
                actor=admin.username,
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
