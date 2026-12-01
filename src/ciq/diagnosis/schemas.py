"""Versioned diagnosis output contract (v1).

This module is the single source of truth for diagnosis output types per
PROJECT.md Section 7.4. It depends only on `ciq.domain` and Pydantic.

It does not perform network I/O, open database connections, or import any
infrastructure package. A JSON Schema is exported from this module and
committed at `docs/contracts/diagnosis-v1.schema.json`.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ciq.domain.types import (
    DiagnosisStatus,
    FailureCategory,
    SupportLevel,
)

__all__ = [
    "DIAGNOSIS_SCHEMA_ID",
    "DIAGNOSIS_VERSION",
    "AlternativeCause",
    "AnalysisNotes",
    "DiagnosisV1",
    "EvidenceFact",
    "FailureCluster",
    "LikelyCause",
    "RecommendedAction",
    "RegressionCheck",
    "RelatedChange",
]

DIAGNOSIS_SCHEMA_ID = "ciq.diagnosis.v1"
DIAGNOSIS_VERSION = 1

MAX_EVIDENCE_IDS = 20
MAX_TEXT_CHARS = 2000
MAX_CLUSTERS = 10
MAX_ALTERNATIVES = 5
MAX_RELATED_CHANGES = 10
MAX_RECOMMENDED_ACTIONS = 10
MAX_REGRESSION_CHECKS = 10
MAX_LIMITATIONS = 10


class EvidenceFact(BaseModel):
    """An observed fact with supporting evidence references."""

    model_config = ConfigDict(frozen=True)

    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    evidence_ids: Annotated[
        list[str],
        Field(min_length=1, max_length=MAX_EVIDENCE_IDS),
    ]


class LikelyCause(BaseModel):
    """A likely-cause explanation with evidence references."""

    model_config = ConfigDict(frozen=True)

    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    evidence_ids: Annotated[
        list[str],
        Field(min_length=1, max_length=MAX_EVIDENCE_IDS),
    ]


class RelatedChange(BaseModel):
    """A related change (commit, diff, PR) with a non-causal default."""

    model_config = ConfigDict(frozen=True)

    commit_sha: Annotated[str, Field(min_length=7, max_length=40)]
    path: Annotated[str, Field(min_length=1, max_length=500)]
    relationship: Annotated[
        Literal["temporally_related_not_proven_causal", "direct_evidence"],
        Field(default="temporally_related_not_proven_causal"),
    ]
    evidence_ids: Annotated[
        list[str],
        Field(min_length=1, max_length=MAX_EVIDENCE_IDS),
    ]


class RecommendedAction(BaseModel):
    """An advisory recommended action."""

    model_config = ConfigDict(frozen=True)

    priority: Annotated[Literal["high", "medium", "low"], Field(default="medium")]
    action: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    evidence_ids: Annotated[
        list[str],
        Field(min_length=0, max_length=MAX_EVIDENCE_IDS),
    ]
    human_review_required: Annotated[bool, Field(default=True)]


class RegressionCheck(BaseModel):
    """A suggested regression check."""

    model_config = ConfigDict(frozen=True)

    suggestion: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    evidence_ids: Annotated[
        list[str],
        Field(min_length=0, max_length=MAX_EVIDENCE_IDS),
    ]
    human_review_required: Annotated[bool, Field(default=True)]


class AlternativeCause(BaseModel):
    """A credible alternative the system could not eliminate."""

    model_config = ConfigDict(frozen=True)

    category: FailureCategory
    explanation: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    evidence_ids: Annotated[
        list[str],
        Field(min_length=0, max_length=MAX_EVIDENCE_IDS),
    ]


class FailureCluster(BaseModel):
    """A cluster of failed jobs sharing a failure signature."""

    model_config = ConfigDict(frozen=True)

    cluster_key: Annotated[str, Field(min_length=1, max_length=200)]
    job_ids: Annotated[list[str], Field(min_length=1, max_length=100)]
    primary_category: FailureCategory
    title: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    explanation: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    observed_facts: Annotated[
        list[EvidenceFact],
        Field(min_length=1, max_length=20),
    ]
    likely_cause: LikelyCause
    support_level: SupportLevel
    alternative_causes: Annotated[
        list[AlternativeCause],
        Field(max_length=MAX_ALTERNATIVES),
    ]
    related_changes: Annotated[
        list[RelatedChange],
        Field(max_length=MAX_RELATED_CHANGES),
    ]
    recommended_actions: Annotated[
        list[RecommendedAction],
        Field(max_length=MAX_RECOMMENDED_ACTIONS),
    ]
    regression_checks: Annotated[
        list[RegressionCheck],
        Field(max_length=MAX_REGRESSION_CHECKS),
    ]
    limitations: Annotated[
        list[str],
        Field(max_length=MAX_LIMITATIONS),
    ]


class AnalysisNotes(BaseModel):
    """Structured metadata about the analysis run."""

    model_config = ConfigDict(frozen=True)

    retrieval_config: Annotated[str, Field(min_length=1, max_length=200)]
    corpus_scope: Annotated[str, Field(min_length=1, max_length=200)]


class DiagnosisV1(BaseModel):
    """Version 1 structured diagnosis output."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    diagnosis_version: Annotated[Literal[1], Field(default=DIAGNOSIS_VERSION)]
    status: DiagnosisStatus
    run_summary: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]
    failure_clusters: Annotated[list[FailureCluster], Field(min_length=1, max_length=MAX_CLUSTERS)]
    overall_limitations: Annotated[list[str], Field(max_length=MAX_LIMITATIONS)]
    analysis_notes: AnalysisNotes
