"""add refresh token expiry to user tokens

Revision ID: d7f4a1b2c3e4
Revises: c4d8e2f1a7b3
Create Date: 2026-12-03 11:20:00.000000

GitHub expiring user access tokens last 8 hours and their refresh tokens
last 6 months. Storing the refresh-token expiry lets the auth service decide
when reauthorization is required instead of reusing a dead refresh token.
Existing encrypted token rows are preserved.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d7f4a1b2c3e4"
down_revision = "c4d8e2f1a7b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_tokens",
        sa.Column("refresh_token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_tokens", "refresh_token_expires_at")
