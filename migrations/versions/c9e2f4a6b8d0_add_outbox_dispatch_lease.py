"""add dispatch lease to ingestion outbox

Revision ID: c9e2f4a6b8d0
Revises: b7c8d9e0f1a2
Create Date: 2026-12-15 09:00:00.000000

Adds a durable per-claim lease token and expiry to the workflow ingestion
outbox. A dispatcher claims a row in PostgreSQL before calling Redis; the
lease makes that claim survive the transaction and is reclaimable after
expiry. See ADR-0010.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c9e2f4a6b8d0"
down_revision = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ingestion_outbox", sa.Column("dispatch_lease_token", sa.UUID(), nullable=True))
    op.add_column(
        "ingestion_outbox",
        sa.Column("dispatch_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ingestion_outbox", "dispatch_lease_expires_at")
    op.drop_column("ingestion_outbox", "dispatch_lease_token")
