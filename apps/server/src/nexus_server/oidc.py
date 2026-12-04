import re
from secrets import token_urlsafe
from time import time

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from httpx2 import HTTPError
from joserfc.errors import JoseError
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nexus_server.adapters.oidc import LIFETIME
from nexus_server.auth import AUTH_ERRORS, TOKEN, issue_session, token_digest
from nexus_server.db import AuditEvent, OidcAccount, OidcTransaction, User
from nexus_server.problem import ApiProblem, ErrorResponse

COOKIE = "nexus_oidc"
PATH = "/api/v1/auth/oidc"
router = APIRouter(prefix="/api/v1/auth", responses=AUTH_ERRORS)


class OidcStatus(BaseModel):
    enabled: bool


@router.get("/methods", operation_id="getSignInMethods")
def methods(request: Request) -> OidcStatus:
    return OidcStatus(enabled=request.app.state.oidc is not None)


@router.get(
    "/oidc/start",
    operation_id="startOidcSignIn",
    response_class=RedirectResponse,
    status_code=303,
    responses={503: {"model": ErrorResponse}},
)
def start(request: Request) -> RedirectResponse:
    provider = request.app.state.oidc
    if provider is None:
        raise ApiProblem(503, "oidc_disabled", "External sign-in is not configured.")
    request.app.state.oidc_limiter.reserve("start", "login_rate_limited")
    state, nonce, verifier, browser = (token_urlsafe(32) for _ in range(4))
    try:
        url = provider.authorization_url(state=state, nonce=nonce, verifier=verifier)
    except (HTTPError, ValueError):
        raise ApiProblem(
            503, "oidc_unavailable", "External sign-in is unavailable."
        ) from None
    now = int(time())
    with Session(request.app.state.engine) as database:
        database.execute(
            delete(OidcTransaction).where(OidcTransaction.expires_at <= now)
        )
        database.add(
            OidcTransaction(
                state_hash=token_digest(state),
                browser_hash=token_digest(browser),
                nonce=nonce,
                verifier=verifier,
                expires_at=now + LIFETIME,
            )
        )
        database.commit()
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        COOKIE,
        browser,
        max_age=LIFETIME,
        secure=True,
        httponly=True,
        samesite="lax",
        path=PATH,
    )
    return response


def consume(request: Request) -> tuple[str, str, str] | None:
    browser = request.cookies.get(COOKIE, "")
    query = request.query_params
    state, code = query.get("state", ""), query.get("code", "")
    if (
        not TOKEN.fullmatch(state)
        or not TOKEN.fullmatch(browser)
        or len(query.getlist("state")) != 1
        or len(query.getlist("code")) != 1
        or not re.fullmatch(r"[!-~]{1,4096}", code)
        or "error" in query
    ):
        return None
    with Session(request.app.state.engine) as database:
        transaction = database.execute(
            delete(OidcTransaction)
            .where(
                OidcTransaction.state_hash == token_digest(state),
                OidcTransaction.browser_hash == token_digest(browser),
                OidcTransaction.expires_at > int(time()),
            )
            .returning(OidcTransaction.nonce, OidcTransaction.verifier)
        ).first()
        database.commit()
        return (code, transaction.nonce, transaction.verifier) if transaction else None


@router.get(
    "/oidc/callback",
    operation_id="finishOidcSignIn",
    response_class=RedirectResponse,
    status_code=303,
)
def callback(request: Request) -> RedirectResponse:
    provider = request.app.state.oidc
    request.app.state.oidc_limiter.reserve("callback", "login_rate_limited")
    response = RedirectResponse("/?oidc=failed", status_code=303)
    response.delete_cookie(
        COOKIE, secure=True, httponly=True, samesite="lax", path=PATH
    )
    transaction = consume(request) if provider else None
    if transaction is None:
        return response
    code, nonce, verifier = transaction
    issuer = provider.settings.issuer
    subject = None
    try:
        if request.query_params.get("iss", issuer) == issuer:
            subject = provider.exchange(code, nonce=nonce, verifier=verifier)
    except (HTTPError, ValueError, JoseError, TypeError, KeyError):
        pass
    now = int(time())
    with Session(request.app.state.engine) as database:
        user = (
            database.scalar(
                select(User)
                .join(OidcAccount)
                .where(
                    OidcAccount.issuer == issuer,
                    OidcAccount.subject == subject,
                    User.disabled.is_(False),
                )
            )
            if subject
            else None
        )
        if user:
            issue_session(database, user, response, secure=True, now=now)
            response.headers["Location"] = "/"
        database.add(
            AuditEvent(
                at=now,
                actor=user.username if user else None,
                action="auth.oidc",
                outcome="success" if user else "denied",
            )
        )
        database.commit()
    return response
