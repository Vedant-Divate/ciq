"""add ingestion outbox

Revision ID: b7c8d9e0f1a2
Revises: d7f4a1b2c3e4
Create Date: 2026-12-09 12:00:00.000000

Adds the durable PostgreSQL outbox used to hand accepted workflow-run
ingestion jobs to Redis/RQ without losing work if dispatch fails after the
webhook transaction commits. See ADR-0010.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7c8d9e0f1a2"
down_revision = "d7f4a1b2c3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Some long-lived development databases were created before the tenant
    # composite constraints were modeled. Repair those two referenced
    # constraints idempotently so the outbox composite FK can be created.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'uq_webhook_deliveries_id_workspace_id'
            ) THEN
                ALTER TABLE webhook_deliveries
                ADD CONSTRAINT uq_webhook_deliveries_id_workspace_id
                UNIQUE (id, workspace_id);
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_webhook_deliveries_repo_workspace'
            ) THEN
                ALTER TABLE webhook_deliveries
                ADD CONSTRAINT fk_webhook_deliveries_repo_workspace
                FOREIGN KEY (repository_id, workspace_id)
                REFERENCES repositories (id, workspace_id)
                ON DELETE CASCADE;
            END IF;
        END $$;
        """
    )
    op.create_table(
        "ingestion_outbox",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("repository_id", sa.UUID(), nullable=False),
        sa.Column("workflow_run_id", sa.UUID(), nullable=False),
        sa.Column("webhook_delivery_id", sa.UUID(), nullable=False),
        sa.Column("status", sa.String(length=255), nullable=False, server_default="pending"),
        sa.Column("job_id", sa.String(length=255), nullable=True),
        sa.Column("dispatch_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processing_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error_code", sa.String(length=255), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["repository_id", "workspace_id"],
            ["repositories.id", "repositories.workspace_id"],
            name="fk_ingestion_outbox_repo_workspace",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_run_id", "workspace_id"],
            ["workflow_runs.id", "workflow_runs.workspace_id"],
            name="fk_ingestion_outbox_run_workspace",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_delivery_id", "workspace_id"],
            ["webhook_deliveries.id", "webhook_deliveries.workspace_id"],
            name="fk_ingestion_outbox_delivery_workspace",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_ingestion_outbox_workflow_run_id",
        "ingestion_outbox",
        ["workflow_run_id"],
        unique=True,
    )
    op.create_index(
        "ix_ingestion_outbox_webhook_delivery_id",
        "ingestion_outbox",
        ["webhook_delivery_id"],
        unique=True,
    )
    op.create_index(
        "ix_ingestion_outbox_status_next_attempt",
        "ingestion_outbox",
        ["status", "next_attempt_at"],
    )
    op.create_index("ix_ingestion_outbox_workspace_id", "ingestion_outbox", ["workspace_id"])


def downgrade() -> None:
    op.drop_index("ix_ingestion_outbox_workspace_id", table_name="ingestion_outbox")
    op.drop_index("ix_ingestion_outbox_status_next_attempt", table_name="ingestion_outbox")
    op.drop_index("ix_ingestion_outbox_webhook_delivery_id", table_name="ingestion_outbox")
    op.drop_index("ix_ingestion_outbox_workflow_run_id", table_name="ingestion_outbox")
    op.drop_table("ingestion_outbox")
