from http import HTTPStatus
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from nexus_server.db import (
    AiModel,
    Application,
    ComfyRun,
    ComputeJob,
    DeploymentOperation,
    GpuDevice,
    NetworkConfiguration,
    RemoteNode,
    User,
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
            connection.execute(select(User.id).limit(1)).close()
            connection.execute(select(Application.id).limit(1)).close()
            connection.execute(select(DeploymentOperation.id).limit(1)).close()
            connection.execute(select(AiModel.id).limit(1)).close()
            connection.execute(select(ComfyRun.id).limit(1)).close()
            connection.execute(select(NetworkConfiguration.id).limit(1)).close()
            connection.execute(select(RemoteNode.id).limit(1)).close()
            connection.execute(select(ComputeJob.id).limit(1)).close()
            connection.execute(select(GpuDevice.identity).limit(1)).close()
    except SQLAlchemyError:
        return error_response(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "database_unavailable",
            "The database is unavailable or requires migration.",
            NO_CACHE,
        )
    response.headers.update(NO_CACHE)
    return HealthResponse(status="ok", database="ready")
