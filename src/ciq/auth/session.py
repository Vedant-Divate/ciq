"""Server-side session management for CIQ.

Sessions are server-side only: the browser holds an opaque session cookie
(session id) that maps to a server-stored record containing the authenticated
CIQ user id. No credentials, tokens, or user data are ever sent to the
browser.

Sessions expire after a configurable TTL and are invalidated on logout.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

from ciq.config import get_settings


@dataclass
class SessionData:
    user_id: str  # internal CIQ user id (uuid string)
    github_user_id: int
    github_login: str
    created_at: float
    last_accessed: float

    def is_expired(self, ttl_seconds: float) -> bool:
        return time.time() - self.last_accessed > ttl_seconds

    def touch(self) -> None:
        self.last_accessed = time.time()


class SessionStore:
    """In-memory session store.

    In production this should be backed by Redis, but for Phase 2 the
    in-memory store satisfies the Phase 2 scope (read-only GitHub App
    integration, no background workers). All session data is server-side;
    the browser only receives the opaque session id cookie.
    """

    def __init__(self, ttl_seconds: float | None = None) -> None:
        settings = get_settings()
        self._ttl = (
            ttl_seconds
            if ttl_seconds is not None
            else float(
                settings.session_ttl_seconds if hasattr(settings, "session_ttl_seconds") else 86400
            )
        )
        self._sessions: dict[str, SessionData] = {}

    def create(
        self,
        user_id: str,
        github_user_id: int,
        github_login: str,
    ) -> str:
        session_id = secrets.token_urlsafe(32)
        now = time.time()
        self._sessions[session_id] = SessionData(
            user_id=user_id,
            github_user_id=github_user_id,
            github_login=github_login,
            created_at=now,
            last_accessed=now,
        )
        return session_id

    def get(self, session_id: str) -> SessionData | None:
        data = self._sessions.get(session_id)
        if data is None:
            return None
        if data.is_expired(self._ttl):
            del self._sessions[session_id]
            return None
        data.touch()
        return data

    def delete(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def clear_expired(self) -> None:
        expired = [sid for sid, data in self._sessions.items() if data.is_expired(self._ttl)]
        for sid in expired:
            del self._sessions[sid]


_session_store: SessionStore | None = None


def get_session_store() -> SessionStore:
    global _session_store
    if _session_store is None:
        _session_store = SessionStore()
    return _session_store
