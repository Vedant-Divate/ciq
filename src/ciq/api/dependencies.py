"""FastAPI dependencies for authentication and workspace authorization.

Authorization is enforced on the server: every workspace route resolves the
session cookie to a CIQ user and then checks the workspace membership before
any repository data is read. The frontend never decides what a user may see.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

from fastapi import Depends, Request

from ciq.api.errors import ApiError
from ciq.auth.session import SessionData, get_session_store
from ciq.config import get_settings
from ciq.integrations.github.client import GitHubClient
from ciq.persistence.uow import unit_of_work
from ciq.services.auth import AuthService
from ciq.services.webhook_ingestion import WebhookIngestionService
from ciq.services.workspaces import ROLE_ADMIN, WorkspaceService
from ciq.workers.queue import RedisWorkflowRunDispatcher

SESSION_COOKIE_NAME = "ciq_session"
OAUTH_COOKIE_NAME = "ciq_oauth"


@dataclass(frozen=True)
class WorkspaceAccess:
    """Resolved access rights of the current user for one workspace."""

    workspace_id: UUID
    user_id: UUID
    role: str


@lru_cache(maxsize=1)
def get_github_client() -> GitHubClient:
    """Build the GitHub client from the environment configuration."""

    client = _build_github_client()
    if client is None:
        raise ApiError(
            "GITHUB_NOT_CONFIGURED",
            "GitHub App is not configured on this server",
            500,
        )
    return client


def get_optional_github_client() -> GitHubClient | None:
    """Return the GitHub client, or ``None`` when the App is not configured.

    Endpoints that only read CIQ's own database (for example ``/api/me``)
    must keep working on a server where no GitHub App is configured.
    """

    return _build_github_client()


def _build_github_client() -> GitHubClient | None:
    settings = get_settings()
    app_id = settings.github_app_id
    private_key_path = settings.github_private_key_path
    if app_id is None or not private_key_path:
        return None
    try:
        with open(private_key_path, "rb") as handle:
            private_key_pem = handle.read()
    except OSError:
        return None

    return GitHubClient(
        app_id=app_id,
        private_key_pem=private_key_pem,
        client_id=settings.github_client_id,
        client_secret=settings.github_client_secret,
    )


def get_auth_service(
    github_client: GitHubClient = Depends(get_github_client),  # noqa: B008
) -> AuthService:
    return AuthService(github_client=github_client)


def get_workspace_service(
    github_client: GitHubClient | None = Depends(get_optional_github_client),  # noqa: B008
) -> WorkspaceService:
    return WorkspaceService(github_client=github_client)


def get_workflow_ingestion_service(
    request: Request,
) -> Iterator[WebhookIngestionService]:
    """Build the webhook ingestion service with the Redis/RQ dispatcher.

    When the FastAPI application owns a shared counter instance (installed on
    ``app.state`` by the application lifespan), that exact instance is injected
    so the API does not create an unmanaged Redis client on every request and
    dependency teardown leaves the shared counter open for the app lifespan.
    Otherwise (for example in test contexts without lifespan), the service
    creates and owns its own counter instance, which is closed in ``finally``
    when the request finishes.
    """

    app_counters = getattr(request.app.state, "ingestion_counters", None)
    service = WebhookIngestionService(
        dispatcher=RedisWorkflowRunDispatcher(),
        counters=app_counters,
    )
    try:
        yield service
    finally:
        service.close()


def get_current_session(request: Request) -> SessionData:
    """Resolve the session cookie to a server-side session."""

    cookie_value = request.cookies.get(SESSION_COOKIE_NAME)
    store = get_session_store()
    session_id = store.resolve_cookie_value(cookie_value)
    session = store.get(session_id) if session_id else None
    if session is None:
        raise ApiError(
            "UNAUTHENTICATED",
            "Sign in with GitHub to continue",
            401,
        )
    return session


def require_workspace_member(
    workspace_id: UUID,
    session: SessionData = Depends(get_current_session),  # noqa: B008
) -> WorkspaceAccess:
    """Ensure the current user is an active member of the workspace."""

    try:
        user_id = UUID(session.user_id)
    except ValueError as exc:  # pragma: no cover - defensive
        raise ApiError("UNAUTHENTICATED", "Invalid session", 401) from exc

    with unit_of_work() as uow:
        member = uow.workspace_members.find_by_user_and_workspace(workspace_id, user_id)
        if member is None or member.revoked_at is not None:
            # 404 instead of 403 so workspace ids cannot be enumerated.
            raise ApiError(
                "WORKSPACE_NOT_ACCESSIBLE",
                "Workspace not found",
                404,
            )
        role = member.role
    return WorkspaceAccess(workspace_id=workspace_id, user_id=user_id, role=role)


def require_workspace_admin(
    access: WorkspaceAccess = Depends(require_workspace_member),  # noqa: B008
) -> WorkspaceAccess:
    """Ensure the current user administers the workspace."""

    if access.role != ROLE_ADMIN:
        raise ApiError(
            "FORBIDDEN",
            "This action requires workspace administrator rights",
            403,
        )
    return access
