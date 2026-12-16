"""SQLAlchemy ORM models for CIQ Phase 1 domain entities.

All internal IDs are UUIDs. GitHub external identifiers use BigInteger to
safely accommodate the full numeric ID range. Timestamps are UTC-aware.

Every workspace-owned entity carries explicit workspace/repository foreign keys
so tenant isolation can be enforced at the database layer, not just in Python.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, ClassVar

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from ciq.domain.types import (
    DiagnosisStatus,
    FailureCategory,
    FeedbackVerdict,
    IngestionState,
    JobStatus,
    RetentionState,
    StepStatus,
    SupportLevel,
    WorkflowConclusion,
    WorkflowStatus,
)

# Type aliases for consistent column definitions.

UUIDPK = Annotated[
    uuid.UUID,
    mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        sort_order=-999,
    ),
]

UUIDFK = Annotated[
    uuid.UUID,
    mapped_column(PG_UUID(as_uuid=True)),
]

GitHubId = Annotated[
    int,
    mapped_column(BigInteger, nullable=False),
]

UtcDateTime = Annotated[
    datetime,
    mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    ),
]

NullableUtcDateTime = Annotated[
    datetime | None,
    mapped_column(DateTime(timezone=True), nullable=True),
]

Str255 = Annotated[str, mapped_column(String(255), nullable=False)]
Str500 = Annotated[str, mapped_column(String(500), nullable=False)]
StrText = Annotated[str, mapped_column(Text, nullable=False)]
OptionalStr = Annotated[str | None, mapped_column(String(255), nullable=True)]
OptionalStrText = Annotated[str | None, mapped_column(Text, nullable=True)]
BoolDefaultFalse = Annotated[bool, mapped_column(Boolean, default=False, nullable=False)]


class Base(DeclarativeBase):
    """Declarative base for all CIQ ORM models."""

    type_annotation_map: ClassVar[dict[type, Any]] = {
        DiagnosisStatus: String(50),
        FailureCategory: String(50),
        FeedbackVerdict: String(50),
        IngestionState: String(50),
        JobStatus: String(50),
        RetentionState: String(50),
        StepStatus: String(50),
        SupportLevel: String(50),
        WorkflowConclusion: String(50),
        WorkflowStatus: String(50),
    }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        cls = self.__class__.__name__
        pk = getattr(self, "id", None)
        return f"<{cls}(id={pk})>"


class User(Base):
    """CIQ user linked to a GitHub identity."""

    __tablename__ = "users"

    id: Mapped[UUIDPK]
    github_user_id: Mapped[GitHubId]
    login: Mapped[Str255]
    avatar_url: Mapped[OptionalStrText]
    created_at: Mapped[UtcDateTime]
    last_login_at: Mapped[NullableUtcDateTime]

    __table_args__ = (
        Index("ix_users_github_user_id", "github_user_id", unique=True),
        Index("ix_users_login", "login", unique=True),
    )


class UserToken(Base):
    """Encrypted OAuth access/refresh token for a CIQ user's GitHub identity.

    Tokens are encrypted at rest with ``CIQ_ENCRYPTION_KEY``. Installation
    access tokens are intentionally *not* persisted here; they are minted
    just-in-time from the App JWT (see ``ciq.integrations.github``).
    """

    __tablename__ = "user_tokens"

    id: Mapped[UUIDPK]
    user_id: Mapped[UUIDFK]
    provider: Mapped[Str255]  # "github"
    access_token_encrypted: Mapped[StrText]
    refresh_token_encrypted: Mapped[OptionalStrText]
    token_type: Mapped[Str255] = mapped_column(String(255), default="bearer")  # "bearer"
    expires_at: Mapped[NullableUtcDateTime]
    refresh_token_expires_at: Mapped[NullableUtcDateTime]
    scopes: Mapped[OptionalStrText]
    key_version: Mapped[Str255] = mapped_column(String(255), default="v1")  # encryption key version
    created_at: Mapped[UtcDateTime]
    updated_at: Mapped[UtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        Index("ix_user_tokens_user_id", "user_id", unique=True),
    )


class Workspace(Base):
    """One GitHub App installation context (tenant boundary)."""

    __tablename__ = "workspaces"

    id: Mapped[UUIDPK]
    installation_id: Mapped[GitHubId]
    account_login: Mapped[Str255]
    account_type: Mapped[Str255]
    status: Mapped[Str255]  # active, suspended, removed, permissions_changed, needs_reauth
    created_at: Mapped[UtcDateTime]
    uninstalled_at: Mapped[NullableUtcDateTime]

    __table_args__ = (
        Index("ix_workspaces_installation_id", "installation_id", unique=True),
        Index("ix_workspaces_account_login", "account_login"),
    )


class WorkspaceMember(Base):
    """User access to a workspace."""

    __tablename__ = "workspace_members"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    user_id: Mapped[UUIDFK]
    role: Mapped[Str255]
    created_at: Mapped[UtcDateTime]
    revoked_at: Mapped[NullableUtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        Index("ix_workspace_members_workspace_user", "workspace_id", "user_id", unique=True),
        Index("ix_workspace_members_user_id", "user_id"),
    )


class Repository(Base):
    """Installed repository monitored by CIQ within a workspace."""

    __tablename__ = "repositories"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    github_repo_id: Mapped[GitHubId]
    owner: Mapped[Str255]
    name: Mapped[Str255]
    full_name: Mapped[Str500]
    default_branch: Mapped[OptionalStr]
    private: Mapped[BoolDefaultFalse]
    monitoring_enabled: Mapped[BoolDefaultFalse]
    last_seen_at: Mapped[NullableUtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        Index("ix_repositories_workspace_id", "workspace_id"),
        Index("ix_repositories_github_repo_id", "github_repo_id", unique=True),
        Index(
            "ix_repositories_workspace_github_repo",
            "workspace_id",
            "github_repo_id",
            unique=True,
        ),
        UniqueConstraint(
            "id",
            "workspace_id",
            name="uq_repositories_id_workspace_id",
        ),
    )


class WebhookDelivery(Base):
    """Idempotent receipt of a GitHub webhook delivery."""

    __tablename__ = "webhook_deliveries"

    id: Mapped[UUIDPK]
    delivery_id: Mapped[Str255]
    workspace_id: Mapped[UUIDFK]
    repository_id: Mapped[UUIDFK | None]
    event_name: Mapped[Str255]
    action: Mapped[Str255]
    payload_sha256: Mapped[StrText]
    status: Mapped[Str255]  # received, queued, processed, failed, dead_letter
    received_at: Mapped[UtcDateTime]
    processed_at: Mapped[NullableUtcDateTime]
    error_code: Mapped[OptionalStr]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="SET NULL"),
        ForeignKeyConstraint(
            ["repository_id", "workspace_id"],
            ["repositories.id", "repositories.workspace_id"],
            name="fk_webhook_deliveries_repo_workspace",
            ondelete="CASCADE",
        ),
        Index("ix_webhook_deliveries_delivery_id", "delivery_id", unique=True),
        Index("ix_webhook_deliveries_workspace_id", "workspace_id"),
        Index("ix_webhook_deliveries_received_at", "received_at"),
        UniqueConstraint(
            "id",
            "workspace_id",
            name="uq_webhook_deliveries_id_workspace_id",
        ),
    )


class WorkflowRun(Base):
    """One workflow execution attempt."""

    __tablename__ = "workflow_runs"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    repository_id: Mapped[UUIDFK]
    github_run_id: Mapped[GitHubId]
    run_attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    workflow_id: Mapped[GitHubId]
    workflow_name: Mapped[Str255]
    event: Mapped[Str255]
    branch: Mapped[Str255]
    head_sha: Mapped[Str255]
    base_sha: Mapped[OptionalStr]
    status: Mapped[WorkflowStatus]
    conclusion: Mapped[WorkflowConclusion | None]
    created_at_github: Mapped[UtcDateTime]
    updated_at_github: Mapped[UtcDateTime]
    html_url: Mapped[StrText]
    ingestion_status: Mapped[IngestionState]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["repository_id", "workspace_id"],
            ["repositories.id", "repositories.workspace_id"],
            name="fk_workflow_runs_repo_workspace",
            ondelete="CASCADE",
        ),
        Index("ix_workflow_runs_workspace_id", "workspace_id"),
        Index("ix_workflow_runs_repository_id", "repository_id"),
        Index(
            "ix_workflow_runs_repo_github_run_attempt",
            "repository_id",
            "github_run_id",
            "run_attempt",
            unique=True,
        ),
        Index("ix_workflow_runs_github_run_id", "github_run_id"),
        Index("ix_workflow_runs_ingestion_status", "ingestion_status"),
        UniqueConstraint(
            "id",
            "workspace_id",
            name="uq_workflow_runs_id_workspace_id",
        ),
    )


class IngestionOutbox(Base):
    """Durable dispatch intent for one accepted workflow-run ingestion job.

    The row is committed in the same PostgreSQL transaction as the webhook
    delivery and workflow run. A separate dispatcher copies it to Redis/RQ;
    until that succeeds the row stays ``pending`` and recoverable.
    """

    __tablename__ = "ingestion_outbox"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    repository_id: Mapped[UUIDFK]
    workflow_run_id: Mapped[UUIDFK]
    webhook_delivery_id: Mapped[UUIDFK]
    status: Mapped[Str255] = mapped_column(String(255), default="pending", nullable=False)
    job_id: Mapped[OptionalStr]
    dispatch_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    dispatch_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), nullable=True
    )
    dispatch_lease_expires_at: Mapped[NullableUtcDateTime]
    processing_attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error_code: Mapped[OptionalStr]
    next_attempt_at: Mapped[NullableUtcDateTime]
    created_at: Mapped[UtcDateTime]
    updated_at: Mapped[UtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["repository_id", "workspace_id"],
            ["repositories.id", "repositories.workspace_id"],
            name="fk_ingestion_outbox_repo_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workflow_run_id", "workspace_id"],
            ["workflow_runs.id", "workflow_runs.workspace_id"],
            name="fk_ingestion_outbox_run_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["webhook_delivery_id", "workspace_id"],
            ["webhook_deliveries.id", "webhook_deliveries.workspace_id"],
            name="fk_ingestion_outbox_delivery_workspace",
            ondelete="CASCADE",
        ),
        Index("ix_ingestion_outbox_workflow_run_id", "workflow_run_id", unique=True),
        Index("ix_ingestion_outbox_webhook_delivery_id", "webhook_delivery_id", unique=True),
        Index("ix_ingestion_outbox_status_next_attempt", "status", "next_attempt_at"),
        Index("ix_ingestion_outbox_workspace_id", "workspace_id"),
    )


class WorkflowJob(Base):
    """Job inside a workflow run."""

    __tablename__ = "workflow_jobs"

    id: Mapped[UUIDPK]
    workflow_run_id: Mapped[UUIDFK]
    github_job_id: Mapped[GitHubId]
    name: Mapped[Str255]
    runner_name: Mapped[OptionalStr]
    status: Mapped[JobStatus]
    conclusion: Mapped[WorkflowConclusion | None]
    started_at: Mapped[NullableUtcDateTime]
    completed_at: Mapped[NullableUtcDateTime]
    failed_step_name: Mapped[OptionalStr]
    log_status: Mapped[Str255]  # not_downloaded, downloaded, redacted, unavailable

    __table_args__ = (
        ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        Index("ix_workflow_jobs_run_id", "workflow_run_id"),
        Index(
            "ix_workflow_jobs_run_github_job",
            "workflow_run_id",
            "github_job_id",
            unique=True,
        ),
        Index("ix_workflow_jobs_github_job_id", "github_job_id"),
        Index("ix_workflow_jobs_conclusion", "conclusion"),
        UniqueConstraint(
            "id",
            "workflow_run_id",
            name="uq_workflow_jobs_id_workflow_run_id",
        ),
    )


class WorkflowStep(Base):
    """Normalized step metadata within a job."""

    __tablename__ = "workflow_steps"

    id: Mapped[UUIDPK]
    workflow_job_id: Mapped[UUIDFK]
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[Str255]
    status: Mapped[StepStatus]
    conclusion: Mapped[WorkflowConclusion | None]
    started_at: Mapped[NullableUtcDateTime]
    completed_at: Mapped[NullableUtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workflow_job_id"], ["workflow_jobs.id"], ondelete="CASCADE"),
        Index("ix_workflow_steps_job_id", "workflow_job_id"),
        Index(
            "ix_workflow_steps_job_step_number",
            "workflow_job_id",
            "step_number",
            unique=True,
        ),
    )


class EvidenceChunk(Base):
    """Redacted, bounded source excerpt."""

    __tablename__ = "evidence_chunks"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    repository_id: Mapped[UUIDFK]
    workflow_run_id: Mapped[UUIDFK]
    workflow_job_id: Mapped[UUIDFK | None]
    step_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_type: Mapped[Str255]
    source_ref: Mapped[StrText]
    line_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    line_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    redacted_text: Mapped[StrText]
    content_hash: Mapped[Str255]
    created_at: Mapped[UtcDateTime]
    expires_at: Mapped[NullableUtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["workflow_job_id"], ["workflow_jobs.id"], ondelete="SET NULL"),
        ForeignKeyConstraint(
            ["repository_id", "workspace_id"],
            ["repositories.id", "repositories.workspace_id"],
            name="fk_evidence_chunks_repo_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workflow_run_id", "workspace_id"],
            ["workflow_runs.id", "workflow_runs.workspace_id"],
            name="fk_evidence_chunks_run_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workflow_job_id", "workflow_run_id"],
            ["workflow_jobs.id", "workflow_jobs.workflow_run_id"],
            name="fk_evidence_chunks_job_run",
            ondelete="CASCADE",
        ),
        Index("ix_evidence_chunks_workspace_id", "workspace_id"),
        Index("ix_evidence_chunks_repository_id", "repository_id"),
        Index("ix_evidence_chunks_run_id", "workflow_run_id"),
        Index("ix_evidence_chunks_job_id", "workflow_job_id"),
        Index("ix_evidence_chunks_content_hash", "content_hash"),
        Index("ix_evidence_chunks_expires_at", "expires_at"),
        UniqueConstraint(
            "id",
            "workspace_id",
            name="uq_evidence_chunks_id_workspace_id",
        ),
    )


class FailureFingerprint(Base):
    """Normalized recurring failure signature scoped to a repository/workflow."""

    __tablename__ = "failure_fingerprints"

    id: Mapped[UUIDPK]
    repository_id: Mapped[UUIDFK]
    workflow_id: Mapped[GitHubId]
    failure_category: Mapped[FailureCategory]
    normalized_signature: Mapped[StrText]
    signature_hash: Mapped[Str255]
    first_seen_at: Mapped[UtcDateTime]
    last_seen_at: Mapped[UtcDateTime]
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        Index("ix_failure_fingerprints_repository_id", "repository_id"),
        Index(
            "ix_failure_fingerprints_repo_workflow_sig",
            "repository_id",
            "workflow_id",
            "signature_hash",
            unique=True,
        ),
        Index("ix_failure_fingerprints_category", "failure_category"),
    )


class Diagnosis(Base):
    """Versioned diagnosis for a workflow run/attempt."""

    __tablename__ = "diagnoses"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    workflow_run_id: Mapped[UUIDFK]
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[DiagnosisStatus]
    primary_category: Mapped[FailureCategory | None]
    support_level: Mapped[SupportLevel | None]
    summary: Mapped[StrText]
    structured_output_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    provider: Mapped[Str255]
    model: Mapped[OptionalStr]
    prompt_version: Mapped[OptionalStr]
    retrieval_config_version: Mapped[OptionalStr]
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[UtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["workflow_run_id", "workspace_id"],
            ["workflow_runs.id", "workflow_runs.workspace_id"],
            name="fk_diagnoses_run_workspace",
            ondelete="CASCADE",
        ),
        Index("ix_diagnoses_run_id", "workflow_run_id"),
        Index("ix_diagnoses_workspace_id", "workspace_id"),
        Index(
            "ix_diagnoses_run_version",
            "workflow_run_id",
            "version",
            unique=True,
        ),
        Index("ix_diagnoses_status", "status"),
        Index("ix_diagnoses_created_at", "created_at"),
        UniqueConstraint(
            "id",
            "workspace_id",
            name="uq_diagnoses_id_workspace_id",
        ),
    )


class DiagnosisEvidence(Base):
    """Join between a diagnosis and an evidence chunk."""

    __tablename__ = "diagnosis_evidence"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    diagnosis_id: Mapped[UUIDFK]
    evidence_chunk_id: Mapped[UUIDFK]
    claim_key: Mapped[Str255]
    citation_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    validation_note: Mapped[OptionalStrText]

    __table_args__ = (
        ForeignKeyConstraint(["diagnosis_id"], ["diagnoses.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["evidence_chunk_id"], ["evidence_chunks.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["diagnosis_id", "workspace_id"],
            ["diagnoses.id", "diagnoses.workspace_id"],
            name="fk_diagnosis_evidence_diagnosis_workspace",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["evidence_chunk_id", "workspace_id"],
            ["evidence_chunks.id", "evidence_chunks.workspace_id"],
            name="fk_diagnosis_evidence_evidence_workspace",
            ondelete="CASCADE",
        ),
        Index(
            "uq_diagnosis_evidence_diagnosis_evidence_claim",
            "diagnosis_id",
            "evidence_chunk_id",
            "claim_key",
            unique=True,
        ),
        Index("ix_diagnosis_evidence_workspace_id", "workspace_id"),
        Index("ix_diagnosis_evidence_evidence_chunk", "evidence_chunk_id"),
    )


class DiagnosisFeedback(Base):
    """Human evaluation of one diagnosis (never overwrites the original)."""

    __tablename__ = "diagnosis_feedback"

    id: Mapped[UUIDPK]
    diagnosis_id: Mapped[UUIDFK]
    user_id: Mapped[UUIDFK]
    verdict: Mapped[FeedbackVerdict]
    corrected_category: Mapped[FailureCategory | None]
    comment: Mapped[OptionalStrText]
    created_at: Mapped[UtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["diagnosis_id"], ["diagnoses.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        Index("ix_diagnosis_feedback_diagnosis_id", "diagnosis_id"),
        Index("ix_diagnosis_feedback_user_id", "user_id"),
        Index("ix_diagnosis_feedback_verdict", "verdict"),
    )


class AuditEvent(Base):
    """Important security and product events."""

    __tablename__ = "audit_events"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    actor_user_id: Mapped[UUIDFK | None]
    event_type: Mapped[Str255]
    target_type: Mapped[Str255]
    target_id: Mapped[OptionalStr]
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[UtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        Index("ix_audit_events_workspace_id", "workspace_id"),
        Index("ix_audit_events_event_type", "event_type"),
        Index("ix_audit_events_created_at", "created_at"),
    )


class RetentionStateModel(Base):
    """Retention lifecycle state for workspace-owned data."""

    __tablename__ = "retention_states"

    id: Mapped[UUIDPK]
    workspace_id: Mapped[UUIDFK]
    state: Mapped[RetentionState]
    scheduled_deletion_at: Mapped[NullableUtcDateTime]
    deleted_at: Mapped[NullableUtcDateTime]
    updated_at: Mapped[UtcDateTime]

    __table_args__ = (
        ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        Index("ix_retention_states_workspace_id", "workspace_id", unique=True),
        Index("ix_retention_states_state", "state"),
    )
