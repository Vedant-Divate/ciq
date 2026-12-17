"""FastAPI application with liveness and readiness endpoints.

Responses contain only static status information. Connection errors are
reduced to safe status strings so no host, credential or driver detail leaks.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ciq import __version__
from ciq.api.errors import register_error_handlers
from ciq.api.routes import auth, webhooks, workspaces
from ciq.config import get_settings
from ciq.persistence.database import database_available
from ciq.services.observability import IngestionCounters
from ciq.workers.queue import queue_available

HealthStatus = Literal["ok"]
ComponentStatus = Literal["ok", "unavailable"]
ReadyStatus = Literal["ready", "not_ready"]


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application lifespan.

    The API owns a shared ``IngestionCounters`` Redis client used by webhook
    request dependencies. It is created at startup and closed on shutdown,
    including exceptional shutdown paths. Externally supplied counter clients
    are never closed by the application.
    """

    app.state.ingestion_counters = IngestionCounters()
    try:
        yield
    finally:
        app.state.ingestion_counters.close()


class HealthResponse(BaseModel):
    status: HealthStatus
    app: str
    version: str


class ReadyResponse(BaseModel):
    status: ReadyStatus
    database: ComponentStatus
    queue: ComponentStatus


def create_app(
    *,
    database_check: Callable[[], bool] = database_available,
    queue_check: Callable[[], bool] = queue_available,
) -> FastAPI:
    """Build the application, allowing checks to be replaced in tests."""

    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=_lifespan,
    )

    register_error_handlers(app)

    origins = [origin.strip() for origin in settings.allowed_origins.split(",") if origin.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Accept", "Content-Type"],
        )

    app.include_router(auth.router)
    app.include_router(workspaces.router)
    app.include_router(webhooks.router)

    @app.get("/api/health", response_model=HealthResponse, tags=["ops"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok", app=settings.app_name, version=__version__)

    @app.get("/api/ready", response_model=ReadyResponse, tags=["ops"])
    def ready(response: Response) -> ReadyResponse:
        database: ComponentStatus = "ok" if _safe(database_check) else "unavailable"
        queue: ComponentStatus = "ok" if _safe(queue_check) else "unavailable"
        is_ready = database == "ok" and queue == "ok"
        if not is_ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadyResponse(
            status="ready" if is_ready else "not_ready",
            database=database,
            queue=queue,
        )

    return app


def _safe(check: Callable[[], bool]) -> bool:
    """Run a readiness probe without propagating exceptions."""

    try:
        return check()
    except Exception:
        return False


app = create_app()
