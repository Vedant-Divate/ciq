"""Pure domain types and enums for CIQ.

This module contains no FastAPI, SQLAlchemy, Redis, GitHub SDK, HTTP client, or
frontend imports. It is independently importable and testable without any
external service.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field

__all__ = [
    "DiagnosisStatus",
    "EvidenceSource",
    "FailureCategory",
    "FeedbackVerdict",
    "GitHubNumericId",
    "IngestionState",
    "JobStatus",
    "RetentionState",
    "RunDiagnosisState",
    "StepStatus",
    "SupportLevel",
    "UtcDateTime",
    "WorkflowConclusion",
    "WorkflowStatus",
]


class WorkflowStatus(StrEnum):
    """Lifecycle status of a GitHub Actions workflow run."""

    PENDING = "pending"
    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class WorkflowConclusion(StrEnum):
    """Final conclusion of a completed GitHub Actions workflow run."""

    SUCCESS = "success"
    FAILURE = "failure"
    NEUTRAL = "neutral"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"
    TIMED_OUT = "timed_out"
    ACTION_REQUIRED = "action_required"


class JobStatus(StrEnum):
    """Lifecycle status of a workflow job."""

    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class StepStatus(StrEnum):
    """Lifecycle status of a workflow step."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class FailureCategory(StrEnum):
    """Versioned failure taxonomy `ciq-failure-taxonomy-v1`.

    A category describes the best-supported primary cause family, not a
    guaranteed cause. Multiple independent failure causes may exist for one
    run.
    """

    TEST_FAILURE = "TEST_FAILURE"
    DEPENDENCY = "DEPENDENCY"
    COMPILE_TYPE_LINT = "COMPILE_TYPE_LINT"
    CONFIG_ENV = "CONFIG_ENV"
    PERMISSION_AUTH = "PERMISSION_AUTH"
    NETWORK_SERVICE = "NETWORK_SERVICE"
    TIMEOUT_RESOURCE = "TIMEOUT_RESOURCE"
    RUNNER_ENVIRONMENT = "RUNNER_ENVIRONMENT"
    CONTAINER_BUILD = "CONTAINER_BUILD"
    FLAKY_INTERMITTENT = "FLAKY_INTERMITTENT"
    WORKFLOW_CONFIGURATION = "WORKFLOW_CONFIGURATION"
    CANCELLED_SKIPPED = "CANCELLED_SKIPPED"
    UNKNOWN = "UNKNOWN"


class IngestionState(StrEnum):
    """State of ingestion for a workflow run (metadata/log/evidence pipeline)."""

    RECEIVED = "received"
    QUEUED = "queued"
    FETCHING_METADATA = "fetching_metadata"
    FETCHING_LOGS = "fetching_logs"
    REDACTING = "redacting"
    PARSING = "parsing"
    RETRIEVING = "retrieving"
    DIAGNOSING = "diagnosing"
    VALIDATING_EVIDENCE = "validating_evidence"
    COMPLETE = "complete"

    IGNORED = "ignored"
    LOGS_UNAVAILABLE = "logs_unavailable"
    PERMISSION_REQUIRED = "permission_required"
    RATE_LIMITED = "rate_limited"
    MODEL_UNAVAILABLE = "model_unavailable"
    FAILED = "failed"


class DiagnosisStatus(StrEnum):
    """Status of a diagnosis result."""

    DIAGNOSED = "diagnosed"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    LOGS_UNAVAILABLE = "logs_unavailable"
    MODEL_UNAVAILABLE = "model_unavailable"
    ANALYSIS_ERROR = "analysis_error"


class SupportLevel(StrEnum):
    """Application heuristic evidence strength; not a calibrated probability."""

    STRONG = "strong"
    MODERATE = "moderate"
    WEAK = "weak"
    INSUFFICIENT = "insufficient"


class EvidenceSource(StrEnum):
    """Source type of an evidence chunk."""

    JOB_LOG = "job_log"
    COMMIT_DIFF = "commit_diff"
    WORKFLOW_METADATA = "workflow_metadata"
    HISTORICAL_RUN = "historical_run"


class FeedbackVerdict(StrEnum):
    """Human feedback verdict on a diagnosis."""

    HELPFUL = "helpful"
    PARTLY_CORRECT = "partly_correct"
    INCORRECT = "incorrect"
    NOT_SURE = "not_sure"


class RetentionState(StrEnum):
    """Retention lifecycle state for workspace-owned data."""

    ACTIVE = "active"
    SCHEDULED_FOR_DELETION = "scheduled_for_deletion"
    DELETED = "deleted"


# Type aliases for clarity at domain boundaries.

GitHubNumericId = Annotated[int, Field(ge=1, description="GitHub numeric identifier")]
UtcDateTime = Annotated[datetime, Field(description="UTC-aware timestamp")]


class RunDiagnosisState(BaseModel):
    """Domain-level diagnosis outcome tied to a run."""

    status: DiagnosisStatus
    primary_category: FailureCategory | None = None
    support_level: SupportLevel | None = None


# Transition map: state -> set of next allowed states.
# Normal forward sequence plus documented error branches.
# Terminal states map to an empty frozenset.
_INGESTION_TRANSITIONS: dict[IngestionState, frozenset[IngestionState]] = {
    IngestionState.RECEIVED: frozenset(
        {
            IngestionState.QUEUED,
            IngestionState.IGNORED,
        }
    ),
    IngestionState.QUEUED: frozenset(
        {
            IngestionState.FETCHING_METADATA,
            IngestionState.FAILED,
        }
    ),
    IngestionState.FETCHING_METADATA: frozenset(
        {
            IngestionState.FETCHING_LOGS,
            IngestionState.PERMISSION_REQUIRED,
            IngestionState.RATE_LIMITED,
            IngestionState.FAILED,
        }
    ),
    IngestionState.FETCHING_LOGS: frozenset(
        {
            IngestionState.REDACTING,
            IngestionState.LOGS_UNAVAILABLE,
            IngestionState.PERMISSION_REQUIRED,
            IngestionState.RATE_LIMITED,
            IngestionState.FAILED,
        }
    ),
    IngestionState.REDACTING: frozenset(
        {
            IngestionState.PARSING,
            IngestionState.LOGS_UNAVAILABLE,
            IngestionState.FAILED,
        }
    ),
    IngestionState.PARSING: frozenset(
        {
            IngestionState.RETRIEVING,
            IngestionState.LOGS_UNAVAILABLE,
            IngestionState.FAILED,
        }
    ),
    IngestionState.RETRIEVING: frozenset(
        {
            IngestionState.DIAGNOSING,
            IngestionState.LOGS_UNAVAILABLE,
            IngestionState.MODEL_UNAVAILABLE,
            IngestionState.FAILED,
        }
    ),
    IngestionState.DIAGNOSING: frozenset(
        {
            IngestionState.VALIDATING_EVIDENCE,
            IngestionState.MODEL_UNAVAILABLE,
            IngestionState.FAILED,
        }
    ),
    IngestionState.VALIDATING_EVIDENCE: frozenset(
        {
            IngestionState.COMPLETE,
            IngestionState.FAILED,
        }
    ),
    # Terminal states: no outgoing transitions.
    IngestionState.COMPLETE: frozenset(),
    IngestionState.IGNORED: frozenset(),
    IngestionState.LOGS_UNAVAILABLE: frozenset(),
    IngestionState.PERMISSION_REQUIRED: frozenset(),
    IngestionState.RATE_LIMITED: frozenset(),
    IngestionState.MODEL_UNAVAILABLE: frozenset(),
    IngestionState.FAILED: frozenset(),
}


def is_valid_transition(current: IngestionState, next_state: IngestionState) -> bool:
    """Return True if ``next_state`` is reachable from ``current``."""
    return next_state in _INGESTION_TRANSITIONS.get(current, frozenset())


def terminal_states() -> frozenset[IngestionState]:
    """Return the set of terminal ingestion states."""
    return frozenset(
        state for state, next_states in _INGESTION_TRANSITIONS.items() if not next_states
    )


def now_utc() -> datetime:
    """Return the current UTC-aware timestamp."""
    return datetime.now(UTC)
