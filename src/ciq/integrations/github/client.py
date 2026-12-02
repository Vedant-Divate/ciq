"""GitHub App integration client.

Handles authenticated communication with the GitHub REST API on behalf of:

* the CIQ GitHub App itself (JWT-signed App authentication, used to mint
  short-lived installation access tokens), and
* an authenticated CIQ user (user access token obtained via GitHub App user
  authorization).

No access token, installation token or private key is ever logged or returned
to the caller beyond the lightweight token string required for a single
request.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ciq.config import get_settings


class GitHubClientError(RuntimeError):
    """Raised when the GitHub API returns an error response."""


class GitHubRateLimited(GitHubClientError):
    """Raised when GitHub rate limits the request (429 or rate-limit headers)."""


class GitHubNotFound(GitHubClientError):
    """Raised when a requested GitHub resource does not exist (404)."""


class GitHubUnauthorized(GitHubClientError):
    """Raised when the GitHub API rejects credentials (401/403)."""


@dataclass(frozen=True)
class GitHubAppCredentials:
    app_id: int
    private_key_pem: bytes
    webhook_secret: str | None = None


class GitHubAppClient:
    """Authenticated client for GitHub App-level operations.

    Uses a JWT signed with the App's private key to authenticate as the App
    itself, then mints short-lived installation access tokens on demand.
    Installation tokens are never stored persistently.
    """

    def __init__(self, app_id: int, private_key_pem: bytes) -> None:
        self._app_id = app_id
        self._private_key = serialization.load_pem_private_key(private_key_pem, password=None)
        self._client = httpx.Client(
            base_url="https://api.github.com",
            timeout=30.0,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "CIQ",
            },
        )

    def _jwt(self) -> str:
        now = int(time.time())
        payload = {
            "iat": now - 60,
            "exp": now + 540,
            "iss": self._app_id,
        }
        header = {"alg": "RS256", "typ": "JWT"}
        signing_input = ".".join(
            base64.urlsafe_b64encode(json.dumps(part, separators=(",", ":")).encode())
            .rstrip(b"=")
            .decode("ascii")
            for part in (header, payload)
        )
        signature = self._private_key.sign(
            signing_input.encode(), padding.PKCS1v15(), hashes.SHA256()
        )
        return f"{signing_input}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode('ascii')}"

    def _headers(self, token: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "CIQ",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def get_installation_token(self, installation_id: int) -> tuple[str, int]:
        """Mint a short-lived installation access token.

        Returns (token, expires_in_seconds). The token is NOT persisted.
        """
        response = self._client.post(
            f"/app/installations/{installation_id}/access_tokens",
            headers=self._headers(self._jwt()),
        )
        if response.status_code != 201:
            raise GitHubClientError(f"Failed to mint installation token: {response.status_code}")
        data = response.json()
        return data["token"], int(data.get("expires_at", "0") or 0)

    def get_installation(self, installation_id: int) -> dict[str, Any]:
        response = self._client.get(
            f"/app/installations/{installation_id}",
            headers=self._headers(self._jwt()),
        )
        if response.status_code == 404:
            raise GitHubNotFound(f"Installation {installation_id} not found")
        if response.status_code != 200:
            raise GitHubClientError(f"GET installation {installation_id}: {response.status_code}")
        return response.json()

    def get_installations(self) -> list[dict[str, Any]]:
        response = self._client.get("/app/installations", headers=self._headers(self._jwt()))
        if response.status_code != 200:
            raise GitHubClientError(f"GET /app/installations: {response.status_code}")
        return response.json().get("installations", [])


class GitHubUserClient:
    """Authenticated client for GitHub App user authorization.

    Wraps a short-lived user access token obtained via the web application
    authorization flow. Used to call read-only endpoints on behalf of the
    authenticated GitHub user (e.g. ``/user``, ``/user/installations``).
    """

    def __init__(self, access_token: str) -> None:
        self._client = httpx.Client(
            base_url="https://api.github.com",
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "CIQ",
            },
        )

    def get_user(self) -> dict[str, Any]:
        response = self._client.get("/user")
        if response.status_code == 401:
            raise GitHubUnauthorized("GitHub user token invalid or expired")
        if response.status_code != 200:
            raise GitHubClientError(f"GET /user: {response.status_code}")
        return response.json()

    def get_user_installations(self) -> list[dict[str, Any]]:
        response = self._client.get("/user/installations")
        if response.status_code == 401:
            raise GitHubUnauthorized("GitHub user token invalid or expired")
        if response.status_code != 200:
            raise GitHubClientError(f"GET /user/installations: {response.status_code}")
        return response.json().get("installations", [])

    def get_installation_repositories(self, installation_id: int) -> list[dict[str, Any]]:
        """List repositories accessible to the given installation."""
        repos: list[dict[str, Any]] = []
        url = f"/user/installations/{installation_id}/repositories"
        while url:
            response = self._client.get(url)
            if response.status_code == 401:
                raise GitHubUnauthorized("GitHub user token invalid or expired")
            if response.status_code != 200:
                raise GitHubClientError(f"GET {url}: {response.status_code}")
            data = response.json()
            repos.extend(data.get("repositories", []))
            url = response.links.get("next", {}).get("url")
        return repos

    def get_repository(self, installation_id: int, repo_id: int) -> dict[str, Any]:
        response = self._client.get(f"/user/installations/{installation_id}/repositories/{repo_id}")
        if response.status_code == 404:
            raise GitHubNotFound(
                f"Repository {repo_id} not found in installation {installation_id}"
            )
        if response.status_code != 200:
            raise GitHubClientError(f"GET repository {repo_id}: {response.status_code}")
        return response.json()


class GitHubClient:
    """Unified entry point for GitHub App authentication.

    Provides both App-level (installation token minting) and user-level
    (access token exchange) GitHub API access through a single entry point.
    """

    def __init__(
        self,
        app_id: int,
        private_key_pem: bytes,
        client_id: str,
        client_secret: str,
    ) -> None:
        self._app_client = GitHubAppClient(app_id, private_key_pem)
        self._client_id = client_id
        self._client_secret = client_secret
        self._user_client: GitHubUserClient | None = None

    @property
    def app_client(self) -> GitHubAppClient:
        return self._app_client

    def user_client(self, access_token: str) -> GitHubUserClient:
        return GitHubUserClient(access_token)

    @staticmethod
    def load_app_credentials(
        app_id: int,
        private_key_path: str,
    ) -> GitHubClient:
        """Load App credentials from a PEM file and env-configured OAuth creds."""
        settings = get_settings()
        with open(private_key_path, "rb") as f:
            private_key_pem = f.read()
        return GitHubClient(
            app_id=app_id,
            private_key_pem=private_key_pem,
            client_id=settings.github_client_id,
            client_secret=settings.github_client_secret,
        )
