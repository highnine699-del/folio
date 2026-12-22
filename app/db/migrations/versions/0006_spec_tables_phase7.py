"""Phase 7: make automations, automation_runs and automation_events match 16.5A.

Removes duplicate columns, restores the specification names and fills required
values. Revision ID: 0006_spec_tables
Revises: 0005_gmail_events
Create Date: 2026-12-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_spec_tables"
down_revision = "0005_gmail_events"
branch_labels = None
depends_on = None

NEW_AUTOMATIONS = """
CREATE TABLE automations_new (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, trigger_json TEXT NOT NULL,
  conditions_json TEXT, actions_json TEXT NOT NULL, schedule TEXT,
  enabled INTEGER NOT NULL DEFAULT 0, last_run_at TEXT, created_at TEXT NOT NULL)
"""

NEW_RUNS = """
CREATE TABLE automation_runs_new (
  id INTEGER PRIMARY KEY, automation_id INTEGER NOT NULL REFERENCES automations(id),
  started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, log TEXT)
"""

NEW_EVENTS = """
CREATE TABLE automation_events_new (
  id INTEGER PRIMARY KEY, connector TEXT NOT NULL, external_event_id TEXT NOT NULL,
  first_seen_at TEXT NOT NULL, processed_at TEXT,
  UNIQUE (connector, external_event_id))
"""


def upgrade() -> None:
    op.execute(sa.text(NEW_AUTOMATIONS))
    op.execute(sa.text(NEW_RUNS))
    op.execute(sa.text(NEW_EVENTS))

    op.execute(
        sa.text(
            """
            INSERT INTO automations_new
              (id, name, trigger_json, conditions_json, actions_json, schedule,
               enabled, last_run_at, created_at)
            SELECT id,
              COALESCE(NULLIF(name, ''), NULLIF(title, ''), 'Automation'),
              COALESCE(NULLIF(trigger_json, ''),
                '{"type":"' || COALESCE(NULLIF(trigger, ''), NULLIF(trigger_type, ''), 'schedule') || '"}'),
              conditions_json,
              COALESCE(NULLIF(actions_json, ''), '[]'),
              schedule,
              COALESCE(enabled, is_enabled, active, is_active, 0),
              last_run_at,
              COALESCE(created_at, '')
            FROM automations
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO automation_runs_new (id, automation_id, started_at, finished_at, status, log)
            SELECT id, automation_id, COALESCE(started_at, created_at, ''), finished_at,
              COALESCE(status, 'success'),
              COALESCE(detail_json, detail)
            FROM automation_runs
            WHERE automation_id IS NOT NULL
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO automation_events_new
              (id, connector, external_event_id, first_seen_at, processed_at)
            SELECT id,
              COALESCE(NULLIF(connector, ''), 'legacy'),
              COALESCE(NULLIF(external_event_id, ''), 'legacy:' || id),
              COALESCE(first_seen_at, at, created_at, ''),
              processed_at
            FROM automation_events
            """
        )
    )

    op.execute(sa.text("DROP TABLE automation_events"))
    op.execute(sa.text("DROP TABLE automation_runs"))
    op.execute(sa.text("DROP TABLE automations"))
    op.execute(sa.text("ALTER TABLE automations_new RENAME TO automations"))
    op.execute(sa.text("ALTER TABLE automation_runs_new RENAME TO automation_runs"))
    op.execute(sa.text("ALTER TABLE automation_events_new RENAME TO automation_events"))


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            CREATE TABLE automations_old (
              id INTEGER PRIMARY KEY, name TEXT, title TEXT, kind TEXT, type TEXT,
              trigger TEXT, trigger_type TEXT, trigger_json TEXT, actions_json TEXT,
              event TEXT, event_type TEXT,
              condition TEXT, conditions TEXT, conditions_json TEXT,
              filter TEXT, filters TEXT, filters_json TEXT,
              action TEXT, action_type TEXT, action_config TEXT,
              config TEXT, config_json TEXT,
              enabled INTEGER DEFAULT 1, is_enabled INTEGER DEFAULT 1,
              active INTEGER DEFAULT 1, is_active INTEGER DEFAULT 1,
              status TEXT DEFAULT 'active', schedule TEXT, cron TEXT,
              interval_seconds INTEGER, run_at TEXT, next_run_at TEXT, last_run_at TEXT,
              connector_id INTEGER, template_id INTEGER, document_type TEXT,
              department TEXT, user_id INTEGER, created_at TEXT NOT NULL, updated_at TEXT)
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO automations_old
              (id, name, title, trigger_json, actions_json, schedule, enabled, is_enabled,
               active, is_active, last_run_at, created_at)
            SELECT id, name, name, trigger_json, actions_json, schedule, enabled, enabled,
               enabled, enabled, last_run_at, created_at
            FROM automations
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE automation_runs_old (
              id INTEGER PRIMARY KEY, automation_id INTEGER, status TEXT,
              trigger_source TEXT, started_at TEXT, finished_at TEXT, run_at TEXT,
              message TEXT, error TEXT, detail TEXT, detail_json TEXT,
              document_id INTEGER, created_at TEXT NOT NULL)
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO automation_runs_old
              (id, automation_id, status, started_at, finished_at, detail_json, created_at)
            SELECT id, automation_id, status, started_at, finished_at, log, started_at
            FROM automation_runs
            """
        )
    )
    op.execute(
        sa.text(
            """
            CREATE TABLE automation_events_old (
              id INTEGER PRIMARY KEY, automation_id INTEGER, run_id INTEGER,
              event_type TEXT, type TEXT, kind TEXT, detail TEXT, detail_json TEXT,
              message TEXT, at TEXT NOT NULL, created_at TEXT,
              connector TEXT, external_event_id TEXT, first_seen_at TEXT, processed_at TEXT)
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO automation_events_old
              (id, connector, external_event_id, first_seen_at, processed_at, at)
            SELECT id, connector, external_event_id, first_seen_at, processed_at, first_seen_at
            FROM automation_events
            """
        )
    )
    op.execute(sa.text("DROP TABLE automation_events"))
    op.execute(sa.text("DROP TABLE automation_runs"))
    op.execute(sa.text("DROP TABLE automations"))
    op.execute(sa.text("ALTER TABLE automations_old RENAME TO automations"))
    op.execute(sa.text("ALTER TABLE automation_runs_old RENAME TO automation_runs"))
    op.execute(sa.text("ALTER TABLE automation_events_old RENAME TO automation_events"))
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_automation_events_connector_event "
            "ON automation_events (connector, external_event_id)"
        )
    )
