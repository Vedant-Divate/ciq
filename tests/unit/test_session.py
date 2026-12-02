"""Server-side session behaviour (Phase 2).

Covers session creation, expiry, logout invalidation and the signed cookie
value that protects against session fixation.
"""

from __future__ import annotations

import time

from ciq.auth.session import SessionStore


def test_session_is_opaque_and_resolvable() -> None:
    store = SessionStore(secret="test-secret")

    session_id = store.create(
        user_id="user-1",
        github_user_id=42,
        github_login="octocat",
    )
    cookie_value = store.issue_cookie_value(session_id)

    assert session_id not in cookie_value or cookie_value.startswith(session_id)
    assert cookie_value != session_id
    assert store.resolve_cookie_value(cookie_value) == session_id

    session = store.get(session_id)
    assert session is not None
    assert session.user_id == "user-1"
    assert session.github_login == "octocat"


def test_tampered_cookie_is_rejected_before_lookup() -> None:
    """A session id injected by a third party must not resolve."""

    store = SessionStore(secret="test-secret")
    session_id = store.create(
        user_id="user-1",
        github_user_id=42,
        github_login="octocat",
    )

    # Session fixation attempt: attacker supplies their own session id.
    assert store.resolve_cookie_value(f"{session_id}.deadbeef") is None
    assert store.resolve_cookie_value(session_id) is None
    assert store.resolve_cookie_value("") is None
    assert store.resolve_cookie_value(None) is None


def test_cookie_signed_with_another_secret_is_rejected() -> None:
    issuer = SessionStore(secret="secret-a")
    verifier = SessionStore(secret="secret-b")

    session_id = issuer.create(
        user_id="user-1",
        github_user_id=42,
        github_login="octocat",
    )
    cookie_value = issuer.issue_cookie_value(session_id)

    assert verifier.resolve_cookie_value(cookie_value) is None


def test_expired_session_is_not_returned() -> None:
    store = SessionStore(ttl_seconds=0, secret="test-secret")
    session_id = store.create(
        user_id="user-1",
        github_user_id=42,
        github_login="octocat",
    )
    time.sleep(0.01)

    assert store.get(session_id) is None


def test_logout_invalidates_the_session() -> None:
    store = SessionStore(secret="test-secret")
    session_id = store.create(
        user_id="user-1",
        github_user_id=42,
        github_login="octocat",
    )

    store.delete(session_id)

    assert store.get(session_id) is None


def test_new_session_id_is_issued_for_every_login() -> None:
    """Session rotation: logging in again never reuses a session id."""

    store = SessionStore(secret="test-secret")
    first = store.create(user_id="user-1", github_user_id=42, github_login="octocat")
    second = store.create(user_id="user-1", github_user_id=42, github_login="octocat")

    assert first != second
