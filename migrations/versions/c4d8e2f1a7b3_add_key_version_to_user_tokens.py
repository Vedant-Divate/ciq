"""add key version to user tokens

Revision ID: c4d8e2f1a7b3
Revises: 99fca62b94da
Create Date: 2026-12-02 12:05:00.000000

Adds ``user_tokens.key_version`` so encrypted OAuth tokens carry the
encryption key version that produced their ciphertext. This makes key
rotation explicit and auditable: a rotation job can find every row written
with an outdated key and re-encrypt it.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c4d8e2f1a7b3"
down_revision = "99fca62b94da"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_tokens",
        sa.Column("key_version", sa.String(length=255), nullable=False, server_default="v1"),
    )


def downgrade() -> None:
    op.drop_column("user_tokens", "key_version")
