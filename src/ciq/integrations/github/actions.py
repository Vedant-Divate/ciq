"""Read-only GitHub Actions metadata parsing for Phase 4 collection.

All identifiers used to build API paths come from validated database rows
(Phase 2 installation mapping / Phase 3 webhook record), never from
webhook payload fields. Parsers here are pure functions over already
byte-capped JSON payloads: they reject malformed shapes with
``GitHubMalformedResponse`` and never trust payload URLs — the stored
``html_url`` is rebuilt canonically from validated IDs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, urlparse

from ciq.domain.types import WorkflowConclusion
from ciq.integrations.github.client import (
    GitHubClientError,
    GitHubInvalidRedirect,
    GitHubMalformedResponse,
)

__all__ = [
    "WorkflowJobMetadata",
    "WorkflowRunMetadata",
    "WorkflowStepMetadata",
    "parse_jobs_page",
    "parse_run_metadata",
    "validate_api_base_url",
    "validate_repo_path",
    "validate_signed_log_url",
]

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_RUN_STATUSES = frozenset({"pending", "queued", "in_progress", "completed", "requested", "waiting"})
_CONCLUSIONS = frozenset(c.value for c in WorkflowConclusion)
_MAX_STEPS_PER_JOB = 500
_MAX_NAME_CHARS = 255


def _malformed(context: str) -> GitHubMalformedResponse:
    return GitHubMalformedResponse(f"{context}: malformed response")


def validate_repo_path(owner: str, repo: str) -> tuple[str, str]:
    """Validate and URL-quote a database-stored owner/repo pair for API paths."""

    if not isinstance(owner, str) or _OWNER_RE.fullmatch(owner) is None:
        raise GitHubClientError("Invalid repository owner for GitHub API path")
    if not isinstance(repo, str) or _REPO_RE.fullmatch(repo) is None or repo in {".", ".."}:
        raise GitHubClientError("Invalid repository name for GitHub API path")
    return quote(owner, safe=""), quote(repo, safe="")


def validate_api_base_url(url: str) -> str:
    """Validate the configured GitHub API base URL (HTTPS, or loopback HTTP)."""

    parsed = urlparse(url)
    if parsed.username or parsed.password:
        raise GitHubClientError("Invalid GitHub API base URL")
    if parsed.scheme == "https" and parsed.hostname:
        return url.rstrip("/")
    if parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS:
        return url.rstrip("/")
    raise GitHubClientError("Invalid GitHub API base URL")


def validate_signed_log_url(url: str) -> str:
    """Validate a short-lived signed log URL obtained from the GitHub API.

    The URL is never logged or persisted by callers. Only HTTPS URLs (or
    loopback HTTP for local test doubles) without embedded credentials are
    accepted; fragments are dropped.
    """

    if not isinstance(url, str) or not url or len(url) > 4096:
        raise GitHubInvalidRedirect("Invalid job log download URL")
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in url):
        raise GitHubInvalidRedirect("Invalid job log download URL")
    parsed = urlparse(url)
    if parsed.username or parsed.password or not parsed.hostname:
        raise GitHubInvalidRedirect("Invalid job log download URL")
    if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in _LOOPBACK_HOSTS):
        pass
    else:
        raise GitHubInvalidRedirect("Invalid job log download URL")
    from urllib.parse import urlunsplit

    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, ""))


def _require_positive_int(value: object, context: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _malformed(context)
    return value


def _require_bounded_name(value: object, context: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_NAME_CHARS:
        raise _malformed(context)
    return value


def _parse_timestamp(value: object, context: str, *, required: bool) -> datetime | None:
    if value is None:
        if required:
            raise _malformed(context)
        return None
    if not isinstance(value, str) or not value:
        raise _malformed(context)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _malformed(context) from exc
    if parsed.tzinfo is None:
        raise _malformed(context)
    return parsed.astimezone(UTC)


def _normalize_status(value: object, context: str) -> str:
    if not isinstance(value, str) or value not in _RUN_STATUSES:
        raise _malformed(context)
    # DB JobStatus/WorkflowStatus only model queued/in_progress/completed.
    if value in {"pending", "requested", "waiting"}:
        return "queued"
    return value


def _normalize_conclusion(value: object, context: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in _CONCLUSIONS:
        raise _malformed(context)
    return value


@dataclass(frozen=True)
class WorkflowRunMetadata:
    github_run_id: int
    workflow_id: int
    workflow_name: str
    status: str
    conclusion: str | None
    run_attempt: int
    event: str
    branch: str
    head_sha: str
    created_at: datetime
    updated_at: datetime
    html_url: str


@dataclass(frozen=True)
class WorkflowStepMetadata:
    number: int
    name: str
    status: str
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None


@dataclass(frozen=True)
class WorkflowJobMetadata:
    github_job_id: int
    name: str
    runner_name: str | None
    status: str
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None
    steps: tuple[WorkflowStepMetadata, ...]


def parse_run_metadata(
    payload: dict, *, owner: str, repo: str, expected_run_id: int
) -> WorkflowRunMetadata:
    """Validate one workflow-run payload and rebuild its canonical URL."""

    if not isinstance(payload, dict):
        raise _malformed("GET workflow run")
    run_id = _require_positive_int(payload.get("id"), "GET workflow run")
    if run_id != expected_run_id:
        raise _malformed("GET workflow run")
    head_sha = payload.get("head_sha")
    if not isinstance(head_sha, str) or _SHA_RE.fullmatch(head_sha) is None:
        raise _malformed("GET workflow run")
    branch = _require_bounded_name(payload.get("head_branch"), "GET workflow run")
    event = _require_bounded_name(payload.get("event"), "GET workflow run")
    quoted_owner, quoted_repo = validate_repo_path(owner, repo)
    created_at = _parse_timestamp(payload.get("created_at"), "GET workflow run", required=True)
    updated_at = _parse_timestamp(payload.get("updated_at"), "GET workflow run", required=True)
    assert created_at is not None and updated_at is not None  # required=True guarantees values
    return WorkflowRunMetadata(
        github_run_id=run_id,
        workflow_id=_require_positive_int(payload.get("workflow_id"), "GET workflow run"),
        workflow_name=_require_bounded_name(payload.get("name"), "GET workflow run"),
        status=_normalize_status(payload.get("status"), "GET workflow run"),
        conclusion=_normalize_conclusion(payload.get("conclusion"), "GET workflow run"),
        run_attempt=_require_positive_int(payload.get("run_attempt", 1), "GET workflow run"),
        event=event,
        branch=branch,
        head_sha=head_sha.lower(),
        created_at=created_at,
        updated_at=updated_at,
        # Rebuilt from validated IDs; the payload html_url is never trusted.
        html_url=f"https://github.com/{quoted_owner}/{quoted_repo}/actions/runs/{run_id}",
    )


def parse_jobs_page(
    payload: dict, *, expected_run_id: int
) -> tuple[tuple[WorkflowJobMetadata, ...], int]:
    """Validate one jobs page payload; return (jobs, total_count)."""

    if not isinstance(payload, dict):
        raise _malformed("GET workflow run jobs")
    total = payload.get("total_count")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        raise _malformed("GET workflow run jobs")
    raw_jobs = payload.get("jobs")
    if not isinstance(raw_jobs, list):
        raise _malformed("GET workflow run jobs")
    jobs: list[WorkflowJobMetadata] = []
    for raw in raw_jobs:
        if not isinstance(raw, dict):
            raise _malformed("GET workflow run jobs")
        # A job belonging to another run indicates an inconsistent response.
        raw_run_id = raw.get("run_id")
        if raw_run_id is not None and raw_run_id != expected_run_id:
            raise _malformed("GET workflow run jobs")
        runner_name = raw.get("runner_name")
        if runner_name is not None:
            runner_name = _require_bounded_name(runner_name, "GET workflow run jobs")
        raw_steps = raw.get("steps") or []
        if not isinstance(raw_steps, list) or len(raw_steps) > _MAX_STEPS_PER_JOB:
            raise _malformed("GET workflow run jobs")
        steps: list[WorkflowStepMetadata] = []
        seen_numbers: set[int] = set()
        for raw_step in raw_steps:
            if not isinstance(raw_step, dict):
                raise _malformed("GET workflow run jobs")
            number = _require_positive_int(raw_step.get("number"), "GET workflow run jobs")
            if number in seen_numbers:
                raise _malformed("GET workflow run jobs")
            seen_numbers.add(number)
            steps.append(
                WorkflowStepMetadata(
                    number=number,
                    name=_require_bounded_name(raw_step.get("name"), "GET workflow run jobs"),
                    status=_normalize_status(raw_step.get("status"), "GET workflow run jobs"),
                    conclusion=_normalize_conclusion(
                        raw_step.get("conclusion"), "GET workflow run jobs"
                    ),
                    started_at=_parse_timestamp(
                        raw_step.get("started_at"), "GET workflow run jobs", required=False
                    ),
                    completed_at=_parse_timestamp(
                        raw_step.get("completed_at"), "GET workflow run jobs", required=False
                    ),
                )
            )
        jobs.append(
            WorkflowJobMetadata(
                github_job_id=_require_positive_int(raw.get("id"), "GET workflow run jobs"),
                name=_require_bounded_name(raw.get("name"), "GET workflow run jobs"),
                runner_name=runner_name,
                status=_normalize_status(raw.get("status"), "GET workflow run jobs"),
                conclusion=_normalize_conclusion(raw.get("conclusion"), "GET workflow run jobs"),
                started_at=_parse_timestamp(
                    raw.get("started_at"), "GET workflow run jobs", required=False
                ),
                completed_at=_parse_timestamp(
                    raw.get("completed_at"), "GET workflow run jobs", required=False
                ),
                steps=tuple(steps),
            )
        )
    return tuple(jobs), total
