"""Authentication routes (GitHub App user authorization).

Routes:
    GET  /api/auth/github/start   -> start GitHub authorization (redirect)
    GET  /api/auth/github/callback -> OAuth callback, create session
    GET  /api/auth/me             -> current authenticated user
    POST /api/auth/logout         -> revoke session
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ciq.config import get_settings
from ciq.integrations.github.client import GitHubClient
from ciq.services.auth import AuthError, AuthService

router = APIRouter(prefix="/api/auth")


def _get_github_client() -> GitHubClient:
    settings = get_settings()
    app_id = settings.github_app_id
    private_key_path = settings.github_private_key_path
    if app_id is None or not private_key_path:
        raise HTTPException(status_code=500, detail="GitHub App not configured")

    try:
        with open(private_key_path, "rb") as f:
            private_key_pem = f.read()
    except OSError as exc:
        raise HTTPException(
            status_code=500, detail=f"GitHub App private key not readable: {exc}"
        ) from exc

    return GitHubClient(
        app_id=app_id,
        private_key_pem=private_key_pem,
        client_id=settings.github_client_id,
        client_secret=settings.github_client_secret,
    )


def _get_auth_service(
    github_client: GitHubClient = Depends(_get_github_client),  # noqa: B008
) -> AuthService:
    from ciq.auth.authorization import get_oauth_state_store
    from ciq.auth.session import get_session_store
    from ciq.services.auth import AuthService

    return AuthService(
        github_client=github_client,
        session_store=get_session_store(),
        oauth_state_store=get_oauth_state_store(),
    )


def _get_session_id(request: Request) -> str | None:
    return request.cookies.get("ciq_session")


@router.get("/auth/github/start")
async def github_auth_start(
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
    redirect_to: str | None = Query(None, alias="redirect_to"),
) -> RedirectResponse:
    """Start GitHub App user authorization.

    Redirects the user to GitHub to authorize CIQ. The optional ``redirect_to``
    query parameter is stored in the single-use state token and used after
    authorization to redirect the user back after successful authorization.
    """
    try:
        url = service.start_authorization(redirect_after_auth=redirect_to)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return RedirectResponse(url)


@router.get("/auth/github/callback")
async def github_auth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> RedirectResponse:
    """GitHub OAuth callback.

    Exchanges the authorization code for a user access token, creates or
    updates the CIQ user record, and establishes a server-side session.
    """
    if error or not code:
        raise HTTPException(
            status_code=400,
            detail=f"GitHub authorization failed: {error_description or error or 'missing code'}",
        )

    try:
        service.complete_authorization(code, state)
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    response = RedirectResponse(url="/app", status_code=302)
    response.set_cookie(
        "ciq_session",
        "authenticated",  # opaque session marker; validated via /api/auth/me
        httponly=True,
        secure=False,  # set True behind HTTPS in production
        samesite="lax",
        path="/",
        max_age=86400,
    )
    return response


@router.get("/auth/me")
async def auth_me(
    request: Request,
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> dict:
    """Return the currently authenticated user (from session cookie)."""
    session_id = request.cookies.get("ciq_session")
    if not session_id:
        raise HTTPException(status_code=401, detail="not authenticated")
    session_data = service.get_current_user(session_id)
    if session_data is None:
        raise HTTPException(status_code=401, detail="session expired or invalid")
    return {
        "user_id": session_data.user_id,
        "github_user_id": session_data.github_user_id,
        "github_login": session_data.github_login,
    }


@router.post("/auth/logout")
async def auth_logout(
    request: Request,
    service: AuthService = Depends(_get_auth_service),  # noqa: B008
) -> dict:
    """Log out the current user (invalidate session)."""
    session_id = request.cookies.get("ciq_session")
    if session_id:
        service.logout(session_id)
    response = JSONResponse(content={"detail": "logged out"})
    response.delete_cookie("ciq_session", path="/")
    return response
