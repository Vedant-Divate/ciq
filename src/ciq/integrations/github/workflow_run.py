"""Strict parsing for GitHub ``workflow_run.completed`` webhook payloads.

Webhook bytes have already passed HMAC verification when this module runs,
but every field is still treated as untrusted. Only the minimal metadata
CIQ stores is extracted; no raw payload, repository name from the payload, or
arbitrary URL is retained as an authorization input.

Error messages contain only the offending field name, never a field value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from ciq.domain.types import WorkflowConclusion, WorkflowStatus

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_MAX_TEXT = 255
_MAX_URL = 2048


class WorkflowRunPayloadError(ValueError):
    """A required workflow-run field is missing or malformed."""

    def __init__(self, field: str) -> None:
        super().__init__(f"Invalid webhook field: {field}")
        self.field = field


@dataclass(frozen=True)
class WorkflowRunCompletedEvent:
    """Validated minimal metadata from one completed workflow run."""

    installation_id: int
    github_repository_id: int
    github_run_id: int
    run_attempt: int
    workflow_id: int
    workflow_name: str
    event_name: str
    branch: str
    head_sha: str
    status: WorkflowStatus
    conclusion: WorkflowConclusion
    created_at: datetime
    updated_at: datetime
    html_url: str


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WorkflowRunPayloadError(field)
    return value


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise WorkflowRunPayloadError(field)
    return value


def _bounded_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise WorkflowRunPayloadError(field)
    cleaned = value.strip()
    if not cleaned or len(cleaned) > _MAX_TEXT:
        raise WorkflowRunPayloadError(field)
    return cleaned


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise WorkflowRunPayloadError(field)
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise WorkflowRunPayloadError(field) from exc
    if parsed.tzinfo is None:
        raise WorkflowRunPayloadError(field)
    return parsed.astimezone(UTC)


def _html_url(value: Any, github_run_id: int) -> str:
    if not isinstance(value, str) or not value or len(value) > _MAX_URL:
        raise WorkflowRunPayloadError("workflow_run.html_url")
    parsed = urlparse(value)
    parts = [part for part in parsed.path.split("/") if part]
    if (
        parsed.scheme != "https"
        or parsed.hostname != "github.com"
        or parsed.query
        or parsed.fragment
        or len(parts) != 5
        or parts[2:4] != ["actions", "runs"]
        or parts[4] != str(github_run_id)
    ):
        raise WorkflowRunPayloadError("workflow_run.html_url")
    return value


def parse_workflow_run_completed(payload: dict[str, Any]) -> WorkflowRunCompletedEvent:
    """Validate and extract the fields persisted for a completed run."""

    installation = _mapping(payload.get("installation"), "installation.id")
    installation_id = _positive_int(installation.get("id"), "installation.id")

    repository = _mapping(payload.get("repository"), "repository.id")
    github_repository_id = _positive_int(repository.get("id"), "repository.id")

    run = _mapping(payload.get("workflow_run"), "workflow_run.id")
    github_run_id = _positive_int(run.get("id"), "workflow_run.id")
    run_attempt = _positive_int(run.get("run_attempt"), "workflow_run.run_attempt")
    workflow_id = _positive_int(run.get("workflow_id"), "workflow_run.workflow_id")
    workflow_name = _bounded_text(run.get("name"), "workflow_run.name")
    event_name = _bounded_text(run.get("event"), "workflow_run.event")
    branch = _bounded_text(run.get("head_branch"), "workflow_run.head_branch")

    head_sha = run.get("head_sha")
    if not isinstance(head_sha, str) or not _SHA_RE.fullmatch(head_sha):
        raise WorkflowRunPayloadError("workflow_run.head_sha")

    status_value = run.get("status")
    try:
        status = WorkflowStatus(status_value)
    except (TypeError, ValueError) as exc:
        raise WorkflowRunPayloadError("workflow_run.status") from exc
    if status is not WorkflowStatus.COMPLETED:
        raise WorkflowRunPayloadError("workflow_run.status")

    conclusion_value = run.get("conclusion")
    try:
        conclusion = WorkflowConclusion(conclusion_value)
    except (TypeError, ValueError) as exc:
        raise WorkflowRunPayloadError("workflow_run.conclusion") from exc

    return WorkflowRunCompletedEvent(
        installation_id=installation_id,
        github_repository_id=github_repository_id,
        github_run_id=github_run_id,
        run_attempt=run_attempt,
        workflow_id=workflow_id,
        workflow_name=workflow_name,
        event_name=event_name,
        branch=branch,
        head_sha=head_sha,
        status=status,
        conclusion=conclusion,
        created_at=_timestamp(run.get("created_at"), "workflow_run.created_at"),
        updated_at=_timestamp(run.get("updated_at"), "workflow_run.updated_at"),
        html_url=_html_url(run.get("html_url"), github_run_id),
    )
