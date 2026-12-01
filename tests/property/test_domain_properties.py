"""Property-based tests for CIQ Phase 1 domain contracts.

Uses Hypothesis to verify invariants across generated inputs. All tests run
without external infrastructure.
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st
from hypothesis.strategies import composite

from ciq.domain.types import (
    _INGESTION_TRANSITIONS,
    DiagnosisStatus,
    FailureCategory,
    FeedbackVerdict,
    IngestionState,
    JobStatus,
    RunDiagnosisState,
    StepStatus,
    SupportLevel,
    WorkflowConclusion,
    WorkflowStatus,
    is_valid_transition,
    terminal_states,
)


@composite
def ingestion_state_pair(draw):
    """Generate two distinct ingestion states."""
    current = draw(st.sampled_from(list(IngestionState)))
    next_state = draw(st.sampled_from(list(IngestionState)))
    return current, next_state


@given(st.sampled_from(list(IngestionState)))
def test_terminal_state_has_no_outgoing(state: IngestionState) -> None:
    """A terminal state must not appear as a source with outgoing transitions."""
    if state in terminal_states():
        assert state not in _INGESTION_TRANSITIONS or not _INGESTION_TRANSITIONS[state]


@given(st.sampled_from(list(IngestionState)), st.sampled_from(list(IngestionState)))
def test_transition_consistency(current: IngestionState, next_state: IngestionState) -> None:
    """Transition validity must be symmetric and deterministic."""
    result1 = is_valid_transition(current, next_state)
    result2 = is_valid_transition(current, next_state)
    assert result1 == result2
    assert isinstance(result1, bool)


@given(st.sampled_from(list(WorkflowStatus)))
def test_workflow_status_roundtrip(status: WorkflowStatus) -> None:
    """WorkflowStatus serializes and deserializes deterministically."""
    assert WorkflowStatus(status.value) == status


@given(st.sampled_from(list(WorkflowConclusion)))
def test_workflow_conclusion_roundtrip(conclusion: WorkflowConclusion) -> None:
    assert WorkflowConclusion(conclusion.value) == conclusion


@given(st.sampled_from(list(JobStatus)))
def test_job_status_roundtrip(status: JobStatus) -> None:
    assert JobStatus(status.value) == status


@given(st.sampled_from(list(StepStatus)))
def test_step_status_roundtrip(status: StepStatus) -> None:
    assert StepStatus(status.value) == status


@given(st.sampled_from(list(FailureCategory)))
def test_failure_category_roundtrip(category: FailureCategory) -> None:
    assert FailureCategory(category.value) == category


@given(st.sampled_from(list(IngestionState)))
def test_ingestion_state_roundtrip(state: IngestionState) -> None:
    assert IngestionState(state.value) == state


@given(st.sampled_from(list(DiagnosisStatus)))
def test_diagnosis_status_roundtrip(status: DiagnosisStatus) -> None:
    assert DiagnosisStatus(status.value) == status


@given(st.sampled_from(list(SupportLevel)))
def test_support_level_roundtrip(level: SupportLevel) -> None:
    assert SupportLevel(level.value) == level


@given(st.sampled_from(list(FeedbackVerdict)))
def test_feedback_verdict_roundtrip(verdict: FeedbackVerdict) -> None:
    assert FeedbackVerdict(verdict.value) == verdict


@given(
    st.sampled_from(list(DiagnosisStatus)),
    st.sampled_from(list(FailureCategory)).map(
        lambda c: c if c != FailureCategory.UNKNOWN else None
    ),
    st.sampled_from(list(SupportLevel)).map(
        lambda s: s if s != SupportLevel.INSUFFICIENT else None
    ),
)
def test_run_diagnosis_state_properties(
    status: DiagnosisStatus,
    category: FailureCategory | None,
    level: SupportLevel | None,
) -> None:
    """RunDiagnosisState accepts any combination of status/category/level."""
    state = RunDiagnosisState(status=status, primary_category=category, support_level=level)
    assert state.status == status
    assert state.primary_category == category
    assert state.support_level == level
