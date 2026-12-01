"""Unit tests for CIQ domain enums, types, and state transitions.

No external infrastructure required. These tests must pass without a running
database, Redis, GitHub App, or AI provider.
"""

from __future__ import annotations

from ciq.domain.types import (
    DiagnosisStatus,
    EvidenceSource,
    FailureCategory,
    FeedbackVerdict,
    IngestionState,
    JobStatus,
    RetentionState,
    RunDiagnosisState,
    StepStatus,
    SupportLevel,
    WorkflowConclusion,
    WorkflowStatus,
    is_valid_transition,
    now_utc,
    terminal_states,
)


def test_workflow_status_members() -> None:
    assert {m.value for m in WorkflowStatus} == {
        "pending",
        "queued",
        "in_progress",
        "completed",
    }


def test_workflow_conclusion_members() -> None:
    assert {m.value for m in WorkflowConclusion} == {
        "success",
        "failure",
        "neutral",
        "cancelled",
        "skipped",
        "timed_out",
        "action_required",
    }


def test_job_status_members() -> None:
    assert {m.value for m in JobStatus} == {
        "queued",
        "in_progress",
        "completed",
    }


def test_step_status_members() -> None:
    assert {m.value for m in StepStatus} == {"pending", "in_progress", "completed"}


def test_failure_category_members() -> None:
    expected = {
        "TEST_FAILURE",
        "DEPENDENCY",
        "COMPILE_TYPE_LINT",
        "CONFIG_ENV",
        "PERMISSION_AUTH",
        "NETWORK_SERVICE",
        "TIMEOUT_RESOURCE",
        "RUNNER_ENVIRONMENT",
        "CONTAINER_BUILD",
        "FLAKY_INTERMITTENT",
        "WORKFLOW_CONFIGURATION",
        "CANCELLED_SKIPPED",
        "UNKNOWN",
    }
    assert {m.value for m in FailureCategory} == expected
    # UNKNOWN is a valid result
    assert FailureCategory.UNKNOWN.value == "UNKNOWN"


def test_ingestion_state_members() -> None:
    normal = {
        "received",
        "queued",
        "fetching_metadata",
        "fetching_logs",
        "redacting",
        "parsing",
        "retrieving",
        "diagnosing",
        "validating_evidence",
        "complete",
    }
    error = {
        "ignored",
        "logs_unavailable",
        "permission_required",
        "rate_limited",
        "model_unavailable",
        "failed",
    }
    assert {m.value for m in IngestionState} == normal | error


def test_diagnosis_status_members() -> None:
    assert {m.value for m in DiagnosisStatus} == {
        "diagnosed",
        "insufficient_evidence",
        "logs_unavailable",
        "model_unavailable",
        "analysis_error",
    }


def test_support_level_members() -> None:
    assert {m.value for m in SupportLevel} == {
        "strong",
        "moderate",
        "weak",
        "insufficient",
    }


def test_evidence_source_members() -> None:
    assert {m.value for m in EvidenceSource} == {
        "job_log",
        "commit_diff",
        "workflow_metadata",
        "historical_run",
    }


def test_feedback_verdict_members() -> None:
    assert {m.value for m in FeedbackVerdict} == {
        "helpful",
        "partly_correct",
        "incorrect",
        "not_sure",
    }


def test_retention_state_members() -> None:
    assert {m.value for m in RetentionState} == {
        "active",
        "scheduled_for_deletion",
        "deleted",
    }


def test_valid_normal_transitions() -> None:
    sequence = [
        (IngestionState.RECEIVED, IngestionState.QUEUED),
        (IngestionState.QUEUED, IngestionState.FETCHING_METADATA),
        (IngestionState.FETCHING_METADATA, IngestionState.FETCHING_LOGS),
        (IngestionState.FETCHING_LOGS, IngestionState.REDACTING),
        (IngestionState.REDACTING, IngestionState.PARSING),
        (IngestionState.PARSING, IngestionState.RETRIEVING),
        (IngestionState.RETRIEVING, IngestionState.DIAGNOSING),
        (IngestionState.DIAGNOSING, IngestionState.VALIDATING_EVIDENCE),
        (IngestionState.VALIDATING_EVIDENCE, IngestionState.COMPLETE),
    ]
    for current, nxt in sequence:
        assert is_valid_transition(current, nxt), f"{current} -> {nxt}"


def test_illegal_transitions_rejected() -> None:
    illegal = [
        (IngestionState.COMPLETE, IngestionState.QUEUED),
        (IngestionState.COMPLETE, IngestionState.FETCHING_METADATA),
        (IngestionState.FAILED, IngestionState.DIAGNOSING),
        (IngestionState.RECEIVED, IngestionState.DIAGNOSING),
        (IngestionState.IGNORED, IngestionState.COMPLETE),
        (IngestionState.VALIDATING_EVIDENCE, IngestionState.RECEIVED),
        (IngestionState.RETRIEVING, IngestionState.REDACTING),
    ]
    for current, nxt in illegal:
        assert not is_valid_transition(current, nxt), f"{current} -> {nxt} should be illegal"


def test_terminal_states() -> None:
    terms = terminal_states()
    assert IngestionState.COMPLETE in terms
    assert IngestionState.FAILED in terms
    assert IngestionState.IGNORED in terms
    assert IngestionState.LOGS_UNAVAILABLE in terms
    assert IngestionState.PERMISSION_REQUIRED in terms
    assert IngestionState.RATE_LIMITED in terms
    assert IngestionState.MODEL_UNAVAILABLE in terms
    # Non-terminal states must not be terminal
    assert IngestionState.RECEIVED not in terms
    assert IngestionState.DIAGNOSING not in terms


def test_run_diagnosis_state_roundtrip() -> None:
    state = RunDiagnosisState(
        status=DiagnosisStatus.INSUFFICIENT_EVIDENCE,
        primary_category=None,
        support_level=None,
    )
    assert state.status == DiagnosisStatus.INSUFFICIENT_EVIDENCE
    assert state.primary_category is None

    state2 = RunDiagnosisState(
        status=DiagnosisStatus.DIAGNOSED,
        primary_category=FailureCategory.DEPENDENCY,
        support_level=SupportLevel.MODERATE,
    )
    assert state2.primary_category == FailureCategory.DEPENDENCY
    assert state2.support_level == SupportLevel.MODERATE


def test_now_utc_is_aware() -> None:
    dt = now_utc()
    assert dt.tzinfo is not None
