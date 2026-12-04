from http import HTTPStatus
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from nexus_server.db import Role

router = APIRouter(prefix="/api/v1")
NO_CACHE = {"Cache-Control": "no-store"}


class HealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["ready"]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    error = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(error.model_dump(), status_code=status, headers=headers)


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
            connection.execute(select(Role.name).limit(1)).close()
    except SQLAlchemyError:
        return error_response(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "database_unavailable",
            "The database is unavailable or requires migration.",
            NO_CACHE,
        )
    response.headers.update(NO_CACHE)
    return HealthResponse(status="ok", database="ready")
