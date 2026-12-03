"""API error contract.

All API errors use the envelope defined in PROJECT.md Section 7.7::

    {
      "error": {
        "code": "REPOSITORY_NOT_ACCESSIBLE",
        "message": "...",
        "request_id": "req_...",
        "details": {}
      }
    }

Error messages never contain tokens, secrets or raw upstream payloads.
"""

from __future__ import annotations

import secrets
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException


class ErrorBody(BaseModel):
    code: str = Field(description="Stable machine-readable error code.")
    message: str = Field(description="Human-readable, secret-free description.")
    request_id: str = Field(description="Correlation id of the failed request.")
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody


class ApiError(Exception):
    """An API error with a stable code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def request_id(request: Request) -> str:
    """Return the correlation id of the current request."""

    value = getattr(request.state, "request_id", None)
    if not value:
        value = f"req_{secrets.token_urlsafe(12)}"
        request.state.request_id = value
    return str(value)


def error_payload(
    request: Request,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id(request),
            "details": details or {},
        }
    }


def register_error_handlers(app: FastAPI) -> None:
    """Register the CIQ error envelope handlers on an application."""

    @app.exception_handler(ApiError)
    async def _handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(
                request,
                code=exc.code,
                message=exc.message,
                details=exc.details,
            ),
            headers={"X-Request-ID": request_id(request)},
        )

    # FastAPI's HTTPException is a subclass of Starlette's. Registering the
    # base class also catches the 404 raised for an unmatched route, which
    # otherwise falls back to FastAPI's default {"detail": "Not Found"}.
    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
        code = "NOT_FOUND" if exc.status_code == 404 else "REQUEST_FAILED"
        if exc.status_code == 401:
            code = "UNAUTHENTICATED"
        elif exc.status_code == 403:
            code = "FORBIDDEN"
        elif exc.status_code == 422:
            code = "VALIDATION_ERROR"
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(request, code=code, message=detail),
            headers={"X-Request-ID": request_id(request)},
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_payload(
                request,
                code="VALIDATION_ERROR",
                message="Request validation failed",
                details={"errors": _safe_validation_details(exc)},
            ),
            headers={"X-Request-ID": request_id(request)},
        )


def _safe_validation_details(exc: RequestValidationError) -> list[dict[str, Any]]:
    """Return validation problems without echoing submitted values."""

    details: list[dict[str, Any]] = []
    for problem in exc.errors():
        details.append(
            {
                "location": [str(part) for part in problem.get("loc", [])],
                "message": str(problem.get("msg", "invalid value")),
                "type": str(problem.get("type", "value_error")),
            }
        )
    return details
