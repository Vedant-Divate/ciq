"""OAuth state management for GitHub App user authorization.

The ``state`` parameter binds the authorization request to the browser session
and prevents CSRF attacks. Each state token is single-use and short-lived.

In addition to the state token itself, CIQ issues a separate ``ciq_oauth``
cookie containing a random nonce when authorization starts. The state record
stores only the hash of that nonce, and the callback rejects the exchange
unless the browser presents the matching cookie. This binds the callback to
the same browser that started the flow, which is the CSRF protection
required for an OAuth redirect flow.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

from ciq.config import get_settings


def hash_nonce(nonce: str) -> str:
    """Return the SHA-256 hex digest of a browser nonce."""

    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


@dataclass
class OAuthState:
    state: str
    created_at: float
    redirect_after_auth: str | None = None  # where to redirect after login
    browser_nonce_hash: str | None = None  # hash of the ciq_oauth cookie value
    used: bool = False

    def is_expired(self, ttl_seconds: float) -> bool:
        return time.time() - self.created_at > ttl_seconds

    def matches_browser_nonce(self, nonce: str | None) -> bool:
        """Return True when the presented nonce matches the stored hash."""

        if self.browser_nonce_hash is None:
            return True
        if not nonce:
            return False
        return hmac.compare_digest(self.browser_nonce_hash, hash_nonce(nonce))


class OAuthStateStore:
    """In-memory store for OAuth state tokens.

    Each state is single-use and short-lived (default 10 minutes).
    """

    def __init__(self, ttl_seconds: float | None = None) -> None:
        settings = get_settings()
        default_ttl = float(settings.oauth_state_ttl_seconds)
        self._ttl = ttl_seconds if ttl_seconds is not None else default_ttl
        self._states: dict[str, OAuthState] = {}

    def create(
        self,
        redirect_after_auth: str | None = None,
        browser_nonce: str | None = None,
    ) -> str:
        state = secrets.token_urlsafe(32)
        now = time.time()
        self._states[state] = OAuthState(
            state=state,
            created_at=now,
            redirect_after_auth=redirect_after_auth,
            browser_nonce_hash=hash_nonce(browser_nonce) if browser_nonce else None,
        )
        return state

    def get(self, state: str) -> OAuthState | None:
        """Return a live state without consuming it.

        Used to check the browser nonce before the single-use token is
        burned, so a callback that arrives without the right cookie can be
        retried with the correct browser rather than forcing a new flow.
        """

        data = self._states.get(state)
        if data is None or data.used or data.is_expired(self._ttl):
            return None
        return data

    def consume(self, state: str) -> OAuthState | None:
        """Consume a state token (single-use). Returns None if invalid/used."""
        data = self._states.get(state)
        if data is None:
            return None
        if data.is_expired(self._ttl):
            del self._states[state]
            return None
        if data.used:
            return None
        data.used = True
        return data

    def clear_expired(self) -> None:
        expired = [sid for sid, data in self._states.items() if data.is_expired(self._ttl)]
        for sid in expired:
            del self._states[sid]

    @property
    def ttl_seconds(self) -> float:
        return self._ttl


@dataclass
class InstallationSetupState:
    """One browser-bound installation/setup initialization attempt."""

    state: str
    user_id: str
    browser_nonce_hash: str
    created_at: float
    used: bool = False

    def is_expired(self, ttl_seconds: float) -> bool:
        return time.time() - self.created_at > ttl_seconds

    def matches_browser_nonce(self, nonce: str | None) -> bool:
        if not nonce:
            return False
        return hmac.compare_digest(self.browser_nonce_hash, hash_nonce(nonce))


class InstallationSetupStore:
    """Short-lived, single-use state for the installation setup flow.

    GitHub documents ``installation_id`` on the setup callback but does not
    guarantee that ``state`` or ``setup_action`` is returned there. A pending
    state is therefore looked up by signed-in user and browser nonce as well
    as by the optional state token, and is consumed on the first successful
    callback.
    """

    def __init__(self, ttl_seconds: float | None = None) -> None:
        default_ttl = float(get_settings().oauth_state_ttl_seconds)
        self._ttl = ttl_seconds if ttl_seconds is not None else default_ttl
        self._states: dict[str, InstallationSetupState] = {}

    def create(self, *, user_id: str, browser_nonce: str) -> str:
        state = secrets.token_urlsafe(32)
        self._states[state] = InstallationSetupState(
            state=state,
            user_id=user_id,
            browser_nonce_hash=hash_nonce(browser_nonce),
            created_at=time.time(),
        )
        return state

    def get(
        self,
        state: str | None,
        *,
        user_id: str,
        browser_nonce: str | None,
    ) -> InstallationSetupState | None:
        """Find a live state by token, or by user plus browser nonce.

        With no ``state`` from GitHub, several setup attempts may be pending
        for one user. Search all of them for a live record whose browser nonce
        matches, instead of arbitrarily picking the first one. An explicit
        (even invalid) state is never silently replaced by another record.
        """

        if state:
            candidates = [self._states.get(state)]
        else:
            candidates = [
                candidate for candidate in self._states.values() if candidate.user_id == user_id
            ]

        for record in candidates:
            if record is None or record.used or record.user_id != user_id:
                continue
            if record.is_expired(self._ttl):
                self._states.pop(record.state, None)
                continue
            if record.matches_browser_nonce(browser_nonce):
                return record
        return None

    def consume(self, state: str) -> None:
        """Mark a state used, rejecting replay of the same callback."""

        record = self._states.get(state)
        if record is not None and not record.used:
            record.used = True


_oauth_state_store: OAuthStateStore | None = None


def get_oauth_state_store() -> OAuthStateStore:
    global _oauth_state_store
    if _oauth_state_store is None:
        _oauth_state_store = OAuthStateStore()
    return _oauth_state_store


_installation_setup_store: InstallationSetupStore | None = None


def get_installation_setup_store() -> InstallationSetupStore:
    global _installation_setup_store
    if _installation_setup_store is None:
        _installation_setup_store = InstallationSetupStore()
    return _installation_setup_store
