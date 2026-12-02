"""add workspace_id to diagnosis and diagnosis_evidence

Revision ID: 02636bf480f9
Revises: a62cb4487051
Create Date: 2026-12-02 02:09:12.465566

Add workspace_id to Diagnosis and DiagnosisEvidence with composite foreign
keys to enforce cross-workspace prevention at the database layer:

- diagnoses.workspace_id references workspaces.id
- diagnoses(workflow_run_id, workspace_id) -> workflow_runs(id, workspace_id)
- diagnosis_evidence.workspace_id references workspaces.id
- diagnosis_evidence(diagnosis_id, workspace_id) -> diagnoses(id, workspace_id)
- diagnosis_evidence(evidence_chunk_id, workspace_id) -> evidence_chunks(id, workspace_id)

Existing rows are backfilled from their parent records before the column is
made non-nullable.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "02636bf480f9"
down_revision = "a62cb4487051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- diagnoses table ---
    op.add_column(
        "diagnoses",
        sa.Column("workspace_id", sa.UUID(), nullable=True),
    )

    # Backfill workspace_id from workflow_runs
    op.execute(
        """
        UPDATE diagnoses
        SET workspace_id = workflow_runs.workspace_id
        FROM workflow_runs
        WHERE diagnoses.workflow_run_id = workflow_runs.id
        """
    )

    op.alter_column("diagnoses", "workspace_id", nullable=False)

    op.create_unique_constraint("uq_diagnoses_id_workspace_id", "diagnoses", ["id", "workspace_id"])

    op.create_foreign_key(
        "fk_diagnoses_run_workspace",
        "diagnoses",
        "workflow_runs",
        ["workflow_run_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )

    op.create_foreign_key(
        "fk_diagnoses_workspace",
        "diagnoses",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # --- diagnosis_evidence table ---
    op.add_column(
        "diagnosis_evidence",
        sa.Column("workspace_id", sa.UUID(), nullable=True),
    )

    # Backfill workspace_id from diagnoses
    op.execute(
        """
        UPDATE diagnosis_evidence
        SET workspace_id = diagnoses.workspace_id
        FROM diagnoses
        WHERE diagnosis_evidence.diagnosis_id = diagnoses.id
        """
    )

    op.alter_column("diagnosis_evidence", "workspace_id", nullable=False)

    op.create_unique_constraint(
        "uq_diagnosis_evidence_id_workspace_id",
        "diagnosis_evidence",
        ["id", "workspace_id"],
    )

    # evidence_chunks needs a unique constraint on (id, workspace_id) to
    # support the composite foreign key below.
    op.create_unique_constraint(
        "uq_evidence_chunks_id_workspace_id", "evidence_chunks", ["id", "workspace_id"]
    )

    op.create_foreign_key(
        "fk_diagnosis_evidence_diagnosis_workspace",
        "diagnosis_evidence",
        "diagnoses",
        ["diagnosis_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )

    op.create_foreign_key(
        "fk_diagnosis_evidence_evidence_workspace",
        "diagnosis_evidence",
        "evidence_chunks",
        ["evidence_chunk_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )

    op.create_foreign_key(
        "fk_diagnosis_evidence_workspace",
        "diagnosis_evidence",
        "workspaces",
        ["workspace_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # Drop diagnosis_evidence foreign keys and constraints
    op.drop_constraint("fk_diagnosis_evidence_workspace", "diagnosis_evidence", type_="foreignkey")
    op.drop_constraint(
        "fk_diagnosis_evidence_evidence_workspace",
        "diagnosis_evidence",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_diagnosis_evidence_diagnosis_workspace",
        "diagnosis_evidence",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_diagnosis_evidence_id_workspace_id",
        "diagnosis_evidence",
        type_="unique",
    )
    op.drop_constraint("uq_evidence_chunks_id_workspace_id", "evidence_chunks", type_="unique")
    op.drop_column("diagnosis_evidence", "workspace_id")

    # Drop diagnoses foreign keys and constraints
    op.drop_constraint("fk_diagnoses_workspace", "diagnoses", type_="foreignkey")
    op.drop_constraint("fk_diagnoses_run_workspace", "diagnoses", type_="foreignkey")
    op.drop_constraint(
        "uq_diagnoses_id_workspace_id",
        "diagnoses",
        type_="unique",
    )
    op.drop_column("diagnoses", "workspace_id")
