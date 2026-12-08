"""Workspace, installation and repository routes.

Thin HTTP layer: every route validates its input, resolves the session and
the workspace membership on the server, calls the application service and
shapes the response. No route performs ad hoc SQL and no route trusts an
identifier supplied by the browser without verifying it against GitHub.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from ciq.api.contracts import (
    ConnectInstallationResponse,
    DisconnectResponse,
    InstallationListResponse,
    InstallationResponse,
    MonitoringUpdateRequest,
    PermissionManifestResponse,
    PermissionScope,
    RepositoryListResponse,
    RepositoryResponse,
    WorkspaceListResponse,
    WorkspaceSummaryResponse,
)
from ciq.api.dependencies import (
    WorkspaceAccess,
    get_auth_service,
    get_current_session,
    get_workspace_service,
    require_workspace_admin,
    require_workspace_member,
)
from ciq.api.errors import ApiError
from ciq.auth.session import SessionData
from ciq.config import get_settings
from ciq.integrations.github.permissions import READ_ONLY_GUARANTEES, permission_manifest
from ciq.services.auth import AuthError, AuthService
from ciq.services.workspaces import WorkspaceError, WorkspaceService

router = APIRouter(tags=["workspaces"])

SETUP_COOKIE_NAME = "ciq_setup"


def _workspace_response(workspace) -> WorkspaceSummaryResponse:
    return WorkspaceSummaryResponse(
        id=workspace.id,
        installation_id=workspace.installation_id,
        account_login=workspace.account_login,
        account_type=workspace.account_type,
        status=workspace.status,
        role=workspace.role,
        repository_count=workspace.repository_count,
        monitored_repository_count=workspace.monitored_repository_count,
    )


def _repository_response(repo) -> RepositoryResponse:
    return RepositoryResponse(
        id=repo.id,
        github_repo_id=repo.github_repo_id,
        owner=repo.owner,
        name=repo.name,
        full_name=repo.full_name,
        default_branch=repo.default_branch,
        private=repo.private,
        monitoring_enabled=repo.monitoring_enabled,
        last_seen_at=repo.last_seen_at,
    )


def _access_token(auth_service: AuthService, session: SessionData) -> str:
    try:
        token = auth_service.load_user_access_token(session.user_id)
    except AuthError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    if not token:
        raise ApiError(
            "NEEDS_REAUTH",
            "GitHub authorization expired; sign in again",
            401,
        )
    return token


@router.get("/api/permissions", response_model=PermissionManifestResponse)
async def permissions() -> PermissionManifestResponse:
    """Return the exact read scopes CIQ requests, and its read-only promises."""

    settings = get_settings()
    return PermissionManifestResponse(
        app_slug=settings.github_app_slug,
        scopes=[PermissionScope(**item) for item in permission_manifest()],
        guarantees=list(READ_ONLY_GUARANTEES),
    )


@router.get("/api/installations", response_model=InstallationListResponse)
async def list_installations(
    session: SessionData = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> InstallationListResponse:
    """List the GitHub App installations the signed-in user can administer."""

    access_token = _access_token(auth_service, session)
    try:
        installations = workspace_service.list_installations(access_token)
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc

    return InstallationListResponse(
        installations=[
            InstallationResponse(
                installation_id=installation.installation_id,
                account_login=installation.account_login,
                account_type=installation.account_type,
                target_type=installation.target_type,
                app_id=installation.app_id,
                repository_selection=installation.repository_selection,
                permissions=installation.permissions,
                suspended=installation.suspended,
            )
            for installation in installations
        ]
    )


@router.get("/api/installations/setup/start")
async def start_installation_setup(
    session: SessionData = Depends(get_current_session),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> RedirectResponse:
    """Start the GitHub installation flow with a browser-bound setup state."""

    settings = get_settings()
    try:
        _, nonce, installation_url = workspace_service.start_installation_setup(
            user_id=session.user_id
        )
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc

    response = RedirectResponse(installation_url, status_code=302)
    response.set_cookie(
        SETUP_COOKIE_NAME,
        nonce,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        max_age=settings.oauth_state_ttl_seconds,
    )
    return response


@router.get("/api/installations/setup/callback")
async def installation_setup_callback(
    request: Request,
    installation_id: int,
    state: str | None = None,
    setup_action: str | None = None,
    session: SessionData = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> RedirectResponse:
    """Initialize a workspace only with setup proof and admin authority.

    ``installation_id`` is untrusted; it is verified through the user's GitHub
    account, the App installation record, the required permissions and
    repository-level administrator rights.
    """

    settings = get_settings()
    access_token = _access_token(auth_service, session)
    try:
        workspace_service.initialize_from_setup(
            user_id=session.user_id,
            github_user_id=session.github_user_id,
            access_token=access_token,
            installation_id=installation_id,
            browser_nonce=request.cookies.get(SETUP_COOKIE_NAME),
            state=state,
        )
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc

    # A relative redirect would resolve against the API host (port 8000),
    # not the frontend dev server. Use the configured frontend origin so the
    # browser lands on the live onboarding page that reloads /api/me.
    frontend_url = (settings.frontend_url or "/onboarding").rstrip("/")
    response = RedirectResponse(f"{frontend_url}/onboarding?setup=complete", status_code=302)
    response.delete_cookie(SETUP_COOKIE_NAME, path="/")
    return response


@router.post(
    "/api/installations/{installation_id}/connect",
    response_model=ConnectInstallationResponse,
)
async def connect_installation(
    installation_id: int,
    session: SessionData = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> ConnectInstallationResponse:
    """Verify an installation and map it to a CIQ workspace.

    The installation id in the path is untrusted: the service verifies it
    against ``GET /user/installations`` for the signed-in user before any
    workspace or repository row is written.
    """

    access_token = _access_token(auth_service, session)
    try:
        workspace = workspace_service.connect_installation(
            user_id=session.user_id,
            access_token=access_token,
            installation_id=installation_id,
        )
        repositories = workspace_service.list_repositories(workspace.id)
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc

    return ConnectInstallationResponse(
        workspace=_workspace_response(workspace),
        repositories=[_repository_response(repo) for repo in repositories],
    )


@router.get("/api/workspaces", response_model=WorkspaceListResponse)
async def list_workspaces(
    session: SessionData = Depends(get_current_session),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> WorkspaceListResponse:
    """List the workspaces the signed-in user can access."""

    try:
        workspaces = workspace_service.list_workspaces(session.user_id)
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    return WorkspaceListResponse(
        workspaces=[_workspace_response(workspace) for workspace in workspaces]
    )


@router.get("/api/workspaces/{workspace_id}", response_model=WorkspaceSummaryResponse)
async def get_workspace(
    access: WorkspaceAccess = Depends(require_workspace_member),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> WorkspaceSummaryResponse:
    """Return one workspace the signed-in user is a member of."""

    try:
        workspace = workspace_service.get_workspace_summary(
            str(access.workspace_id),
            user_id=str(access.user_id),
        )
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    return _workspace_response(workspace)


@router.get(
    "/api/workspaces/{workspace_id}/repositories",
    response_model=RepositoryListResponse,
)
async def list_repositories(
    access: WorkspaceAccess = Depends(require_workspace_member),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> RepositoryListResponse:
    """List the repositories installed in a workspace."""

    try:
        repositories = workspace_service.list_repositories(str(access.workspace_id))
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    return RepositoryListResponse(
        repositories=[_repository_response(repo) for repo in repositories]
    )


@router.patch(
    "/api/workspaces/{workspace_id}/repositories/{repository_id}",
    response_model=RepositoryResponse,
)
async def update_repository_monitoring(
    workspace_id: UUID,
    repository_id: UUID,
    payload: MonitoringUpdateRequest,
    access: WorkspaceAccess = Depends(require_workspace_member),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> RepositoryResponse:
    """Enable or disable monitoring for one repository of a workspace."""

    try:
        repo = workspace_service.set_monitoring(
            workspace_id=str(access.workspace_id),
            repository_id=str(repository_id),
            monitoring_enabled=payload.monitoring_enabled,
        )
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    return _repository_response(repo)


@router.post("/api/workspaces/{workspace_id}/sync", response_model=RepositoryListResponse)
async def sync_repositories(
    access: WorkspaceAccess = Depends(require_workspace_admin),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> RepositoryListResponse:
    """Re-synchronise the repositories of a workspace from GitHub."""

    try:
        repositories = workspace_service.sync_repositories(str(access.workspace_id))
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    return RepositoryListResponse(
        repositories=[_repository_response(repo) for repo in repositories]
    )


@router.post(
    "/api/workspaces/{workspace_id}/disconnect",
    response_model=DisconnectResponse,
)
async def disconnect_workspace(
    access: WorkspaceAccess = Depends(require_workspace_admin),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> DisconnectResponse:
    """Disconnect the signed-in user from a workspace.

    This revokes the CIQ-side access only. Uninstalling the GitHub App stays
    a GitHub-side action and is handled by the installation webhook.
    """

    try:
        workspace_service.disconnect(
            workspace_id=str(access.workspace_id),
            user_id=str(access.user_id),
        )
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code, exc.details) from exc
    return DisconnectResponse(workspace_id=str(access.workspace_id), disconnected=True)
