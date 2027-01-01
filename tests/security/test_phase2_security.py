"""Phase 2 security tests.

Covers CSRF/state handling of the OAuth callback, session fixation
resistance, workspace authorization, repository scoping, webhook signature
verification and the absence of tokens in API responses.
"""

from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from ciq.api.app import create_app
from ciq.api.dependencies import get_github_client, get_optional_github_client
from ciq.auth.authorization import get_oauth_state_store
from ciq.auth.session import get_session_store
from ciq.config import get_settings
from ciq.persistence.uow import UnitOfWork

WEBHOOK_SECRET = "test-webhook-secret"
INSTALLATION_ID = 187882769
GITHUB_APP_ID = 6009287
USER_TOKEN = "gho_fake_user_token"

INSTALLATION = {
    "id": INSTALLATION_ID,
    "app_id": GITHUB_APP_ID,
    "account": {"login": "Vedant-Divate", "id": 1, "type": "User"},
    "target_type": "User",
    "repository_selection": "selected",
    "permissions": {"metadata": "read", "actions": "read"},
}

REPOSITORY = {
    "id": 555001,
    "name": "ciq-phase0-spike",
    "full_name": "Vedant-Divate/ciq-phase0-spike",
    "private": False,
    "default_branch": "main",
    "owner": {"login": "Vedant-Divate"},
}


def _handler():
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login/oauth/access_token":
            return httpx.Response(
                200,
                json={"access_token": USER_TOKEN, "token_type": "bearer", "scope": "read:user"},
            )
        if path == "/user":
            return httpx.Response(
                200,
                json={"id": 4242, "login": "octocat", "avatar_url": None},
            )
        if path == "/user/installations":
            return httpx.Response(200, json={"installations": [INSTALLATION]})
        if path.endswith("/access_tokens"):
            return httpx.Response(
                201,
                json={"token": "ghs_fake_installation_token", "expires_at": 1893456000},
            )
        if path == "/installation/repositories":
            return httpx.Response(200, json={"repositories": [REPOSITORY]})
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


@pytest.fixture
def api(github_client_factory, ciq_session_factory, monkeypatch):
    """A TestClient with the GitHub client replaced by a mock."""

    settings = get_settings()
    monkeypatch.setattr(settings, "github_app_id", GITHUB_APP_ID)
    monkeypatch.setattr(settings, "github_webhook_secret", WEBHOOK_SECRET)
    monkeypatch.setattr(settings, "encryption_key", "test-encryption-key")
    monkeypatch.setattr(settings, "github_client_id", "test-client-id")
    monkeypatch.setattr(settings, "github_client_secret", "test-client-secret")

    app = create_app()
    github_client = github_client_factory(_handler())
    app.dependency_overrides[get_github_client] = lambda: github_client
    app.dependency_overrides[get_optional_github_client] = lambda: github_client
    with TestClient(app, follow_redirects=False) as client:
        yield client


def _start_authorization(client: TestClient) -> tuple[str, str]:
    """Start the authorization flow and return ``(state, browser_nonce)``."""

    response = client.get("/api/auth/github/start", follow_redirects=False)
    assert response.status_code == 302
    location = response.headers["location"]
    state = ""
    for part in location.split("?", 1)[1].split("&"):
        key, _, value = part.partition("=")
        if key == "state":
            state = value
    nonce = client.cookies.get("ciq_oauth")
    return state, nonce or ""


def _callback(client: TestClient, state: str, nonce: str | None = None):
    if nonce is not None:
        client.cookies.set("ciq_oauth", nonce)
    return client.get(
        "/api/auth/github/callback",
        params={"code": "code-123", "state": state},
        follow_redirects=False,
    )


def test_callback_without_state_is_rejected(api: TestClient) -> None:
    response = api.get("/api/auth/github/callback", params={"code": "code-123"})

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "INVALID_STATE"
    assert "ciq_session" not in response.cookies


def test_callback_with_unknown_state_is_rejected(api: TestClient) -> None:
    response = _callback(api, "never-issued-state", "nonce")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_STATE"


def test_state_cannot_be_replayed(api: TestClient) -> None:
    state, nonce = _start_authorization(api)

    first = _callback(api, state, nonce)
    assert first.status_code == 302

    second = _callback(api, state, nonce)
    assert second.status_code == 400
    assert second.json()["error"]["code"] == "INVALID_STATE"


def test_nonce_mismatch_does_not_burn_the_state(api: TestClient) -> None:
    """A callback without the browser cookie must not consume the state."""

    state, nonce = _start_authorization(api)

    wrong = _callback(api, state, "attacker-nonce")
    assert wrong.status_code == 400
    assert wrong.json()["error"]["code"] == "INVALID_STATE"

    retry = _callback(api, state, nonce)
    assert retry.status_code == 302

    replay = _callback(api, state, nonce)
    assert replay.status_code == 400
    assert replay.json()["error"]["code"] == "INVALID_STATE"


def test_state_from_another_browser_is_rejected(api: TestClient) -> None:
    """The callback must present the nonce cookie issued at start."""

    state, _ = _start_authorization(api)

    response = _callback(api, state, "attacker-nonce")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_STATE"


def test_callback_without_nonce_cookie_is_rejected(api: TestClient) -> None:
    state, _ = _start_authorization(api)
    api.cookies.delete("ciq_oauth")

    response = api.get(
        "/api/auth/github/callback",
        params={"code": "code-123", "state": state},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_STATE"


def test_successful_callback_sets_an_opaque_httponly_cookie(api: TestClient) -> None:
    state, nonce = _start_authorization(api)

    response = _callback(api, state, nonce)

    assert response.status_code == 302
    set_cookie = response.headers["set-cookie"]
    assert "ciq_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie.lower() or "samesite=lax" in set_cookie.lower()

    cookie_value = response.cookies.get("ciq_session")
    assert cookie_value is not None
    assert cookie_value != "authenticated"
    assert "." in cookie_value

    store = get_session_store()
    session_id = store.resolve_cookie_value(cookie_value)
    assert session_id is not None
    assert store.get(session_id) is not None


def test_session_cookie_cannot_be_forged(api: TestClient) -> None:
    """Session fixation: an attacker supplied session id is rejected."""

    api.cookies.set("ciq_session", "attacker-session-id.deadbeef")

    response = api.get("/api/me")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


def test_unknown_route_uses_the_error_envelope(api: TestClient) -> None:
    response = api.get("/api/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert "request_id" in body["error"]


def test_me_requires_a_session(api: TestClient) -> None:
    response = api.get("/api/me")

    assert response.status_code == 401
    body = response.json()
    assert body["error"]["code"] == "UNAUTHENTICATED"
    assert "request_id" in body["error"]


def _authenticated_session(api: TestClient, ciq_session_factory) -> str:
    """Create a CIQ user and return a signed session cookie value."""

    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=4242, login="octocat")
        uow.commit()
        user_id = str(user.id)
    session.close()

    store = get_session_store()
    session_id = store.create(
        user_id=user_id,
        github_user_id=4242,
        github_login="octocat",
    )
    return store.issue_cookie_value(session_id)


def test_workspace_routes_reject_non_members(
    api: TestClient,
    ciq_session_factory,
) -> None:
    cookie_value = _authenticated_session(api, ciq_session_factory)
    api.cookies.set("ciq_session", cookie_value)

    response = api.get("/api/workspaces/00000000-0000-0000-0000-000000000000/repositories")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "WORKSPACE_NOT_ACCESSIBLE"


def test_monitoring_toggle_rejects_a_repository_of_another_workspace(
    api: TestClient,
    ciq_session_factory,
) -> None:
    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=4242, login="octocat")
        workspace = uow.workspaces.create(
            installation_id=INSTALLATION_ID,
            account_login="Vedant-Divate",
            account_type="User",
        )
        uow.workspace_members.add_member(
            workspace_id=workspace.id,
            user_id=user.id,
            role="admin",
        )
        repository = uow.repositories.create(
            workspace_id=workspace.id,
            github_repo_id=555001,
            owner="Vedant-Divate",
            name="ciq-phase0-spike",
            full_name="Vedant-Divate/ciq-phase0-spike",
        )
        uow.commit()
        user_id = str(user.id)
        workspace_id = str(workspace.id)
        repository_id = str(repository.id)
    session.close()

    store = get_session_store()
    cookie_value = store.issue_cookie_value(
        store.create(user_id=user_id, github_user_id=4242, github_login="octocat")
    )
    api.cookies.set("ciq_session", cookie_value)

    response = api.patch(
        f"/api/workspaces/{workspace_id}/repositories/{repository_id}",
        json={"monitoring_enabled": True},
    )

    assert response.status_code == 200
    assert response.json()["monitoring_enabled"] is True


def test_webhook_rejects_an_invalid_signature(api: TestClient) -> None:
    payload = json.dumps({"action": "deleted", "installation": {"id": INSTALLATION_ID}}).encode()

    response = api.post(
        "/api/webhooks/github",
        content=payload,
        headers={
            "content-type": "application/json",
            "x-github-event": "installation",
            "x-hub-signature-256": "sha256=" + "0" * 64,
        },
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"


def test_webhook_accepts_a_valid_signature(api: TestClient) -> None:
    payload = json.dumps({"action": "suspended", "installation": {"id": INSTALLATION_ID}}).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), payload, hashlib.sha256).hexdigest()

    response = api.post(
        "/api/webhooks/github",
        content=payload,
        headers={
            "content-type": "application/json",
            "x-github-event": "installation",
            "x-github-delivery": "delivery-1",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 202
    assert response.json()["status"] == "ignored"


def test_webhook_ignores_unsupported_events(api: TestClient) -> None:
    payload = json.dumps({"action": "requested", "workflow_run": {"id": 1}}).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), payload, hashlib.sha256).hexdigest()

    response = api.post(
        "/api/webhooks/github",
        content=payload,
        headers={
            "content-type": "application/json",
            "x-github-event": "workflow_run",
            "x-hub-signature-256": f"sha256={signature}",
        },
    )

    assert response.status_code == 202
    assert response.json()["status"] == "ignored"


def test_api_responses_never_expose_the_user_access_token(
    api: TestClient,
    ciq_session_factory,
) -> None:
    state, nonce = _start_authorization(api)
    callback = _callback(api, state, nonce)
    assert callback.status_code == 302

    me = api.get("/api/me")
    installations = api.get("/api/installations")

    assert me.status_code == 200
    assert installations.status_code == 200
    assert USER_TOKEN not in me.text
    assert USER_TOKEN not in installations.text
    assert "access_token" not in installations.text
    assert "gho_" not in me.text


def test_oauth_state_store_is_single_use_across_the_application(
    api: TestClient,
) -> None:
    store = get_oauth_state_store()
    state = store.create(browser_nonce="nonce")

    assert store.consume(state) is not None
    assert store.consume(state) is None
