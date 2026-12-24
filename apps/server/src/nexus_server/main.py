import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from http import HTTPStatus
from secrets import token_bytes
from threading import BoundedSemaphore, Lock

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from httpx2 import AsyncClient, Client, HTTPTransport, Limits, Timeout
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from nexus_server import __version__
from nexus_server.adapters.backup_storage import BackupStorageAdapter
from nexus_server.adapters.comfyui import ComfyUI
from nexus_server.adapters.deployment_engine import DeploymentEngine
from nexus_server.adapters.docker import DockerAdapter
from nexus_server.adapters.external import ExternalAdapter, HttpProbe
from nexus_server.adapters.litellm import LiteLLM
from nexus_server.adapters.lmstudio import LmStudio
from nexus_server.adapters.mcp import McpAdapter
from nexus_server.adapters.network_services import NetworkServices
from nexus_server.adapters.notifications import NotificationAdapter
from nexus_server.adapters.oidc import OidcProvider
from nexus_server.adapters.ollama import Ollama
from nexus_server.adapters.openlist import OpenListAdapter
from nexus_server.adapters.syncthing import Syncthing
from nexus_server.ai_gateway import admin_router as ai_router
from nexus_server.ai_gateway import gateway_router
from nexus_server.alerts import AlertManager
from nexus_server.alerts_api import router as alerts_router
from nexus_server.api import router
from nexus_server.app_auth import admin_router as app_auth_router
from nexus_server.app_auth import portal_router as app_auth_portal_router
from nexus_server.appearance import router as appearance_router
from nexus_server.applications import router as apps_router
from nexus_server.auth import router as auth_router
from nexus_server.backups_api import BackupManager
from nexus_server.backups_api import router as backups_router
from nexus_server.catalog import load_catalog
from nexus_server.catalog_api import router as catalog_router
from nexus_server.comfy_api import router as comfy_router
from nexus_server.comfy_worker import ComfyWorker
from nexus_server.compute_api import router as compute_router
from nexus_server.compute_scheduler import ComputeScheduler
from nexus_server.config import Settings
from nexus_server.db import build_engine
from nexus_server.deployment_worker import DeploymentWorker
from nexus_server.lmstudio_api import router as lmstudio_router
from nexus_server.mcp_api import gateway_router as mcp_gateway_router
from nexus_server.mcp_api import router as mcp_router
from nexus_server.metrics_api import router as metrics_router
from nexus_server.models_api import router as models_router
from nexus_server.models_api import sync_local_model_assets
from nexus_server.monitor import ServiceMonitorWorker
from nexus_server.monitor import router as monitor_router
from nexus_server.network_api import router as network_router
from nexus_server.network_manager import NetworkManager, NetworkSettings
from nexus_server.nodes_api import router as nodes_router
from nexus_server.observability import router as observability_router
from nexus_server.oidc import router as oidc_router
from nexus_server.ollama_api import router as ollama_router
from nexus_server.openlist_api import OpenListManager
from nexus_server.openlist_api import router as openlist_router
from nexus_server.passwords import router as passwords_router
from nexus_server.problem import ApiProblem, error_response
from nexus_server.rate_limit import RateLimiter
from nexus_server.secrets import Vault
from nexus_server.security_api import router as security_router
from nexus_server.tavern_sync import TavernSync
from nexus_server.tavern_sync import router as tavern_sync_router

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        app.state.engine = build_engine(settings.database_url)
        app.state.settings = settings
        app.state.oidc = OidcProvider(settings.oidc) if settings.oidc else None
        app.state.oidc_limiter = RateLimiter(30)
        app.state.password_slots = BoundedSemaphore(1)
        app.state.login_limiter = RateLimiter(settings.login_per_minute)
        app.state.account_limiter = RateLimiter(settings.account_per_minute)
        app.state.ip_limiter = RateLimiter(settings.api_peer_per_minute)
        probe_client = Client(
            trust_env=False, timeout=2.0, limits=Limits(max_connections=16)
        )
        docker_client = None
        if settings.docker_socket:
            docker_client = Client(
                base_url="http://docker/v1.48",
                transport=HTTPTransport(uds=settings.docker_socket),
                trust_env=False,
                timeout=Timeout(8, connect=2),
            )
        probe = HttpProbe(probe_client, settings.health_targets)
        app.state.external = ExternalAdapter(probe)
        app.state.docker = DockerAdapter(docker_client, probe)
        monitor_worker = ServiceMonitorWorker(
            app.state.engine,
            app.state,
            interval_seconds=settings.monitor_interval_seconds,
            retention_days=settings.monitor_retention_days,
        )
        app.state.monitor_worker = monitor_worker
        app.state.catalog = load_catalog(settings.catalog_dir)
        app.state.deployment_engine = DeploymentEngine(
            app.state.docker, settings.docker_socket, settings.runtime_scope
        )
        worker = DeploymentWorker(
            app.state.engine,
            app.state.deployment_engine,
            app.state.catalog,
            allowed_bind_roots=settings.storage_bind_roots,
        )
        app.state.deployment_worker = worker
        ai_http = Client(
            trust_env=False,
            timeout=Timeout(120, connect=5),
            limits=Limits(max_connections=16),
        )
        ai_stream = AsyncClient(
            trust_env=False,
            timeout=Timeout(120, connect=5),
            limits=Limits(max_connections=24),
        )
        comfy_http = Client(
            trust_env=False, timeout=8, limits=Limits(max_connections=16)
        )
        app.state.litellm = LiteLLM(
            settings.litellm_url, settings.litellm_key, ai_http, ai_stream
        )
        app.state.ai_vault = Vault(settings.ai_encryption_key, settings.ai_previous_key)
        app.state.password_vault = Vault(
            settings.ai_encryption_key, settings.ai_previous_key, scope="password"
        )
        worker.password_vault = app.state.password_vault
        alert_http = Client(
            trust_env=False,
            timeout=Timeout(8, connect=3),
            limits=Limits(max_connections=8),
        )
        app.state.notifications = NotificationAdapter(
            alert_http, settings.alert_targets, settings.alert_smtp_hosts
        )
        app.state.alerts = AlertManager(
            app.state.engine,
            app.state.notifications,
            app.state.ai_vault,
            settings.database_url,
        )
        worker.alerts = app.state.alerts
        backup_http = Client(
            trust_env=False,
            timeout=Timeout(30, connect=5),
            limits=Limits(max_connections=4),
        )
        backup_manager = BackupManager(
            app.state.engine,
            settings,
            app.state.ai_vault,
            BackupStorageAdapter(backup_http, settings.backup_targets),
            app.state.alerts,
        )
        app.state.backups = backup_manager
        openlist_http = Client(
            trust_env=False,
            timeout=Timeout(12, connect=4),
            limits=Limits(max_connections=8),
        )
        openlist_manager = OpenListManager(
            app.state.engine,
            settings,
            app.state.ai_vault,
            OpenListAdapter(openlist_http, settings.openlist_targets),
            app.state.alerts,
        )
        app.state.openlist = openlist_manager
        tavern_sync_http = None
        if settings.tavern_sync_socket and settings.tavern_sync_key:
            tavern_sync_http = Client(
                base_url="http://localhost",
                transport=HTTPTransport(uds=settings.tavern_sync_socket),
                headers={"X-API-Key": settings.tavern_sync_key},
                timeout=Timeout(8, connect=2),
                trust_env=False,
            )
        app.state.tavern_sync = TavernSync(
            Syncthing(tavern_sync_http), settings.tavern_sync_root
        )
        app.state.ai_registry_lock = Lock()
        app.state.ai_usage_lock = Lock()
        app.state.ai_event_key = token_bytes(32)
        app.state.portal_mfa_key = token_bytes(32)
        app.state.comfy = ComfyUI(comfy_http, settings.ai_targets)
        app.state.lmstudio = LmStudio(ai_http, settings.ai_targets)
        app.state.ollama = Ollama(ai_http, settings.ai_targets)
        app.state.mcp = McpAdapter(comfy_http, settings.mcp_targets)
        comfy_worker = ComfyWorker(app.state.engine, app.state.comfy)
        app.state.comfy_worker = comfy_worker
        compute = ComputeScheduler(
            app.state.engine, app.state.comfy, comfy_worker, ai_stream
        )
        app.state.compute = compute
        network_settings = NetworkSettings()
        app.state.network = NetworkManager(
            app.state.engine,
            network_settings,
            NetworkServices(
                app.state.deployment_engine, network_settings.project, comfy_http
            ),
        )
        try:
            app.state.network.initialize()
        except (ApiProblem, OSError, SQLAlchemyError):
            logger.warning(
                "Network service initialization requires operator attention."
            )
        try:
            # An empty configuration also removes stale local inventory entries.
            sync_local_model_assets(app.state.engine, settings.model_dirs)
        except (OSError, SQLAlchemyError):
            logger.warning("Initial local model directory scan failed.")
        monitor_worker.start()
        backup_manager.start()
        openlist_manager.start()
        if settings.docker_socket:
            worker.start()
        if settings.ai_targets:
            comfy_worker.start()
        compute_task = (
            asyncio.create_task(compute.loop()) if compute.executors else None
        )
        try:
            yield
        finally:
            if compute_task:
                compute.stopping = True
                await compute_task
                await compute.close()
            if settings.ai_targets:
                comfy_worker.close()
            monitor_worker.close()
            backup_manager.close()
            openlist_manager.close()
            if settings.docker_socket:
                worker.close()
            if docker_client is not None:
                docker_client.close()
            probe_client.close()
            backup_http.close()
            openlist_http.close()
            if tavern_sync_http is not None:
                tavern_sync_http.close()
            alert_http.close()
            comfy_http.close()
            ai_http.close()
            await ai_stream.aclose()
            if app.state.oidc:
                app.state.oidc.client.close()
            app.state.engine.dispose()

    app = FastAPI(
        title="Nexus API",
        version=__version__,
        lifespan=lifespan,
        openapi_url=None if settings.production else "/openapi.json",
        docs_url=None if settings.production else "/docs",
        redoc_url=None if settings.production else "/redoc",
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(settings.allowed_hosts),
        www_redirect=False,
    )

    @app.middleware("http")
    async def enforce_api_policy(request: Request, call_next):
        is_api = request.url.path.startswith(("/api/v1/", "/llm/v1/", "/mcp/v1/"))
        is_portal = request.url.path.startswith("/__nexus_auth/")
        if (is_api or is_portal) and request.url.path != "/api/v1/health":
            try:
                app.state.ip_limiter.reserve(
                    request.client.host if request.client else "unknown"
                )
            except ApiProblem as error:
                return error_response(
                    error.status, error.code, error.message, error.headers
                )
        response = await call_next(request)
        if is_api:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        elif is_portal:
            response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.exception_handler(ApiProblem)
    async def api_problem(_request: Request, error: ApiProblem) -> JSONResponse:
        return error_response(error.status, error.code, error.message, error.headers)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(
        _request: Request, _error: SQLAlchemyError
    ) -> JSONResponse:
        return error_response(
            503, "database_unavailable", "The database could not complete the request."
        )

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException) -> JSONResponse:
        try:
            message = HTTPStatus(error.status_code).phrase
        except ValueError:
            message = "HTTP error"
        return error_response(
            error.status_code,
            f"http_{error.status_code}",
            message,
            dict(error.headers) if error.headers else None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        _request: Request, _error: RequestValidationError
    ) -> JSONResponse:
        return error_response(422, "invalid_request", "Request validation failed.")

    app.include_router(router)
    app.include_router(app_auth_portal_router)
    app.include_router(app_auth_router)
    app.include_router(appearance_router)
    app.include_router(auth_router)
    app.include_router(security_router)
    app.include_router(oidc_router)
    app.include_router(apps_router)
    app.include_router(monitor_router)
    app.include_router(alerts_router)
    app.include_router(backups_router)
    app.include_router(openlist_router)
    app.include_router(tavern_sync_router)
    app.include_router(passwords_router)
    app.include_router(catalog_router)
    app.include_router(ai_router)
    app.include_router(lmstudio_router)
    app.include_router(ollama_router)
    app.include_router(comfy_router)
    app.include_router(models_router)
    app.include_router(mcp_router)
    app.include_router(mcp_gateway_router)
    app.include_router(gateway_router)
    app.include_router(observability_router)
    app.include_router(metrics_router)
    app.include_router(network_router)
    app.include_router(nodes_router)
    app.include_router(compute_router)
    return app


app = create_app()
