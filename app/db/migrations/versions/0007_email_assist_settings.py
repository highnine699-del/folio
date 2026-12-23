"""Phase 8: seed Email Assist settings (off by default).

Revision ID: 0007_email_assist
Revises: 0006_spec_tables
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_email_assist"
down_revision = "0006_spec_tables"
branch_labels = None
depends_on = None

DEFAULTS = (
    ("email_assist_enabled", "off"),
    ("email_assist_allow_ai", "off"),
)


def upgrade() -> None:
    for key, value in DEFAULTS:
        op.execute(
            sa.text(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (:key, :value)"
            ).bindparams(key=key, value=value)
        )


def downgrade() -> None:
    for key, _value in DEFAULTS:
        op.execute(
            sa.text("DELETE FROM app_settings WHERE key = :key").bindparams(key=key)
        )
