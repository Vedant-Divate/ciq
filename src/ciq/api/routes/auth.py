"""Authentication routes (GitHub App user authorization).

Routes:
    GET  /api/auth/github/start   -> start GitHub authorization (redirect)
    GET  /api/auth/github/callback -> OAuth callback, create session
    POST /api/auth/logout         -> revoke session
    GET  /api/me                  -> current user and workspace summaries

The browser never receives a GitHub token. It only receives an opaque,
signed session cookie (HttpOnly, SameSite=Lax, Secure outside development).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ciq.api.contracts import MeResponse, UserSummary, WorkspaceSummaryResponse
from ciq.api.dependencies import (
    OAUTH_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    get_auth_service,
    get_current_session,
    get_workspace_service,
)
from ciq.api.errors import ApiError
from ciq.auth.session import get_session_store
from ciq.config import get_settings
from ciq.services.auth import AuthError, AuthService
from ciq.services.workspaces import WorkspaceError, WorkspaceService

router = APIRouter(tags=["auth"])


def _cookie_kwargs(max_age: int) -> dict[str, object]:
    settings = get_settings()
    return {
        "httponly": True,
        "secure": settings.cookie_secure,
        "samesite": "lax",
        "path": "/",
        "max_age": max_age,
    }


@router.get("/api/auth/github/start")
async def github_auth_start(
    service: AuthService = Depends(get_auth_service),  # noqa: B008
    redirect_to: str | None = Query(None, alias="redirect_to"),
) -> RedirectResponse:
    """Start GitHub App user authorization.

    Redirects the user to GitHub to authorize CIQ. A short-lived
    ``ciq_oauth`` cookie binds the callback to this browser; the optional
    ``redirect_to`` parameter is stored in the single-use state token and is
    only honoured for same-origin relative paths.
    """
    try:
        start = service.start_authorization(redirect_after_auth=redirect_to)
    except AuthError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code) from exc

    settings = get_settings()
    response = RedirectResponse(start.authorization_url, status_code=302)
    response.set_cookie(
        OAUTH_COOKIE_NAME,
        start.browser_nonce,
        **_cookie_kwargs(settings.oauth_state_ttl_seconds),
    )
    return response


@router.get("/api/auth/github/callback")
async def github_auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> RedirectResponse:
    """GitHub OAuth callback.

    Exchanges the authorization code for a user access token, creates or
    updates the CIQ user record, and establishes a server-side session.
    """
    if error or not code:
        raise ApiError(
            "GITHUB_AUTHORIZATION_FAILED",
            error_description or error or "GitHub authorization did not return a code",
            400,
        )

    settings = get_settings()
    previous_session_id = get_session_store().resolve_cookie_value(
        request.cookies.get(SESSION_COOKIE_NAME)
    )
    try:
        result = service.complete_authorization(
            code=code,
            state=state,
            browser_nonce=request.cookies.get(OAUTH_COOKIE_NAME),
            previous_session_id=previous_session_id,
        )
    except AuthError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code) from exc

    # A relative redirect would resolve against the API host (port 8000).
    # Land on the live frontend onboarding page after sign-in.
    frontend_base = (settings.frontend_url or "").rstrip("/")
    target = result.redirect_after_auth or "/onboarding"
    response = RedirectResponse(
        url=f"{frontend_base}{target}" if frontend_base else target,
        status_code=302,
    )
    response.set_cookie(
        SESSION_COOKIE_NAME,
        result.cookie_value,
        **_cookie_kwargs(settings.session_ttl_seconds),
    )
    response.delete_cookie(OAUTH_COOKIE_NAME, path="/")
    return response


@router.post("/api/auth/logout")
async def auth_logout(
    request: Request,
    service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> JSONResponse:
    """Log out the current user (invalidate the server-side session)."""

    service.logout(request.cookies.get(SESSION_COOKIE_NAME))
    response = JSONResponse(content={"detail": "logged out"})
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return response


@router.get("/api/me", response_model=MeResponse)
async def me(
    session=Depends(get_current_session),  # noqa: B008
    workspace_service: WorkspaceService = Depends(get_workspace_service),  # noqa: B008
) -> MeResponse:
    """Return the current user and the workspaces they can access."""

    try:
        workspaces = workspace_service.list_workspaces(session.user_id)
    except WorkspaceError as exc:
        raise ApiError(exc.code, str(exc), exc.status_code) from exc

    return MeResponse(
        user=UserSummary(
            user_id=session.user_id,
            github_user_id=session.github_user_id,
            github_login=session.github_login,
            avatar_url=None,
        ),
        workspaces=[
            WorkspaceSummaryResponse(
                id=workspace.id,
                installation_id=workspace.installation_id,
                account_login=workspace.account_login,
                account_type=workspace.account_type,
                status=workspace.status,
                role=workspace.role,
                repository_count=workspace.repository_count,
                monitored_repository_count=workspace.monitored_repository_count,
            )
            for workspace in workspaces
        ],
    )
