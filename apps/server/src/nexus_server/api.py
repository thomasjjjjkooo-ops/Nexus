from http import HTTPStatus
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from nexus_server.db import (
    AiModel,
    AlertChannel,
    AppAuthApp,
    AppAuthSession,
    Application,
    ApplicationPassword,
    BackupRecord,
    BackupSchedule,
    ComfyRun,
    ComputeJob,
    CustomCatalogTemplate,
    DeploymentOperation,
    GpuDevice,
    LoginSessionMeta,
    McpClient,
    McpServer,
    MetricSample,
    ModelAsset,
    NetworkConfiguration,
    OidcAccount,
    OidcTransaction,
    OllamaInstance,
    OpenListInstance,
    RemoteNode,
    ServiceHeartbeat,
    UiAppearance,
    User,
    UserMfa,
)
from nexus_server.problem import NO_CACHE, ErrorResponse, error_response

router = APIRouter(prefix="/api/v1")


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["ready"]


@router.get(
    "/health",
    operation_id="getHealth",
    response_model=HealthResponse,
    responses={
        200: {"headers": {"Cache-Control": {"schema": {"type": "string"}}}},
        503: {
            "model": ErrorResponse,
            "description": "Database unavailable or not initialized",
        },
    },
)
def health(request: Request, response: Response) -> HealthResponse | JSONResponse:
    try:
        with request.app.state.engine.connect() as connection:
            connection.execute(select(User.disabled).limit(1)).close()
            connection.execute(select(Application.id).limit(1)).close()
            connection.execute(select(ServiceHeartbeat.id).limit(1)).close()
            connection.execute(select(ApplicationPassword.id).limit(1)).close()
            connection.execute(select(DeploymentOperation.id).limit(1)).close()
            connection.execute(select(AiModel.id).limit(1)).close()
            connection.execute(select(ComfyRun.id).limit(1)).close()
            connection.execute(select(NetworkConfiguration.id).limit(1)).close()
            connection.execute(select(RemoteNode.id).limit(1)).close()
            connection.execute(select(ComputeJob.owner_id).limit(1)).close()
            connection.execute(select(GpuDevice.identity).limit(1)).close()
            connection.execute(select(OidcAccount.user_id).limit(1)).close()
            connection.execute(select(OidcTransaction.state_hash).limit(1)).close()
            connection.execute(select(UiAppearance.id).limit(1)).close()
            connection.execute(select(AlertChannel.id).limit(1)).close()
            connection.execute(select(OllamaInstance.id).limit(1)).close()
            connection.execute(select(BackupSchedule.id).limit(1)).close()
            connection.execute(select(BackupRecord.id).limit(1)).close()
            connection.execute(select(ModelAsset.id).limit(1)).close()
            connection.execute(select(McpServer.id).limit(1)).close()
            connection.execute(select(McpClient.id).limit(1)).close()
            connection.execute(select(MetricSample.id).limit(1)).close()
            connection.execute(select(CustomCatalogTemplate.id).limit(1)).close()
            connection.execute(select(UserMfa.user_id).limit(1)).close()
            connection.execute(select(LoginSessionMeta.token_hash).limit(1)).close()
            connection.execute(select(AppAuthApp.id).limit(1)).close()
            connection.execute(select(AppAuthSession.token_hash).limit(1)).close()
            connection.execute(select(OpenListInstance.id).limit(1)).close()
    except SQLAlchemyError:
        return error_response(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "database_unavailable",
            "The database is unavailable or requires migration.",
            NO_CACHE,
        )
    response.headers.update(NO_CACHE)
    return HealthResponse(status="ok", database="ready")
