"""Phase 9 providers: seed the Gemini and Ollama model name settings.

Revision ID: 0009_ai_provider_settings
Revises: 0008_assistant_settings
Create Date: 2026-12-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_ai_provider_settings"
down_revision = "0008_assistant_settings"
branch_labels = None
depends_on = None

DEFAULTS = (
    ("gemini_model", ""),
    ("ollama_model", ""),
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
