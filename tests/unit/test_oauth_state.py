"""OAuth state handling for the GitHub authorization flow (Phase 2)."""

from __future__ import annotations

import time

from ciq.auth.authorization import InstallationSetupStore, OAuthStateStore
from ciq.services.auth import safe_redirect_path


def test_state_is_single_use() -> None:
    store = OAuthStateStore()
    state = store.create()

    assert store.consume(state) is not None
    assert store.consume(state) is None


def test_expired_state_is_rejected() -> None:
    store = OAuthStateStore(ttl_seconds=0)
    state = store.create()
    time.sleep(0.01)

    assert store.consume(state) is None


def test_unknown_state_is_rejected() -> None:
    store = OAuthStateStore()

    assert store.consume("never-issued") is None


def test_browser_nonce_must_match() -> None:
    store = OAuthStateStore()
    state = store.create(browser_nonce="nonce-a")

    record = store.consume(state)
    assert record is not None
    assert record.matches_browser_nonce("nonce-a") is True
    assert record.matches_browser_nonce("nonce-b") is False
    assert record.matches_browser_nonce(None) is False


def test_state_without_nonce_accepts_any_browser() -> None:
    """States created without a browser nonce stay usable (legacy path)."""

    store = OAuthStateStore()
    state = store.create()

    record = store.consume(state)
    assert record is not None
    assert record.matches_browser_nonce(None) is True


def test_setup_lookup_without_state_selects_matching_nonce_not_first_pending() -> None:
    store = InstallationSetupStore()
    old_state = store.create(user_id="user-1", browser_nonce="old-nonce")
    new_state = store.create(user_id="user-1", browser_nonce="current-nonce")

    found = store.get(None, user_id="user-1", browser_nonce="current-nonce")

    assert found is not None
    assert found.state == new_state
    assert found.state != old_state
    assert not found.used

    store.consume(found.state)
    assert store.get(None, user_id="user-1", browser_nonce="current-nonce") is None
    assert store.get(old_state, user_id="user-1", browser_nonce="old-nonce") is not None


def test_setup_lookup_still_rejects_cross_browser_nonce() -> None:
    store = InstallationSetupStore()
    state = store.create(user_id="user-1", browser_nonce="browser-a")

    assert store.get(None, user_id="user-1", browser_nonce="browser-b") is None
    assert store.get(state, user_id="user-2", browser_nonce="browser-a") is None


def test_only_same_origin_relative_redirects_are_accepted() -> None:
    assert safe_redirect_path("/app/repositories") == "/app/repositories"
    assert safe_redirect_path("/app") == "/app"
    assert safe_redirect_path(None) is None
    assert safe_redirect_path("") is None
    assert safe_redirect_path("https://evil.example/steal") is None
    assert safe_redirect_path("//evil.example/steal") is None
    assert safe_redirect_path("/app\\evil") is None
    assert safe_redirect_path("app") is None
