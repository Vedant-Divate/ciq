"""GitHub App user authorization service.

Implements the web application authorization flow for the CIQ GitHub App:

1. Start: redirect the user to GitHub with a cryptographically secure state
   parameter.
2. Callback: validate state, exchange the authorization code for a user access
   token, fetch the authenticated GitHub user, create/update the CIQ User
   record and encrypted token record, and establish a server-side session.

All tokens and secrets are server-side only; the browser receives an opaque
session cookie, never a token.
"""

from __future__ import annotations

import urllib.parse
from datetime import UTC, datetime, timedelta
from typing import Any

from ciq.auth.encryption import encrypt
from ciq.auth.session import SessionData
from ciq.config import get_settings
from ciq.integrations.github.client import GitHubClient
from ciq.persistence.models import UserToken
from ciq.persistence.uow import UnitOfWork


class AuthError(Exception):
    """Raised when GitHub authorization fails."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class AuthService:
    def __init__(
        self,
        github_client: GitHubClient,
        session_store=None,
        oauth_state_store=None,
    ) -> None:
        self._github_client = github_client
        self._session_store = session_store
        self._oauth_state_store = oauth_state_store
        self._settings = get_settings()

    # -- public API -------------------------------------------------------

    def start_authorization(self, redirect_after_auth: str | None = None) -> str:
        """Begin GitHub App user authorization.

        Returns the GitHub authorization URL to redirect the user to.
        """
        settings = self._settings
        if not settings.github_client_id:
            raise AuthError("GitHub App client id is not configured", 500)

        state = self._oauth_state_store.create(redirect_after_auth)

        params = {
            "client_id": settings.github_client_id,
            "redirect_uri": settings.github_callback_url,
            "scope": "read:user",  # read-only user identity
            "state": state,
        }
        url = "https://github.com/login/oauth/authorize?" + urllib.parse.urlencode(params)
        return url

    def complete_authorization(self, code: str, state: str) -> SessionData:
        """Complete the GitHub authorization flow.

        Validates the state, exchanges the code for a user access token,
        fetches the authenticated GitHub user, creates/updates the CIQ User
        record and encrypted token record, and creates a server-side session.
        """
        # Validate state (single-use)
        oauth_state = self._oauth_state_store.consume(state)
        if oauth_state is None:
            raise AuthError("Invalid or expired state parameter", 400)

        # Exchange code for token
        token_data = self._exchange_code(code)
        access_token = token_data["access_token"]
        refresh_token = token_data.get("refresh_token")
        expires_in = token_data.get("expires_in")

        # Fetch authenticated GitHub user
        user_client = self._github_client.user_client(access_token)
        github_user = user_client.get_user()

        github_user_id = int(github_user["id"])
        github_login = github_user["login"]
        github_avatar = github_user.get("avatar_url")

        # Compute expires_at from expires_in
        expires_at: datetime | None = None
        if expires_in is not None:
            expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_in))

        # Create/update CIQ user and store encrypted token
        with UnitOfWork() as uow:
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

            # Upsert encrypted token
            encrypted_access = encrypt(access_token)
            encrypted_refresh = encrypt(refresh_token) if refresh_token else None
            existing = (
                uow.session.query(UserToken)
                .filter(
                    UserToken.user_id == user.id,
                    UserToken.provider == "github",
                )
                .one_or_none()
            )
            if existing is None:
                uow.session.add(
                    UserToken(
                        user_id=user.id,
                        provider="github",
                        access_token_encrypted=encrypted_access,
                        refresh_token_encrypted=encrypted_refresh,
                        expires_at=expires_at,
                        scopes="read:user",
                    )
                )
            else:
                existing.expires_at = expires_at
                existing.scopes = "read:user"
                uow.session.add(existing)

            uow.commit()

        # Create session
        self._session_store.create(
            user_id=str(user.id),
            github_user_id=github_user_id,
            github_login=github_login,
        )

        return SessionData(
            user_id=str(user.id),
            github_user_id=github_user_id,
            github_login=github_login,
            created_at=0.0,
            last_accessed=0.0,
        )

    def get_current_user(self, session_id: str | None) -> SessionData | None:
        """Get the authenticated user for a session id."""
        if not session_id:
            return None
        return self._session_store.get(session_id)

    def logout(self, session_id: str | None) -> None:
        if session_id:
            self._session_store.delete(session_id)

    # -- internals --------------------------------------------------------

    def _exchange_code(self, code: str) -> dict[str, Any]:
        settings = self._settings
        data = {
            "client_id": settings.github_client_id,
            "client_secret": settings.github_client_secret,
            "code": code,
            "redirect_uri": settings.github_callback_url,
        }
        response = self._github_client._client.post(
            "https://github.com/login/oauth/access_token",
            data=data,
            headers={"Accept": "application/json"},
        )
        if response.status_code != 200:
            raise AuthError(
                f"GitHub token exchange failed: {response.status_code}",
                400,
            )
        payload = response.json()
        if "error" in payload:
            raise AuthError(
                f"GitHub authorization error: {payload.get('error_description', payload['error'])}",
                400,
            )
        return payload
