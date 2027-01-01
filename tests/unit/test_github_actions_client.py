"""Bounded GitHub Actions client/parser tests (Phase 4, mocked HTTP only)."""

from __future__ import annotations

import httpx
import pytest

from ciq.integrations.github.actions import (
    parse_jobs_page,
    parse_run_metadata,
    validate_repo_path,
    validate_signed_log_url,
)
from ciq.integrations.github.client import (
    GitHubClientError,
    GitHubInvalidRedirect,
    GitHubMalformedResponse,
    GitHubNotFound,
    GitHubOversizedResponse,
    GitHubRateLimited,
    GitHubTransientError,
    GitHubUnauthorized,
)

OWNER = "Vedant-Divate"
REPO = "ciq-phase0-spike"
RUN_ID = 987654321
SHA = "a" * 40


def _run_payload(**overrides):
    payload = {
        "id": RUN_ID,
        "workflow_id": 424242,
        "name": "CI",
        "status": "completed",
        "conclusion": "failure",
        "run_attempt": 2,
        "head_branch": "main",
        "head_sha": SHA,
        "event": "push",
        "created_at": "2026-12-30T10:00:00Z",
        "updated_at": "2026-12-30T10:05:00Z",
        "html_url": "https://evil.example/phish",
    }
    payload.update(overrides)
    return payload


def _jobs_payload(**overrides):
    payload = {
        "total_count": 1,
        "jobs": [
            {
                "id": 555,
                "run_id": RUN_ID,
                "name": "test (3.12)",
                "status": "completed",
                "conclusion": "failure",
                "runner_name": "GitHub Actions 1001",
                "started_at": "2026-12-30T10:00:30Z",
                "completed_at": "2026-12-30T10:04:30Z",
                "steps": [
                    {
                        "number": 1,
                        "name": "Run tests",
                        "status": "completed",
                        "conclusion": "failure",
                        "started_at": "2026-12-30T10:01:00Z",
                        "completed_at": "2026-12-30T10:04:00Z",
                    }
                ],
            }
        ],
    }
    payload.update(overrides)
    return payload


# -- parsers ---------------------------------------------------------------


def test_parse_run_metadata_valid_and_rebuilds_url() -> None:
    meta = parse_run_metadata(_run_payload(), owner=OWNER, repo=REPO, expected_run_id=RUN_ID)
    assert meta.github_run_id == RUN_ID
    assert meta.workflow_id == 424242
    assert meta.conclusion == "failure"
    assert meta.run_attempt == 2
    # Payload html_url is never trusted; canonical URL is rebuilt from IDs.
    assert meta.html_url == f"https://github.com/{OWNER}/{REPO}/actions/runs/{RUN_ID}"


@pytest.mark.parametrize(
    "overrides",
    [
        {"id": RUN_ID + 1},
        {"head_sha": "not-a-sha"},
        {"conclusion": "exploded"},
        {"status": "teleported"},
        {"created_at": "2026-12-30T10:00:00"},  # naive timestamp
        {"name": ""},
        {"workflow_id": 0},
        {"workflow_id": True},
    ],
)
def test_parse_run_metadata_rejects_malformed(overrides) -> None:
    with pytest.raises(GitHubMalformedResponse):
        parse_run_metadata(
            _run_payload(**overrides), owner=OWNER, repo=REPO, expected_run_id=RUN_ID
        )


def test_parse_jobs_page_valid() -> None:
    jobs, total = parse_jobs_page(_jobs_payload(), expected_run_id=RUN_ID)
    assert total == 1
    assert jobs[0].github_job_id == 555
    assert jobs[0].steps[0].number == 1
    assert jobs[0].steps[0].conclusion == "failure"


def test_parse_jobs_page_rejects_foreign_run_and_duplicate_steps() -> None:
    foreign = _jobs_payload()
    foreign["jobs"][0]["run_id"] = RUN_ID + 9
    with pytest.raises(GitHubMalformedResponse):
        parse_jobs_page(foreign, expected_run_id=RUN_ID)

    dup = _jobs_payload()
    dup["jobs"][0]["steps"] = dup["jobs"][0]["steps"] * 2
    with pytest.raises(GitHubMalformedResponse):
        parse_jobs_page(dup, expected_run_id=RUN_ID)


def test_validate_repo_path_quotes_and_rejects() -> None:
    assert validate_repo_path("octocat", "hello.world") == ("octocat", "hello.world")
    for owner, repo in [("-bad", "repo"), ("a b", "repo"), ("octocat", ".."), ("octocat", "a/b")]:
        with pytest.raises(GitHubClientError):
            validate_repo_path(owner, repo)


@pytest.mark.parametrize(
    "url",
    [
        "https://signed.example/logs.zip?sig=abc",
        "http://127.0.0.1:9999/logs.zip?sig=abc",
    ],
)
def test_validate_signed_log_url_accepts(url) -> None:
    assert validate_signed_log_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://signed.example/logs.zip",
        "https://user:pass@signed.example/logs.zip",
        "/relative/logs.zip",
        "javascript:alert(1)",
        "",
        "https://signed.example/logs.zip#frag ok",
    ],
)
def test_validate_signed_log_url_rejects(url) -> None:
    with pytest.raises(GitHubInvalidRedirect):
        validate_signed_log_url(url)


def test_validate_signed_log_url_drops_fragment() -> None:
    assert (
        validate_signed_log_url("https://s.example/a.zip?x=1#frag") == "https://s.example/a.zip?x=1"
    )


# -- bounded HTTP client ----------------------------------------------------


def _app_client(github_client_factory, handler):
    return github_client_factory(handler).app_client


def test_get_workflow_run_bounded_and_token_sent(github_client_factory) -> None:
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization", "")
        seen["path"] = request.url.path
        return httpx.Response(200, json=_run_payload())

    client = _app_client(github_client_factory, handler)
    payload = client.get_workflow_run(
        token="ghs_fake", owner=OWNER, repo=REPO, run_id=RUN_ID, max_bytes=100_000
    )
    assert payload["id"] == RUN_ID
    assert seen["auth"] == "Bearer ghs_fake"
    assert seen["path"] == f"/repos/{OWNER}/{REPO}/actions/runs/{RUN_ID}"


def test_get_workflow_run_oversized_rejected(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_run_payload())

    client = _app_client(github_client_factory, handler)
    with pytest.raises(GitHubOversizedResponse):
        client.get_workflow_run(token="t", owner=OWNER, repo=REPO, run_id=RUN_ID, max_bytes=32)


@pytest.mark.parametrize(
    ("status", "headers", "exc_type"),
    [
        (404, {}, GitHubNotFound),
        (401, {}, GitHubUnauthorized),
        (403, {}, GitHubUnauthorized),
        (500, {}, GitHubTransientError),
    ],
)
def test_error_mapping(github_client_factory, status, headers, exc_type) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers=headers, text="nope")

    client = _app_client(github_client_factory, handler)
    with pytest.raises(exc_type):
        client.get_workflow_run(token="t", owner=OWNER, repo=REPO, run_id=RUN_ID, max_bytes=1000)


def test_rate_limit_with_retry_after(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"Retry-After": "30"}, text="slow down")

    client = _app_client(github_client_factory, handler)
    with pytest.raises(GitHubRateLimited) as excinfo:
        client.get_workflow_run(token="t", owner=OWNER, repo=REPO, run_id=RUN_ID, max_bytes=1000)
    assert excinfo.value.retry_after == 30.0


def test_rate_limit_429_and_remaining_zero(github_client_factory) -> None:
    for status, headers in [(429, {}), (403, {"x-ratelimit-remaining": "0"})]:

        def handler(request: httpx.Request, _s=status, _h=headers) -> httpx.Response:
            return httpx.Response(_s, headers=_h, text="limited")

        client = _app_client(github_client_factory, handler)
        with pytest.raises(GitHubRateLimited):
            client.get_workflow_run(
                token="t", owner=OWNER, repo=REPO, run_id=RUN_ID, max_bytes=1000
            )


def test_job_logs_redirect_and_signed_download_without_auth(github_client_factory) -> None:
    seen_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/logs"):
            return httpx.Response(
                302, headers={"Location": "https://signed.example/logs.zip?sig=abc"}
            )
        seen_auth.append(request.headers.get("Authorization", ""))
        return httpx.Response(200, content=b"PK\x03\x04fake-archive")

    client = _app_client(github_client_factory, handler)
    url = client.get_job_logs_redirect(token="secret-token", owner=OWNER, repo=REPO, job_id=555)
    assert url == "https://signed.example/logs.zip?sig=abc"
    # The signed URL is used immediately, without the installation token.
    data = client.download_signed_archive(url, max_bytes=1000)
    assert data == b"PK\x03\x04fake-archive"
    assert seen_auth == [""]


def test_job_logs_redirect_missing_or_unsafe(github_client_factory) -> None:
    def no_redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not a redirect")

    client = _app_client(github_client_factory, no_redirect)
    with pytest.raises(GitHubInvalidRedirect):
        client.get_job_logs_redirect(token="t", owner=OWNER, repo=REPO, job_id=555)

    def bad_location(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://insecure.example/logs.zip"})

    client = _app_client(github_client_factory, bad_location)
    with pytest.raises(GitHubInvalidRedirect):
        client.get_job_logs_redirect(token="t", owner=OWNER, repo=REPO, job_id=555)


def test_signed_download_oversized_rejected(github_client_factory) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 5000)

    client = _app_client(github_client_factory, handler)
    with pytest.raises(GitHubOversizedResponse):
        client.download_signed_archive("https://signed.example/a.zip", max_bytes=1024)
