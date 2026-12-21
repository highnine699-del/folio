"""Phase 7 table: automations, automation_runs, automation_events (specification 16.5A).

Revision ID: 0004_automations
Revises: 0003_connectors
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_automations"
down_revision = "0003_connectors"
branch_labels = None
depends_on = None

AUTOMATIONS_TABLE = """
CREATE TABLE automations (
  id INTEGER PRIMARY KEY,
  name TEXT,
  title TEXT,
  kind TEXT,
  type TEXT,
  trigger TEXT,
  trigger_type TEXT,
  event TEXT,
  event_type TEXT,
  condition TEXT,
  conditions TEXT,
  conditions_json TEXT,
  filter TEXT,
  filters TEXT,
  filters_json TEXT,
  action TEXT,
  action_type TEXT,
  action_config TEXT,
  config TEXT,
  config_json TEXT,
  enabled INTEGER DEFAULT 1,
  is_enabled INTEGER DEFAULT 1,
  active INTEGER DEFAULT 1,
  is_active INTEGER DEFAULT 1,
  status TEXT DEFAULT 'active',
  schedule TEXT,
  cron TEXT,
  interval_seconds INTEGER,
  run_at TEXT,
  next_run_at TEXT,
  last_run_at TEXT,
  connector_id INTEGER REFERENCES connectors(id),
  template_id INTEGER REFERENCES templates(id),
  document_type TEXT,
  department TEXT,
  user_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL,
  updated_at TEXT
)
"""

AUTOMATION_RUNS_TABLE = """
CREATE TABLE automation_runs (
  id INTEGER PRIMARY KEY,
  automation_id INTEGER REFERENCES automations(id),
  status TEXT,
  trigger_source TEXT,
  started_at TEXT,
  finished_at TEXT,
  run_at TEXT,
  message TEXT,
  error TEXT,
  detail TEXT,
  detail_json TEXT,
  document_id INTEGER,
  created_at TEXT NOT NULL
)
"""

AUTOMATION_EVENTS_TABLE = """
CREATE TABLE automation_events (
  id INTEGER PRIMARY KEY,
  automation_id INTEGER REFERENCES automations(id),
  run_id INTEGER REFERENCES automation_runs(id),
  event_type TEXT,
  type TEXT,
  kind TEXT,
  detail TEXT,
  detail_json TEXT,
  message TEXT,
  at TEXT NOT NULL,
  created_at TEXT
)
"""


def upgrade() -> None:
    op.execute(sa.text(AUTOMATIONS_TABLE))
    op.execute(sa.text(AUTOMATION_RUNS_TABLE))
    op.execute(sa.text(AUTOMATION_EVENTS_TABLE))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS automation_events"))
    op.execute(sa.text("DROP TABLE IF EXISTS automation_runs"))
    op.execute(sa.text("DROP TABLE IF EXISTS automations"))
