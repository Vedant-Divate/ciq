"""Strict OAuth expiry metadata validation and transient rate-limit handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest

from ciq.auth.encryption import encrypt
from ciq.integrations.github.client import (
    GitHubClientError,
    GitHubRateLimited,
    validate_token_expiries,
)
from ciq.persistence.uow import UnitOfWork
from ciq.services.auth import AuthError, AuthService

ACCESS = "ghu_existing_access"
REFRESH = "ghr_existing_refresh"


def _oauth_handler(status: int = 200, payload: dict | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login/oauth/access_token":
            return httpx.Response(status, json=payload or {})
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


def _create_expiring_user(session):
    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=4242, login="octocat")
        token = uow.user_tokens.upsert(
            user_id=user.id,
            provider="github",
            access_token_encrypted=encrypt(ACCESS),
            refresh_token_encrypted=encrypt(REFRESH),
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            refresh_token_expires_at=datetime.now(UTC) + timedelta(days=30),
            scopes="read:user",
            key_version="v1",
        )
        uow.commit()
        return str(user.id), token.id


@pytest.mark.parametrize(
    "payload,valid",
    [
        (
            {
                "access_token": "ghu_new",
                "refresh_token": "ghr_new",
                "expires_in": 28800,
                "refresh_token_expires_in": 15897600,
            },
            True,
        ),
        ({"access_token": "ghu_new", "refresh_token": "ghr_new"}, False),
        (
            {
                "access_token": "ghu_new",
                "refresh_token": "ghr_new",
                "expires_in": 28800,
            },
            False,
        ),
        (
            {
                "access_token": "ghu_new",
                "refresh_token": "ghr_new",
                "refresh_token_expires_in": 15897600,
            },
            False,
        ),
        (
            {
                "access_token": "ghu_legacy",
            },
            True,
        ),
    ],
)
def test_expiry_validation_accepts_only_complete_pairs(payload: dict, valid: bool) -> None:
    if valid:
        validate_token_expiries(payload, require=False)
    else:
        with pytest.raises(GitHubClientError, match=r"invalid|missing"):
            validate_token_expiries(payload, require=False)


@pytest.mark.parametrize(
    "override",
    [
        {"expires_in": None},
        {"expires_in": 0},
        {"expires_in": -1},
        {"expires_in": True},
        {"expires_in": "not-a-number"},
        {"refresh_token_expires_in": None},
        {"refresh_token_expires_in": 0},
        {"refresh_token_expires_in": -5},
        {"refresh_token_expires_in": False},
        {"refresh_token_expires_in": "soon"},
    ],
)
def test_malformed_refresh_expiry_is_rejected(github_client_factory, override) -> None:
    payload = {
        "access_token": "ghu_new",
        "refresh_token": "ghr_new",
        "expires_in": 28800,
        "refresh_token_expires_in": 15897600,
        **override,
    }
    client = github_client_factory(_oauth_handler(payload=payload))

    with pytest.raises(GitHubClientError):
        client.refresh_user_token(REFRESH)


def test_initial_exchange_with_refresh_but_no_expiry_is_rejected(
    github_client_factory,
) -> None:
    client = github_client_factory(
        _oauth_handler(payload={"access_token": "ghu_new", "refresh_token": "ghr_new"})
    )

    with pytest.raises(GitHubClientError, match="invalid expires_in"):
        client.exchange_code("code", "http://localhost/callback")


def test_malformed_refresh_response_does_not_change_storage(
    ciq_session_factory, github_client_factory
) -> None:
    from ciq.auth.encryption import decrypt
    from ciq.persistence.models import UserToken

    session = ciq_session_factory()
    user_id, token_id = _create_expiring_user(session)
    session.close()

    payload = {
        "access_token": "ghu_new",
        "refresh_token": "ghr_new",
        "expires_in": 28800,
    }
    service = AuthService(github_client_factory(_oauth_handler(payload=payload)))
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(user_id)

    assert excinfo.value.code == "NEEDS_REAUTH"
    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        stored = uow.session.get(UserToken, token_id)
        assert decrypt(stored.access_token_encrypted) == ACCESS
        assert decrypt(stored.refresh_token_encrypted or "") == REFRESH
    session.close()


def test_http_429_is_transient_not_reauth(ciq_session_factory, github_client_factory) -> None:
    from ciq.auth.encryption import decrypt
    from ciq.persistence.models import UserToken

    session = ciq_session_factory()
    user_id, token_id = _create_expiring_user(session)
    session.close()

    service = AuthService(github_client_factory(_oauth_handler(status=429)))
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(user_id)

    assert excinfo.value.code == "GITHUB_RATE_LIMITED"
    assert excinfo.value.status_code == 503
    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        stored = uow.session.get(UserToken, token_id)
        assert decrypt(stored.access_token_encrypted) == ACCESS
        assert decrypt(stored.refresh_token_encrypted or "") == REFRESH
    session.close()


def test_client_maps_429_to_rate_limited(github_client_factory) -> None:
    client = github_client_factory(_oauth_handler(status=429))

    with pytest.raises(GitHubRateLimited):
        client.refresh_user_token(REFRESH)

    with pytest.raises(GitHubRateLimited):
        client.exchange_code("code", "http://localhost/callback")


def test_valid_refresh_still_rotates_both_tokens(
    ciq_session_factory, github_client_factory
) -> None:
    from ciq.auth.encryption import decrypt
    from ciq.persistence.models import UserToken

    session = ciq_session_factory()
    user_id, token_id = _create_expiring_user(session)
    session.close()

    payload = {
        "access_token": "ghu_rotated",
        "refresh_token": "ghr_rotated",
        "expires_in": 28800,
        "refresh_token_expires_in": 15897600,
        "token_type": "bearer",
        "scope": "",
    }
    service = AuthService(github_client_factory(_oauth_handler(payload=payload)))

    assert service.load_user_access_token(user_id) == "ghu_rotated"
    session = ciq_session_factory()
    with UnitOfWork(session, close_on_exit=False) as uow:
        stored = uow.session.get(UserToken, token_id)
        assert decrypt(stored.access_token_encrypted) == "ghu_rotated"
        assert decrypt(stored.refresh_token_encrypted or "") == "ghr_rotated"
        assert stored.refresh_token_expires_at is not None
        assert UUID(str(stored.user_id)) == UUID(user_id)
    session.close()
