"""GitHub client behaviour against mocked HTTP responses (Phase 2).

The client is exercised with ``httpx.MockTransport`` so no network call and
no real credential is ever used. These tests cover the token exchange, the
App JWT/installation-token flow, pagination and the error mapping.
"""

from __future__ import annotations

import httpx
import pytest

from ciq.integrations.github.client import (
    GitHubClientError,
    GitHubNotFound,
    GitHubRateLimited,
    GitHubTransientError,
    GitHubUnauthorized,
)

REPOSITORY_PAYLOAD = {
    "id": 555001,
    "name": "ciq-phase0-spike",
    "full_name": "Vedant-Divate/ciq-phase0-spike",
    "private": False,
    "default_branch": "main",
    "owner": {"login": "Vedant-Divate"},
}

INSTALLATION_PAYLOAD = {
    "id": 187882769,
    "app_id": 6009287,
    "account": {"login": "Vedant-Divate", "id": 1, "type": "User"},
    "target_type": "User",
    "repository_selection": "selected",
    "permissions": {"metadata": "read", "actions": "read"},
}


def test_exchange_code_returns_the_user_access_token(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/login/oauth/access_token"
        return httpx.Response(
            200,
            json={
                "access_token": "gho_fake_user_token",
                "token_type": "bearer",
                "scope": "read:user",
            },
        )

    client = github_client_factory(handler)

    payload = client.exchange_code("code-123", "http://localhost:8000/api/auth/github/callback")

    assert payload["access_token"] == "gho_fake_user_token"
    assert payload["scope"] == "read:user"


def test_exchange_code_rejects_github_error_payload(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"error": "bad_verification_code", "error_description": "The code is incorrect."},
        )

    client = github_client_factory(handler)

    with pytest.raises(GitHubClientError, match=r"bad_verification_code|The code is incorrect"):
        client.exchange_code("wrong", "http://localhost:8000/api/auth/github/callback")


def test_exchange_code_treats_server_error_as_transient(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    client = github_client_factory(handler)

    with pytest.raises(GitHubTransientError):
        client.exchange_code("code", "http://localhost:8000/api/auth/github/callback")


def test_installation_token_is_minted_and_repositories_are_paginated(
    github_client_factory,
) -> None:
    seen_tokens: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                201,
                json={"token": "ghs_fake_installation_token", "expires_at": 1893456000},
            )
        if request.url.path == "/installation/repositories":
            seen_tokens.append(request.headers["Authorization"])
            if request.url.params.get("page") == "2":
                return httpx.Response(200, json={"repositories": [{"id": 555002}]})
            return httpx.Response(
                200,
                json={"repositories": [REPOSITORY_PAYLOAD]},
                headers={
                    "Link": (
                        "<https://api.github.com/installation/repositories"
                        '?per_page=100&page=2>; rel="next"'
                    )
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})

    client = github_client_factory(handler)

    repositories = client.app_client.get_installation_repositories(187882769)

    assert [repo["id"] for repo in repositories] == [555001, 555002]
    assert seen_tokens and all(
        token == "Bearer ghs_fake_installation_token" for token in seen_tokens
    )


def test_installation_token_accepts_github_iso_expiry(github_client_factory) -> None:
    """GitHub returns expires_at as an ISO 8601 string, not an epoch integer."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/access_tokens"):
            return httpx.Response(
                201,
                json={
                    "token": "ghs_fake_installation_token",
                    "expires_at": "2026-12-03T05:38:23Z",
                },
            )
        if request.url.path == "/installation/repositories":
            return httpx.Response(200, json={"repositories": [REPOSITORY_PAYLOAD]})
        return httpx.Response(404, json={"message": "Not Found"})

    client = github_client_factory(handler)

    token, expires_at = client.app_client.get_installation_token(187882769)
    repositories = client.app_client.get_installation_repositories(187882769)

    assert token == "ghs_fake_installation_token"
    assert expires_at > 0
    assert [repo["id"] for repo in repositories] == [REPOSITORY_PAYLOAD["id"]]


def test_user_installations_are_paginated(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(
                200,
                json={"installations": [{**INSTALLATION_PAYLOAD, "id": 2}]},
            )
        return httpx.Response(
            200,
            json={"installations": [INSTALLATION_PAYLOAD]},
            headers={
                "Link": (
                    '<https://api.github.com/user/installations?per_page=100&page=2>; rel="next"'
                )
            },
        )

    client = github_client_factory(handler)
    user_client = client.user_client("gho_fake_user_token")

    installations = user_client.get_user_installations()

    assert [installation["id"] for installation in installations] == [187882769, 2]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, GitHubUnauthorized),
        (403, GitHubUnauthorized),
        (404, GitHubNotFound),
        (429, GitHubRateLimited),
        (500, GitHubTransientError),
    ],
)
def test_github_errors_are_mapped_to_typed_exceptions(
    github_client_factory,
    status: int,
    expected: type[Exception],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"message": "nope"})

    client = github_client_factory(handler)
    user_client = client.user_client("gho_fake_user_token")

    with pytest.raises(expected):
        user_client.get_user()
