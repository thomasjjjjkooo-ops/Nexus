from fastapi.responses import JSONResponse
from pydantic import BaseModel

NO_CACHE = {"Cache-Control": "no-store"}


class ApiProblem(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ):
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or ({"Retry-After": "60"} if status == 429 else None)
        super().__init__(message)


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    error = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(
        error.model_dump(), status_code=status, headers=NO_CACHE | (headers or {})
    )
