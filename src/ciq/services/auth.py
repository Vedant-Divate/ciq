"""GitHub App user authorization service.

Implements the web application authorization flow for the CIQ GitHub App:

1. Start: redirect the user to GitHub with a cryptographically secure state
   parameter and a browser-bound nonce cookie (CSRF protection).
2. Callback: validate state and nonce, exchange the authorization code for a
   user access token, fetch the authenticated GitHub user, create/update the
   CIQ User record and encrypted token record, and establish a server-side
   session.

All tokens and secrets are server-side only; the browser receives an opaque
session cookie, never a token.
"""

from __future__ import annotations

import secrets
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ciq.auth.authorization import OAuthStateStore, get_oauth_state_store
from ciq.auth.encryption import CURRENT_KEY_VERSION, decrypt, encrypt
from ciq.auth.session import SessionData, SessionStore, get_session_store
from ciq.config import get_settings
from ciq.integrations.github.client import GitHubClient, GitHubClientError
from ciq.persistence.uow import unit_of_work

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"


class AuthError(Exception):
    """Raised when GitHub authorization fails."""

    def __init__(self, message: str, status_code: int = 400, code: str = "AUTH_FAILED") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


@dataclass(frozen=True)
class AuthorizationStart:
    """Result of starting the GitHub authorization flow."""

    authorization_url: str
    state: str
    browser_nonce: str
    redirect_after_auth: str | None


@dataclass(frozen=True)
class AuthorizationResult:
    """Result of a completed GitHub authorization."""

    session_id: str
    cookie_value: str
    session: SessionData
    user_id: str
    github_login: str
    redirect_after_auth: str | None


def safe_redirect_path(candidate: str | None) -> str | None:
    """Return a safe same-origin relative redirect path, or ``None``.

    Only paths that start with a single ``/`` are accepted. Protocol
    relative (``//evil.example``) and absolute URLs are rejected so the
    callback cannot be used as an open redirect.
    """

    if not candidate:
        return None
    if not candidate.startswith("/") or candidate.startswith("//"):
        return None
    if "\\" in candidate or "\n" in candidate or "\r" in candidate:
        return None
    return candidate


class AuthService:
    """Application service for GitHub user authorization and sessions."""

    def __init__(
        self,
        github_client: GitHubClient,
        session_store: SessionStore | None = None,
        oauth_state_store: OAuthStateStore | None = None,
    ) -> None:
        self._github_client = github_client
        self._session_store = session_store or get_session_store()
        self._oauth_state_store = oauth_state_store or get_oauth_state_store()
        self._settings = get_settings()

    # -- public API -------------------------------------------------------

    def start_authorization(self, redirect_after_auth: str | None = None) -> AuthorizationStart:
        """Begin GitHub App user authorization.

        Returns the GitHub authorization URL plus the state token and the
        browser nonce that must be stored in the ``ciq_oauth`` cookie.
        """
        settings = self._settings
        if not settings.github_client_id:
            raise AuthError(
                "GitHub App client id is not configured",
                500,
                "GITHUB_NOT_CONFIGURED",
            )

        redirect_path = safe_redirect_path(redirect_after_auth)
        browser_nonce = _random_token()
        state = self._oauth_state_store.create(
            redirect_after_auth=redirect_path,
            browser_nonce=browser_nonce,
        )

        params = {
            "client_id": settings.github_client_id,
            "redirect_uri": settings.github_callback_url,
            "scope": "read:user",  # read-only user identity
            "state": state,
        }
        url = f"{GITHUB_AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"
        return AuthorizationStart(
            authorization_url=url,
            state=state,
            browser_nonce=browser_nonce,
            redirect_after_auth=redirect_path,
        )

    def complete_authorization(
        self,
        *,
        code: str,
        state: str | None,
        browser_nonce: str | None,
        previous_session_id: str | None = None,
    ) -> AuthorizationResult:
        """Complete the GitHub authorization flow.

        Validates the state and the browser nonce, exchanges the code for a
        user access token, fetches the authenticated GitHub user, creates or
        updates the CIQ User record and encrypted token record, and creates a
        server-side session.
        """
        if not state:
            raise AuthError("Missing state parameter", 400, "INVALID_STATE")

        oauth_state = self._oauth_state_store.get(state)
        if oauth_state is None:
            raise AuthError("Invalid or expired state parameter", 400, "INVALID_STATE")
        if not oauth_state.matches_browser_nonce(browser_nonce):
            # The state stays usable: the browser may retry with its cookie.
            raise AuthError(
                "Authorization state was not started in this browser",
                400,
                "INVALID_STATE",
            )
        if self._oauth_state_store.consume(state) is None:  # pragma: no cover - race
            raise AuthError("Invalid or expired state parameter", 400, "INVALID_STATE")

        try:
            token_data = self._github_client.exchange_code(
                code,
                self._settings.github_callback_url,
            )
        except GitHubClientError as exc:
            raise AuthError(str(exc), 400, "GITHUB_TOKEN_EXCHANGE_FAILED") from exc

        access_token = token_data["access_token"]
        refresh_token = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in")

        user_client = self._github_client.user_client(access_token)
        try:
            github_user = user_client.get_user()
        except GitHubClientError as exc:
            raise AuthError(str(exc), 400, "GITHUB_USER_LOOKUP_FAILED") from exc
        finally:
            user_client.close()

        github_user_id = int(github_user["id"])
        github_login = github_user["login"]
        github_avatar = github_user.get("avatar_url")

        expires_at: datetime | None = None
        if expires_in is not None:
            expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_in))

        encrypted_access = encrypt(access_token)
        encrypted_refresh = encrypt(refresh_token) if refresh_token else None

        with unit_of_work() as uow:
            user = uow.users.get_by_github_id(github_user_id)
            if user is None:
                user = uow.users.create(
                    github_user_id=github_user_id,
                    login=github_login,
                    avatar_url=github_avatar,
                )
            else:
                user.login = github_login
                user.avatar_url = github_avatar
                uow.users.update_last_login(user)

            uow.user_tokens.upsert(
                user_id=user.id,
                provider="github",
                access_token_encrypted=encrypted_access,
                refresh_token_encrypted=encrypted_refresh,
                expires_at=expires_at,
                scopes=token_data.get("scope") or "read:user",
                key_version=CURRENT_KEY_VERSION,
            )
            user_id = str(user.id)

        # Session rotation: a new session id is issued on every successful
        # login and any previous session of the same browser is invalidated.
        if previous_session_id:
            self._session_store.delete(previous_session_id)

        session_id = self._session_store.create(
            user_id=user_id,
            github_user_id=github_user_id,
            github_login=github_login,
        )
        session = self._session_store.get(session_id)
        if session is None:  # pragma: no cover - defensive
            raise AuthError("Failed to create session", 500, "SESSION_FAILED")

        return AuthorizationResult(
            session_id=session_id,
            cookie_value=self._session_store.issue_cookie_value(session_id),
            session=session,
            user_id=user_id,
            github_login=github_login,
            redirect_after_auth=oauth_state.redirect_after_auth,
        )

    def resolve_session(self, cookie_value: str | None) -> SessionData | None:
        """Return the session for a cookie value, or ``None`` when invalid."""

        session_id = self._session_store.resolve_cookie_value(cookie_value)
        if not session_id:
            return None
        return self._session_store.get(session_id)

    def logout(self, cookie_value: str | None) -> None:
        """Invalidate the session behind a cookie value, if any."""

        session_id = self._session_store.resolve_cookie_value(cookie_value)
        if session_id:
            self._session_store.delete(session_id)

    def load_user_access_token(self, user_id: str) -> str | None:
        """Return the decrypted GitHub user access token for a CIQ user.

        The plaintext token is used for one request and is never returned to
        the browser, written to a log or persisted.
        """

        from uuid import UUID

        try:
            user_uuid = UUID(user_id)
        except ValueError:
            return None

        with unit_of_work() as uow:
            token = uow.user_tokens.get_by_user(user_id=user_uuid, provider="github")
            if token is None:
                return None
            encrypted = token.access_token_encrypted
        try:
            return decrypt(encrypted)
        except ValueError:
            return None


def _random_token() -> str:
    return secrets.token_urlsafe(32)
