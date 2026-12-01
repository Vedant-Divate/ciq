"""add tenant integrity composite constraints

Revision ID: a62cb4487051
Revises: bea1c5dfa2ea
Create Date: 2026-12-02 01:13:32.976926

Add composite foreign keys and unique constraints to enforce workspace
tenant integrity at the database layer:

- workflow_runs.repository_id + workspace_id -> repositories(id, workspace_id)
- evidence_chunks.repository_id + workspace_id -> repositories(id, workspace_id)
- evidence_chunks.workflow_run_id + workspace_id -> workflow_runs(id, workspace_id)
- evidence_chunks.workflow_job_id + workflow_run_id -> workflow_jobs(id, workflow_run_id)
- diagnosis_evidence: diagnosis_id + evidence_chunk_id + claim_key (allows
  multiple evidence chunks per claim)

Unique constraints are added on referenced column pairs to support the
composite foreign keys.
"""

from __future__ import annotations

from alembic import op

revision = "a62cb4487051"
down_revision = "bea1c5dfa2ea"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Unique constraints needed as composite FK targets
    op.create_unique_constraint(
        "uq_repositories_id_workspace_id", "repositories", ["id", "workspace_id"]
    )
    op.create_unique_constraint(
        "uq_workflow_runs_id_workspace_id", "workflow_runs", ["id", "workspace_id"]
    )
    op.create_unique_constraint(
        "uq_workflow_jobs_id_workflow_run_id",
        "workflow_jobs",
        ["id", "workflow_run_id"],
    )
    op.create_unique_constraint(
        "uq_webhook_deliveries_id_workspace_id",
        "webhook_deliveries",
        ["id", "workspace_id"],
    )

    # Composite foreign keys enforcing workspace/repository consistency
    op.create_foreign_key(
        "fk_workflow_runs_repo_workspace",
        "workflow_runs",
        "repositories",
        ["repository_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_evidence_chunks_repo_workspace",
        "evidence_chunks",
        "repositories",
        ["repository_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_evidence_chunks_run_workspace",
        "evidence_chunks",
        "workflow_runs",
        ["workflow_run_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_evidence_chunks_job_run",
        "evidence_chunks",
        "workflow_jobs",
        ["workflow_job_id", "workflow_run_id"],
        ["id", "workflow_run_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_webhook_deliveries_repo_workspace",
        "webhook_deliveries",
        "repositories",
        ["repository_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )

    # DiagnosisEvidence: allow multiple evidence chunks per claim
    op.drop_index("ix_diagnosis_evidence_diagnosis_claim", table_name="diagnosis_evidence")
    op.create_unique_constraint(
        "uq_diagnosis_evidence_diagnosis_evidence_claim",
        "diagnosis_evidence",
        ["diagnosis_id", "evidence_chunk_id", "claim_key"],
    )


def downgrade() -> None:
    # Reverse the DiagnosisEvidence constraint change
    op.drop_constraint(
        "uq_diagnosis_evidence_diagnosis_evidence_claim",
        "diagnosis_evidence",
        type_="unique",
    )
    op.create_index(
        "ix_diagnosis_evidence_diagnosis_claim",
        "diagnosis_evidence",
        ["diagnosis_id", "claim_key"],
        unique=True,
    )

    # Drop composite foreign keys (reverse order of creation)
    op.drop_constraint(
        "fk_webhook_deliveries_repo_workspace", "webhook_deliveries", type_="foreignkey"
    )
    op.drop_constraint("fk_evidence_chunks_job_run", "evidence_chunks", type_="foreignkey")
    op.drop_constraint("fk_evidence_chunks_run_workspace", "evidence_chunks", type_="foreignkey")
    op.drop_constraint("fk_evidence_chunks_repo_workspace", "evidence_chunks", type_="foreignkey")
    op.drop_constraint("fk_workflow_runs_repo_workspace", "workflow_runs", type_="foreignkey")

    # Drop unique constraints (reverse order of creation)
    op.drop_constraint("uq_workflow_jobs_id_workflow_run_id", "workflow_jobs", type_="unique")
    op.drop_constraint(
        "uq_webhook_deliveries_id_workspace_id",
        "webhook_deliveries",
        type_="unique",
    )
    op.drop_constraint("uq_workflow_runs_id_workspace_id", "workflow_runs", type_="unique")
    op.drop_constraint("uq_repositories_id_workspace_id", "repositories", type_="unique")
