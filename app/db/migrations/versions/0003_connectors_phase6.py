"""Phase 6 table: connectors (specification 16.5A).

Revision ID: 0003_connectors
Revises: 0002_templates
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_connectors"
down_revision = "0002_templates"
branch_labels = None
depends_on = None

CONNECTORS_TABLE = """
CREATE TABLE connectors (
  id INTEGER PRIMARY KEY,
  provider TEXT NOT NULL,
  kind TEXT,
  name TEXT,
  account_email TEXT,
  email TEXT,
  account_name TEXT,
  display_name TEXT,
  scopes TEXT,
  status TEXT NOT NULL DEFAULT 'connected',
  secret_ref TEXT,
  token_ref TEXT,
  keyring_key TEXT,
  config_json TEXT,
  refresh_token TEXT,
  access_token TEXT,
  expires_at TEXT,
  connected_at TEXT NOT NULL,
  last_used_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  user_id INTEGER REFERENCES users(id)
)
"""

def upgrade() -> None:
    op.execute(sa.text(CONNECTORS_TABLE))

def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS connectors"))
