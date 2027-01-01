"""GitHub App integration client.

Handles authenticated communication with the GitHub REST API on behalf of:

* the CIQ GitHub App itself (JWT-signed App authentication, used to mint
  short-lived installation access tokens), and
* an authenticated CIQ user (user access token obtained via GitHub App user
  authorization).

No access token, installation token or private key is ever logged or returned
to the caller beyond the lightweight token string required for a single
request. Installation tokens are minted just-in-time and never persisted.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ciq.config import get_settings

GITHUB_API_BASE_URL = "https://api.github.com"
GITHUB_OAUTH_BASE_URL = "https://github.com"
GITHUB_API_VERSION = "2022-11-28"


class GitHubClientError(RuntimeError):
    """Raised when the GitHub API returns an error response."""


class GitHubRateLimited(GitHubClientError):
    """Raised when GitHub rate limits the request (429 or rate-limit headers)."""

    def __init__(self, message: str = "", *, retry_after: float | None = None) -> None:
        super().__init__(message)
        #: Seconds until the caller may retry, from ``Retry-After`` when the
        #: API provides one. Never derived from response body text.
        self.retry_after = retry_after


class GitHubOversizedResponse(GitHubClientError):
    """Raised when a GitHub response exceeds the configured byte cap."""


class GitHubInvalidRedirect(GitHubClientError):
    """Raised when a log-download redirect is missing or unsafe to follow."""


class GitHubMalformedResponse(GitHubClientError):
    """Raised when a GitHub response body cannot be decoded as expected."""


class GitHubNotFound(GitHubClientError):
    """Raised when a requested GitHub resource does not exist (404)."""


class GitHubUnauthorized(GitHubClientError):
    """Raised when the GitHub API rejects credentials (401/403)."""


class GitHubTransientError(GitHubClientError):
    """Raised when GitHub returns a temporary failure (5xx or transport error)."""


@dataclass(frozen=True)
class GitHubAppCredentials:
    app_id: int
    private_key_pem: bytes
    webhook_secret: str | None = None


def _parse_expires_at(value: Any) -> int:
    """Return an epoch-seconds expiry from GitHub's numeric or ISO timestamp.

    The installation-token endpoint returns an ISO 8601 string in production
    (for example ``2026-12-03T05:38:23Z``); older fixtures used an integer.
    An unparseable value is reported as ``0`` rather than failing the request,
    because the expiry is informational and the token is used immediately.
    """

    if value is None or value == "" or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                return int(parsed.timestamp())
            except ValueError:
                return 0
    return 0


def validate_token_expiries(
    payload: dict[str, Any],
    *,
    require: bool,
) -> tuple[int | None, int | None]:
    """Validate OAuth expiry metadata without exposing token values.

    A response containing a refresh token (or any expiry metadata) must carry
    both positive integer lifetimes. A genuinely non-expiring legacy response
    with neither a refresh token nor expiry metadata returns ``(None, None)``.
    """

    def positive(field: str) -> int:
        value = payload.get(field)
        if value is None or isinstance(value, bool):
            raise GitHubClientError(f"Token response has invalid {field}")
        try:
            seconds = int(value)
        except (TypeError, ValueError) as exc:
            raise GitHubClientError(f"Token response has invalid {field}") from exc
        if seconds <= 0:
            raise GitHubClientError(f"Token response has invalid {field}")
        return seconds

    has_refresh = bool(payload.get("refresh_token"))
    has_expiry = any(
        payload.get(field) is not None for field in ("expires_in", "refresh_token_expires_in")
    )
    if require or has_refresh or has_expiry:
        return positive("expires_in"), positive("refresh_token_expires_in")
    return None, None


def _parse_retry_after(response: httpx.Response) -> float | None:
    """Parse a ``Retry-After`` header (delta-seconds or HTTP-date), safely."""

    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    raw = raw.strip()
    if raw.isdigit():
        return float(min(int(raw), 86_400))
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, min((when - datetime.now(UTC)).total_seconds(), 86_400.0))


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code == 403:
        if "Retry-After" in response.headers:
            return True
        if response.headers.get("x-ratelimit-remaining", "").strip() == "0":
            return True
    return False


def _raise_for_status(response: httpx.Response, context: str) -> None:
    """Map a GitHub HTTP response onto the CIQ client error hierarchy."""

    status = response.status_code
    if status < 400:
        return
    if _is_rate_limited(response):
        raise GitHubRateLimited(
            f"{context}: rate limited ({status})",
            retry_after=_parse_retry_after(response),
        )
    if status == 404:
        raise GitHubNotFound(f"{context}: not found (404)")
    if status in (401, 403):
        raise GitHubUnauthorized(f"{context}: rejected by GitHub ({status})")
    if status >= 500:
        raise GitHubTransientError(f"{context}: GitHub server error ({status})")
    raise GitHubClientError(f"{context}: unexpected GitHub status ({status})")


class GitHubAppClient:
    """Authenticated client for GitHub App-level operations.

    Uses a JWT signed with the App's private key to authenticate as the App
    itself, then mints short-lived installation access tokens on demand.
    Installation tokens are never stored persistently.
    """

    def __init__(
        self,
        app_id: int,
        private_key_pem: bytes,
        transport: httpx.BaseTransport | None = None,
        *,
        timeout: float = 30.0,
        base_url: str = GITHUB_API_BASE_URL,
    ) -> None:
        self._app_id = app_id
        self._private_key = serialization.load_pem_private_key(private_key_pem, password=None)
        self._owns_client = transport is None
        self._transport = transport
        self._timeout = timeout
        self._client = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "CIQ",
            },
            transport=transport,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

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
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": "CIQ",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def get_installation_token(self, installation_id: int) -> tuple[str, int]:
        """Mint a short-lived installation access token.

        Returns ``(token, expires_at_epoch_seconds)``. The token is NOT
        persisted and must not leave the request that uses it.
        """
        response = self._client.post(
            f"/app/installations/{installation_id}/access_tokens",
            headers=self._headers(self._jwt()),
        )
        _raise_for_status(response, "Mint installation token")
        data = response.json()
        token = data.get("token")
        if not token:
            raise GitHubClientError("Mint installation token: response contained no token")
        expires_at = _parse_expires_at(data.get("expires_at"))
        return token, expires_at

    def get_installation(self, installation_id: int) -> dict[str, Any]:
        response = self._client.get(
            f"/app/installations/{installation_id}",
            headers=self._headers(self._jwt()),
        )
        _raise_for_status(response, f"GET installation {installation_id}")
        return response.json()

    def get_installations(self) -> list[dict[str, Any]]:
        response = self._client.get("/app/installations", headers=self._headers(self._jwt()))
        _raise_for_status(response, "GET /app/installations")
        return response.json().get("installations", [])

    def get_installation_repositories(self, installation_id: int) -> list[dict[str, Any]]:
        """List repositories available to an installation.

        Mints a short-lived installation token, then pages through
        ``GET /installation/repositories``. The token stays in memory only.
        """
        token, _ = self.get_installation_token(installation_id)
        repositories: list[dict[str, Any]] = []
        url: str | None = "/installation/repositories?per_page=100"
        while url:
            response = self._client.get(url, headers=self._headers(token))
            _raise_for_status(response, f"GET installation repositories {installation_id}")
            payload = response.json()
            repositories.extend(payload.get("repositories", []))
            url = response.links.get("next", {}).get("url")
        return repositories

    # -- bounded Actions reads (Phase 4) -----------------------------------
    #
    # Paths are built by CIQ from validated numeric IDs and database-stored
    # owner/repo names (URL-quoted by the caller-facing helpers in
    # ``ciq.integrations.github.actions``). Response bodies are read with a
    # hard streaming byte cap; ``Content-Length`` is never trusted.

    def _get_json_bounded(
        self, path: str, *, token: str, max_bytes: int, context: str
    ) -> dict[str, Any]:
        try:
            with self._client.stream(
                "GET", path, headers=self._headers(token), follow_redirects=False
            ) as response:
                _raise_for_status(response, context)
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise GitHubOversizedResponse(
                            f"{context}: response exceeded {max_bytes} bytes"
                        )
                    chunks.append(chunk)
        except httpx.TransportError as exc:
            raise GitHubTransientError(f"{context}: transport failure") from exc
        try:
            payload = json.loads(b"".join(chunks).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise GitHubMalformedResponse(f"{context}: invalid JSON body") from exc
        if not isinstance(payload, dict):
            raise GitHubMalformedResponse(f"{context}: JSON body is not an object")
        return payload

    def get_workflow_run(
        self, *, token: str, owner: str, repo: str, run_id: int, max_bytes: int
    ) -> dict[str, Any]:
        """Fetch one workflow run by validated IDs (no payload URLs trusted)."""

        path = f"/repos/{owner}/{repo}/actions/runs/{run_id}"
        return self._get_json_bounded(
            path, token=token, max_bytes=max_bytes, context="GET workflow run"
        )

    def list_workflow_run_jobs_page(
        self,
        *,
        token: str,
        owner: str,
        repo: str,
        run_id: int,
        attempt: int,
        page: int,
        per_page: int,
        max_bytes: int,
    ) -> dict[str, Any]:
        """Fetch one jobs page for a run attempt using CIQ-built pagination."""

        path = (
            f"/repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt}/jobs"
            f"?per_page={per_page}&page={page}"
        )
        return self._get_json_bounded(
            path, token=token, max_bytes=max_bytes, context="GET workflow run jobs"
        )

    def get_job_logs_redirect(self, *, token: str, owner: str, repo: str, job_id: int) -> str:
        """Return the short-lived signed log URL for a job, without using it.

        The URL is returned to the caller for an immediate bounded download
        only; callers must never persist or log it. Validation of the URL
        shape happens here and again at download time.
        """

        from ciq.integrations.github.actions import validate_signed_log_url

        path = f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs"
        try:
            with self._client.stream(
                "GET", path, headers=self._headers(token), follow_redirects=False
            ) as response:
                _raise_for_status(response, "GET job logs")
                if response.status_code not in (301, 302, 303, 307, 308):
                    raise GitHubInvalidRedirect(
                        f"GET job logs: expected redirect, got {response.status_code}"
                    )
                location = response.headers.get("Location", "")
        except httpx.TransportError as exc:
            raise GitHubTransientError("GET job logs: transport failure") from exc
        return validate_signed_log_url(location)

    def download_signed_archive(
        self, url: str, *, max_bytes: int, timeout: float | None = None
    ) -> bytes:
        """Download a signed log archive with a hard streaming byte cap.

        A fresh client is used so no ``Authorization`` header (or any other
        credential) can leak to the signed-URL host. Redirects are not
        followed: the signed URL itself must answer 200.
        """

        from ciq.integrations.github.actions import validate_signed_log_url

        safe_url = validate_signed_log_url(url)
        try:
            with (
                httpx.Client(
                    timeout=self._timeout if timeout is None else timeout,
                    follow_redirects=False,
                    transport=self._transport,
                ) as client,
                client.stream("GET", safe_url) as response,
            ):
                _raise_for_status(response, "Download job logs")
                if response.status_code != 200:
                    raise GitHubInvalidRedirect(
                        f"Download job logs: unexpected status {response.status_code}"
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise GitHubOversizedResponse(
                            f"Download job logs: archive exceeded {max_bytes} bytes"
                        )
                    chunks.append(chunk)
        except httpx.TransportError as exc:
            raise GitHubTransientError("Download job logs: transport failure") from exc
        return b"".join(chunks)


class GitHubUserClient:
    """Authenticated client for GitHub App user authorization.

    Wraps a short-lived user access token obtained via the web application
    authorization flow. Used to call read-only endpoints on behalf of the
    authenticated GitHub user (e.g. ``/user``, ``/user/installations``).
    """

    def __init__(
        self,
        access_token: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._owns_client = transport is None
        self._client = httpx.Client(
            base_url=GITHUB_API_BASE_URL,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": GITHUB_API_VERSION,
                "User-Agent": "CIQ",
            },
            transport=transport,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get_user(self) -> dict[str, Any]:
        response = self._client.get("/user")
        _raise_for_status(response, "GET /user")
        return response.json()

    def get_user_installations(self) -> list[dict[str, Any]]:
        """List installations the authenticated user can administer."""
        installations: list[dict[str, Any]] = []
        url: str | None = "/user/installations?per_page=100"
        while url:
            response = self._client.get(url)
            _raise_for_status(response, "GET /user/installations")
            payload = response.json()
            installations.extend(payload.get("installations", []))
            url = response.links.get("next", {}).get("url")
        return installations

    def get_installation_repositories(self, installation_id: int) -> list[dict[str, Any]]:
        """List repositories accessible to the given installation."""
        repositories: list[dict[str, Any]] = []
        url: str | None = f"/user/installations/{installation_id}/repositories?per_page=100"
        while url:
            response = self._client.get(url)
            _raise_for_status(response, f"GET user installation repositories {installation_id}")
            payload = response.json()
            repositories.extend(payload.get("repositories", []))
            url = response.links.get("next", {}).get("url")
        return repositories

    def get_repository(self, installation_id: int, repo_id: int) -> dict[str, Any]:
        response = self._client.get(f"/user/installations/{installation_id}/repositories/{repo_id}")
        _raise_for_status(response, f"GET repository {repo_id}")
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
        api_transport: httpx.BaseTransport | None = None,
        oauth_transport: httpx.BaseTransport | None = None,
        *,
        base_url: str = GITHUB_API_BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._app_client = GitHubAppClient(
            app_id, private_key_pem, transport=api_transport, timeout=timeout, base_url=base_url
        )
        self._client_id = client_id
        self._client_secret = client_secret
        self._api_transport = api_transport
        self._owns_oauth_client = oauth_transport is None
        self._oauth_client = httpx.Client(
            base_url=GITHUB_OAUTH_BASE_URL,
            timeout=30.0,
            headers={
                "Accept": "application/json",
                "User-Agent": "CIQ",
            },
            transport=oauth_transport,
        )

    @property
    def app_client(self) -> GitHubAppClient:
        return self._app_client

    def user_client(self, access_token: str) -> GitHubUserClient:
        return GitHubUserClient(access_token, transport=self._api_transport)

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        """Exchange an OAuth authorization code for a user access token.

        The returned mapping may contain ``access_token``, ``refresh_token``,
        ``expires_in`` and ``scope``. GitHub error payloads are converted into
        ``GitHubClientError`` without echoing the secret response body.
        """
        response = self._oauth_client.post(
            "/login/oauth/access_token",
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code == 429:
            raise GitHubRateLimited("Token exchange: rate limited (429)")
        if response.status_code >= 500:
            raise GitHubTransientError(
                f"Token exchange: GitHub server error ({response.status_code})"
            )
        if response.status_code != 200:
            raise GitHubClientError(f"Token exchange failed: {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict):
            raise GitHubClientError("Token exchange returned an unexpected payload")
        if payload.get("error"):
            description = payload.get("error_description") or payload["error"]
            raise GitHubClientError(f"GitHub authorization error: {description}")
        if not payload.get("access_token"):
            raise GitHubClientError("Token exchange response did not contain an access token")
        validate_token_expiries(payload, require=False)
        return payload

    def refresh_user_token(self, refresh_token: str) -> dict[str, Any]:
        """Refresh an expiring user access token.

        GitHub documents these as query parameters on the POST to the OAuth
        token endpoint. A successful response rotates both tokens: the old
        refresh token and old access token stop working immediately. No token
        value is included in an error message or a log line.
        """

        # GitHub documents these parameter names for the token endpoint. They
        # are sent as a form body, not a query string, because HTTP client
        # loggers record the full URL: a query would leak the refresh token
        # and client secret into logs.
        response = self._oauth_client.post(
            "/login/oauth/access_token",
            data={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code == 429:
            raise GitHubRateLimited("Token refresh: rate limited (429)")
        if response.status_code >= 500:
            raise GitHubTransientError(
                f"Token refresh: GitHub server error ({response.status_code})"
            )
        if response.status_code != 200:
            raise GitHubClientError(f"Token refresh failed: {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubClientError("Token refresh returned a non-JSON payload") from exc
        if not isinstance(payload, dict):
            raise GitHubClientError("Token refresh returned an unexpected payload")
        if payload.get("error"):
            raise GitHubClientError(f"GitHub token refresh rejected: {payload['error']}")
        if not payload.get("access_token") or not payload.get("refresh_token"):
            raise GitHubClientError("Token refresh did not rotate both tokens")
        validate_token_expiries(payload, require=True)
        return payload

    def close(self) -> None:
        self._app_client.close()
        if self._owns_oauth_client:
            self._oauth_client.close()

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
            base_url=settings.github_api_base_url,
            timeout=settings.github_request_timeout_seconds,
        )
