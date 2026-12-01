"""baseline schema marker

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-01

Phase 0 baseline. No domain tables exist yet; Phase 1 adds them in later
revisions. Applying this revision proves migrations work against an empty DB.

"""

from __future__ import annotations

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No schema objects in the Phase 0 baseline."""


def downgrade() -> None:
    """No schema objects in the Phase 0 baseline."""
