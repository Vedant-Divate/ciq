"""OAuth state management for GitHub App user authorization.

The ``state`` parameter binds the authorization request to the browser session
and prevents CSRF attacks. Each state token is single-use and short-lived.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from ciq.config import get_settings


@dataclass
class OAuthState:
    state: str
    created_at: float
    redirect_after_auth: str | None = None  # where to redirect after login
    used: bool = False

    def is_expired(self, ttl_seconds: float) -> bool:
        return time.time() - self.created_at > ttl_seconds


class OAuthStateStore:
    """In-memory store for OAuth state tokens.

    Each state is single-use and short-lived (default 10 minutes).
    """

    def __init__(self, ttl_seconds: float | None = None) -> None:
        settings = get_settings()
        default_ttl = float(
            settings.oauth_state_ttl_seconds
            if hasattr(settings, "oauth_state_ttl_seconds")
            else 600
        )
        self._ttl = ttl_seconds if ttl_seconds is not None else default_ttl
        self._states: dict[str, OAuthState] = {}

    def create(self, redirect_after_auth: str | None = None) -> str:
        state = secrets.token_urlsafe(32)
        now = time.time()
        self._states[state] = OAuthState(
            state=state,
            created_at=now,
            redirect_after_auth=redirect_after_auth,
        )
        return state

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


_oauth_state_store: OAuthStateStore | None = None


def get_oauth_state_store() -> OAuthStateStore:
    global _oauth_state_store
    if _oauth_state_store is None:
        _oauth_state_store = OAuthStateStore()
    return _oauth_state_store
