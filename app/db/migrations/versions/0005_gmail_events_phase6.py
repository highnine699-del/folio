"""Phase 6/7: event keys on automation_events (specification 16.5A).

Adds connector + external_event_id with a UNIQUE index so an external event
is processed only once. Revision ID: 0005_gmail_events
Revises: 0004_automations
Create Date: 2026-12-21
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005_gmail_events"
down_revision = "0004_automations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE automations ADD COLUMN trigger_json TEXT"))
    op.execute(sa.text("ALTER TABLE automations ADD COLUMN actions_json TEXT"))
    op.execute(sa.text("ALTER TABLE automation_events ADD COLUMN connector TEXT"))
    op.execute(sa.text("ALTER TABLE automation_events ADD COLUMN external_event_id TEXT"))
    op.execute(sa.text("ALTER TABLE automation_events ADD COLUMN first_seen_at TEXT"))
    op.execute(sa.text("ALTER TABLE automation_events ADD COLUMN processed_at TEXT"))
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_automation_events_connector_event "
            "ON automation_events (connector, external_event_id)"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_automation_events_connector_event"))
    # SQLite cannot drop columns easily; rebuild the table without the new columns.
    op.execute(sa.text("ALTER TABLE automation_events RENAME TO automation_events_old"))
    op.execute(
        sa.text(
            """CREATE TABLE automation_events (
              id INTEGER PRIMARY KEY, connector TEXT, external_event_id TEXT,
              first_seen_at TEXT, processed_at TEXT,
              automation_id INTEGER REFERENCES automations(id),
              run_id INTEGER REFERENCES automation_runs(id),
              event_type TEXT, type TEXT, kind TEXT, detail TEXT, detail_json TEXT,
              message TEXT, at TEXT NOT NULL, created_at TEXT)"""
        )
    )
    op.execute(sa.text("DROP TABLE automation_events_old"))
