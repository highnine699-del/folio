"""Phase 9: seed the document AI privacy switch (off by default).

Revision ID: 0008_assistant_settings
Revises: 0007_email_assist
Create Date: 2026-12-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008_assistant_settings"
down_revision = "0007_email_assist"
branch_labels = None
depends_on = None

DEFAULTS = (
    ("allow_ai_read_documents", "off"),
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
