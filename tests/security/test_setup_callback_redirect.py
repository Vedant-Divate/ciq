"""The setup callback must redirect to the frontend, not the API origin."""

from __future__ import annotations

from uuid import UUID

from fastapi.testclient import TestClient

from ciq.api.app import create_app
from ciq.api.dependencies import (
    get_auth_service,
    get_current_session,
    get_workspace_service,
)
from ciq.auth.session import SessionData
from ciq.config import get_settings
from ciq.services.auth import AuthorizationResult


class _FakeAuthService:
    def load_user_access_token(self, user_id: str) -> str:
        return "server-side-token"


class _FakeWorkspaceService:
    def initialize_from_setup(self, **kwargs) -> None:
        return None


class _FakeCompletionAuthService:
    def complete_authorization(self, **kwargs) -> AuthorizationResult:
        return AuthorizationResult(
            session_id="session",
            cookie_value="signed-cookie",
            session=SessionData(
                user_id=str(UUID(int=1)),
                github_user_id=1,
                github_login="octocat",
                created_at=0.0,
                last_accessed=0.0,
            ),
            user_id=str(UUID(int=1)),
            github_login="octocat",
            redirect_after_auth=None,
        )


def test_setup_callback_redirects_to_frontend_onboarding(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "frontend_url", "http://127.0.0.1:3000")
    app = create_app()
    app.dependency_overrides[get_current_session] = lambda: SessionData(
        user_id=str(UUID(int=1)),
        github_user_id=1,
        github_login="octocat",
        created_at=0.0,
        last_accessed=0.0,
    )
    app.dependency_overrides[get_auth_service] = lambda: _FakeAuthService()
    app.dependency_overrides[get_workspace_service] = lambda: _FakeWorkspaceService()

    with TestClient(app, follow_redirects=False) as client:
        response = client.get(
            "/api/installations/setup/callback", params={"installation_id": 187882769}
        )

    assert response.status_code == 302
    assert response.headers["location"] == ("http://127.0.0.1:3000/onboarding?setup=complete")


def test_oauth_callback_redirects_to_frontend_onboarding(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "frontend_url", "http://127.0.0.1:3000")
    app = create_app()
    app.dependency_overrides[get_auth_service] = lambda: _FakeCompletionAuthService()

    with TestClient(app, follow_redirects=False) as client:
        response = client.get(
            "/api/auth/github/callback", params={"code": "code", "state": "state"}
        )

    assert response.status_code == 302
    assert response.headers["location"] == "http://127.0.0.1:3000/onboarding"
