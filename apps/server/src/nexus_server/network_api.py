from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from nexus_server.auth import AUTH_ERRORS, Admin, require_write_header
from nexus_server.network_policy import APPS, Policy, ProxyEndpoint, StrictModel
from nexus_server.problem import ApiProblem

router = APIRouter(prefix="/api/v1/network", responses=AUTH_ERRORS)
WRITE = [Depends(require_write_header)]


class TargetOption(BaseModel):
    id: str
    name: str


class ApplicationOption(BaseModel):
    id: str
    engine: str


class NetworkState(BaseModel):
    enabled: bool
    revision: int
    policy: Policy
    pending: bool
    result: str
    targets: list[TargetOption]
    applications: list[ApplicationOption]
    endpoints: list[ProxyEndpoint]
    credentials: list[str]
    probe_enabled: bool


class Proposal(StrictModel):
    revision: int = Field(ge=0)
    policy: Policy


class ConfirmedProposal(Proposal):
    confirm: Literal[True]


class ConfigDiff(BaseModel):
    engine: str
    text: str


class TlsStatus(BaseModel):
    domain: str
    mode: str
    state: str
    expires_at: str | None = None
    issuer: str | None = None


class ConnectionTest(BaseModel):
    application: str
    duration_ms: int


@router.get("", operation_id="getNetworkConfiguration")
def state(request: Request, _admin: Admin) -> NetworkState:
    manager = request.app.state.network
    revision, policy, pending, result = manager.snapshot()
    settings = manager.settings
    return NetworkState(
        enabled=manager.enabled,
        revision=revision,
        policy=policy,
        pending=pending,
        result=result,
        targets=[
            TargetOption(id=key, name=target.name)
            for key, target in settings.targets.items()
        ],
        applications=[
            ApplicationOption(id=app, engine=engine)
            for app, (engine, _) in APPS.items()
        ],
        endpoints=settings.endpoints,
        credentials=sorted(settings.credentials),
        probe_enabled=settings.probe is not None,
    )


@router.post("/preview", operation_id="previewNetworkConfiguration", dependencies=WRITE)
def preview(payload: Proposal, request: Request, _admin: Admin) -> list[ConfigDiff]:
    return request.app.state.network.preview(payload.revision, payload.policy)


@router.post("/apply", operation_id="applyNetworkConfiguration", dependencies=WRITE)
def apply(payload: ConfirmedProposal, request: Request, admin: Admin) -> NetworkState:
    request.app.state.network.apply(payload.revision, payload.policy, admin.username)
    return state(request, admin)


@router.post("/recover", operation_id="recoverNetworkConfiguration", dependencies=WRITE)
def recover(request: Request, admin: Admin) -> NetworkState:
    manager = request.app.state.network
    with manager.lock:
        revision, policy, pending, _ = manager.snapshot()
        if not manager.enabled or not pending:
            raise ApiProblem(
                409,
                "network_recovery_unavailable",
                "There is no pending recovery on this instance.",
            )
        manager.recover(policy, revision, admin.username)
    return state(request, admin)


@router.get("/tls/{domain}", operation_id="getNetworkTls")
def tls(domain: str, request: Request, _admin: Admin) -> TlsStatus:
    manager = request.app.state.network
    _, policy, _, _ = manager.snapshot()
    rule = next((item for item in policy.routes if item.domain == domain), None)
    if rule is None:
        raise ApiProblem(
            404, "network_domain_missing", "The domain has no active ingress rule."
        )
    if rule.tls == "http":
        return TlsStatus(domain=domain, mode=rule.tls, state="http")
    return TlsStatus(
        domain=domain, mode=rule.tls, **manager.services.certificate(domain)
    )


@router.post(
    "/test/{application}", operation_id="testNetworkEgress", dependencies=WRITE
)
def test_application(
    application: Literal["comfyui", "code-server"], request: Request, _admin: Admin
) -> ConnectionTest:
    manager = request.app.state.network
    if not manager.enabled or manager.settings.probe is None:
        raise ApiProblem(
            409,
            "network_probe_unconfigured",
            "Configure an egress probe in the deployment settings.",
        )
    with manager.lock:
        duration = manager.services.egress(application, manager.settings.probe)
    return ConnectionTest(application=application, duration_ms=duration)
