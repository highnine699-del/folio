"""Phase 5 table: templates (specification 16.5A).

Revision ID: 0002_templates
Revises: 0001_initial
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_templates"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

# Exact Phase 5 definition from specification 16.5A.
TEMPLATES_TABLE = """
CREATE TABLE templates (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, file_path TEXT NOT NULL,
  fields_json TEXT NOT NULL, created_at TEXT NOT NULL)
"""


def upgrade() -> None:
    op.execute(sa.text(TEMPLATES_TABLE))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS templates"))
