"""Expiring user access token refresh and rotation tests."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest

from ciq.persistence.uow import UnitOfWork
from ciq.services.auth import (
    TOKEN_REFRESH_SAFETY_WINDOW_SECONDS,
    AuthError,
    AuthService,
)

OLD_ACCESS = "ghu_old_access_token"
OLD_REFRESH = "ghr_old_refresh_token"
NEW_ACCESS = "ghu_new_access_token"
NEW_REFRESH = "ghr_new_refresh_token"


def _handler(*, status: int = 200, payload: dict | None = None, calls: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login/oauth/access_token":
            if calls is not None:
                from urllib.parse import parse_qs

                body = parse_qs(request.content.decode("utf-8"))
                calls.append(body.get("grant_type", [None])[0])
            if status != 200:
                return httpx.Response(status, json={"message": "server error"})
            return httpx.Response(
                200,
                json=payload
                or {
                    "access_token": NEW_ACCESS,
                    "refresh_token": NEW_REFRESH,
                    "expires_in": 28800,
                    "refresh_token_expires_in": 15897600,
                    "scope": "",
                    "token_type": "bearer",
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})

    return handler


def _create_user_with_token(
    session,
    *,
    access_expires_at: datetime | None,
    refresh_expires_at: datetime | None,
    refresh_token: str | None = OLD_REFRESH,
):
    from ciq.auth.encryption import encrypt

    with UnitOfWork(session, close_on_exit=False) as uow:
        user = uow.users.create(github_user_id=4242, login="octocat")
        token = uow.user_tokens.upsert(
            user_id=user.id,
            provider="github",
            access_token_encrypted=encrypt(OLD_ACCESS),
            refresh_token_encrypted=encrypt(refresh_token) if refresh_token else None,
            expires_at=access_expires_at,
            refresh_token_expires_at=refresh_expires_at,
            scopes="read:user",
            key_version="v1",
        )
        uow.commit()
        return str(user.id), token.id


def _stored(session, token_id):
    with UnitOfWork(session, close_on_exit=False) as uow:
        return uow.user_tokens.get_for_update(user_id=_user_id_for_token(session, token_id))


def _user_id_for_token(session, token_id):
    from ciq.persistence.models import UserToken

    with UnitOfWork(session, close_on_exit=False) as uow:
        row = uow.session.get(UserToken, token_id)
        return row.user_id


def _service(github_client_factory, handler) -> AuthService:
    return AuthService(github_client_factory(handler))


def test_successful_refresh_rotates_and_persists_expiry(
    ciq_session_factory, github_client_factory
) -> None:
    session = ciq_session_factory()
    user_id, token_id = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    calls: list[str | None] = []
    service = _service(github_client_factory, _handler(calls=calls))
    token = service.load_user_access_token(user_id)

    assert token == NEW_ACCESS
    assert calls == ["refresh_token"]
    session = ciq_session_factory()
    stored = _stored(session, token_id)
    assert stored.refresh_token_expires_at is not None
    assert stored.expires_at is not None
    assert stored.refresh_token_expires_at > datetime.now(UTC)
    assert stored.access_token_encrypted != OLD_ACCESS
    session.close()


def test_refreshes_inside_safety_window(ciq_session_factory, github_client_factory) -> None:
    session = ciq_session_factory()
    user_id, _ = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC)
        + timedelta(seconds=TOKEN_REFRESH_SAFETY_WINDOW_SECONDS - 10),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    calls: list[str | None] = []
    service = _service(github_client_factory, _handler(calls=calls))
    assert service.load_user_access_token(user_id) == NEW_ACCESS
    assert calls == ["refresh_token"]


def test_valid_token_is_not_refreshed(ciq_session_factory, github_client_factory) -> None:
    session = ciq_session_factory()
    user_id, _ = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) + timedelta(hours=4),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    calls: list[str | None] = []
    service = _service(github_client_factory, _handler(calls=calls))
    token = service.load_user_access_token(user_id)

    assert token == OLD_ACCESS
    assert calls == []


def test_old_refresh_token_is_not_reused_on_second_call(
    ciq_session_factory, github_client_factory
) -> None:
    from ciq.auth.encryption import decrypt

    session = ciq_session_factory()
    user_id, token_id = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    calls: list[str | None] = []
    service = _service(github_client_factory, _handler(calls=calls))
    first = service.load_user_access_token(user_id)
    second = service.load_user_access_token(user_id)

    assert first == NEW_ACCESS
    assert second == NEW_ACCESS
    assert calls == ["refresh_token"]
    session = ciq_session_factory()
    stored = _stored(session, token_id)
    assert decrypt(stored.refresh_token_encrypted or "") == NEW_REFRESH
    session.close()


def test_expired_refresh_token_requires_reauth(ciq_session_factory, github_client_factory) -> None:
    session = ciq_session_factory()
    user_id, _ = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    session.close()

    service = _service(github_client_factory, _handler())
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(user_id)

    assert excinfo.value.code == "NEEDS_REAUTH"


def test_revoked_authorization_requires_reauth(ciq_session_factory, github_client_factory) -> None:
    session = ciq_session_factory()
    user_id, _ = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    payload = {"error": "bad_refresh_token", "error_description": "expired"}
    service = _service(github_client_factory, _handler(payload=payload))
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(user_id)

    assert excinfo.value.code == "NEEDS_REAUTH"


def test_invalid_refresh_response_requires_reauth(
    ciq_session_factory, github_client_factory
) -> None:
    session = ciq_session_factory()
    user_id, _ = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    payload = {"access_token": NEW_ACCESS}  # no rotated refresh token
    service = _service(github_client_factory, _handler(payload=payload))
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(user_id)

    assert excinfo.value.code == "NEEDS_REAUTH"


def test_transient_error_preserves_stored_tokens(
    ciq_session_factory, github_client_factory
) -> None:
    from ciq.auth.encryption import decrypt

    session = ciq_session_factory()
    user_id, token_id = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    service = _service(github_client_factory, _handler(status=503))
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(user_id)

    assert excinfo.value.code == "GITHUB_UNAVAILABLE"
    session = ciq_session_factory()
    stored = _stored(session, token_id)
    assert decrypt(stored.access_token_encrypted) == OLD_ACCESS
    assert decrypt(stored.refresh_token_encrypted or "") == OLD_REFRESH
    session.close()


def test_no_token_values_in_logs(ciq_session_factory, github_client_factory, caplog) -> None:
    session = ciq_session_factory()
    user_id, _ = _create_user_with_token(
        session,
        access_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        refresh_expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    session.close()

    with caplog.at_level(logging.DEBUG):
        service = _service(github_client_factory, _handler())
        service.load_user_access_token(user_id)

    rendered = caplog.text
    assert OLD_ACCESS not in rendered
    assert OLD_REFRESH not in rendered
    assert NEW_ACCESS not in rendered
    assert NEW_REFRESH not in rendered


def test_missing_token_row_requires_reauth(github_client_factory) -> None:
    service = _service(github_client_factory, _handler())
    with pytest.raises(AuthError) as excinfo:
        service.load_user_access_token(str(UUID(int=0)))

    assert excinfo.value.code == "NEEDS_REAUTH"
