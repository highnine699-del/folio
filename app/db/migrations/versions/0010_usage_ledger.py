"""Phase 9 providers: create the local usage_ledger table.

Revision ID: 0010_usage_ledger
Revises: 0009_ai_provider_settings
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_usage_ledger"
down_revision = "0009_ai_provider_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS usage_ledger ("
            "id INTEGER PRIMARY KEY, "
            "feature TEXT NOT NULL, "
            "units INTEGER NOT NULL, "
            "at TEXT NOT NULL)"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS usage_ledger"))
