"""Phase 0 migration tests: foundational tables only, FTS5, pragmas, defaults."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.config import DEFAULT_SETTINGS
from app.db.session import open_database, pragma_value

FOUNDATIONAL_TABLES = {
    "users",
    "source_files",
    "documents",
    "document_source_ranges",
    "pages",
    "page_ocr_results",
    "document_files",
    "ingest_jobs",
    "job_documents",
    "job_events",
    "provenance_log",
    "audit_log",
    "app_settings",
    "pages_fts",
}

LATER_PHASE_TABLES = {
    "page_embeddings",
}


@pytest.fixture
def db(tmp_path):
    database = open_database(tmp_path / "folio.db", migrate=True)
    try:
        yield database
    finally:
        database.close()


def _table_names(engine) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type IN ('table','view')")
        ).scalars()
        return set(rows)


def test_initial_migration_creates_foundational_tables(db):
    names = _table_names(db.engine)
    missing = FOUNDATIONAL_TABLES - names
    assert not missing, f"missing foundational tables: {missing}"


def test_later_phase_tables_are_not_created_in_phase_0(db):
    names = _table_names(db.engine)
    leaked = LATER_PHASE_TABLES & names
    assert not leaked, f"later-phase tables created too early: {leaked}"


def test_usage_ledger_table_exists_for_local_usage_counts(db):
    names = _table_names(db.engine)
    assert "usage_ledger" in names
    with db.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO usage_ledger (feature, units, at) "
                "VALUES ('gemini_calls', 1, '2026-12-24T10:00:00+00:00')"
            )
        )
        total = conn.execute(
            text("SELECT SUM(units) FROM usage_ledger WHERE feature = 'gemini_calls'")
        ).scalar_one()
    assert total == 1


def test_pages_fts_is_a_regular_fts5_table(db):
    with db.engine.connect() as conn:
        sql = conn.execute(
            text("SELECT sql FROM sqlite_master WHERE name = 'pages_fts'")
        ).scalar_one()
    assert sql is not None
    assert "USING fts5" in sql
    assert "content=''" not in sql.replace(" ", "")
    # A regular FTS table stores its text, so it can return snippets.
    with db.engine.begin() as conn:
        conn.execute(text("INSERT INTO pages_fts (rowid, text) VALUES (7, 'Rent receipt')"))
        hit = conn.execute(
            text("SELECT rowid, snippet(pages_fts, 0, '[', ']', '...', 5) FROM pages_fts WHERE pages_fts MATCH 'rent'")
        ).one()
    assert hit[0] == 7
    assert "[Rent]" in hit[1]


def test_default_settings_are_seeded(db):
    with db.engine.connect() as conn:
        rows = dict(conn.execute(text("SELECT key, value FROM app_settings")).all())
    for key, value in DEFAULT_SETTINGS.items():
        assert rows[key] == value
    assert rows["font_scale"] == "1.25"
    assert rows["high_contrast"] == "off"
    assert rows["pin_max_attempts"] == "5"
    assert rows["pin_lockout_minutes"] == "10"


def test_wal_mode_and_foreign_keys_are_on(db):
    assert pragma_value(db.engine, "journal_mode").lower() == "wal"
    assert pragma_value(db.engine, "foreign_keys") == 1


def test_foreign_keys_are_enforced(db):
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO document_source_ranges (document_id, source_file_id, start_page, end_page) "
                "VALUES (999, 999, 1, 2)"
            )
        )


def test_templates_table_holds_phase_5_rows(db):
    import json

    fields = json.dumps([{"name": "name", "type": "text", "label": "Name"}])
    with db.engine.begin() as conn:
        conn.execute(
            __import__("sqlalchemy").text(
                "INSERT INTO templates (name, kind, file_path, fields_json, created_at) "
                "VALUES (:name, :kind, :path, :fields, :created)"
            ),
            {
                "name": "Offer letter",
                "kind": "letter",
                "path": "templates/offer_abc.docx",
                "fields": fields,
                "created": "2026-12-21T00:00:00+00:00",
            },
        )
    with db.engine.connect() as conn:
        count = conn.execute(
            __import__("sqlalchemy").text("SELECT COUNT(*) FROM templates")
        ).scalar_one()
    assert count == 1


def test_connectors_table_holds_phase_6_rows(db):
    import json

    scopes = json.dumps(["drive.file"])
    with db.engine.begin() as conn:
        conn.execute(
            __import__("sqlalchemy").text(
                "INSERT INTO connectors (provider, account_email, status, scopes, connected_at, created_at) "
                "VALUES (:provider, :email, :status, :scopes, :connected, :created)"
            ),
            {
                "provider": "google",
                "email": "ada@example.com",
                "status": "connected",
                "scopes": scopes,
                "connected": "2026-12-21T00:00:00+00:00",
                "created": "2026-12-21T00:00:00+00:00",
            },
        )
    with db.engine.connect() as conn:
        count = conn.execute(
            __import__("sqlalchemy").text("SELECT COUNT(*) FROM connectors")
        ).scalar_one()
    assert count == 1


def test_source_file_hash_is_unique(db):
    insert = text(
        "INSERT INTO source_files (sha256, original_path, page_count, imported_at) "
        "VALUES ('abc', 'originals/x.pdf', 1, '2026-12-20T00:00:00+00:00')"
    )
    with db.engine.begin() as conn:
        conn.execute(insert)
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(insert)


def test_audit_log_requires_valid_event_class(db):
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO audit_log (event_class, action, at) "
                "VALUES ('secret', 'x', '2026-12-20T00:00:00+00:00')"
            )
        )


def test_document_file_needs_a_parent(db):
    with db.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO documents (status, created_at) "
                "VALUES ('RECEIVED', '2026-12-20T00:00:00+00:00')"
            )
        )
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO document_files (document_id, file_role, file_path, sha256, created_at) "
                "VALUES (1, 'page_render', 'derivatives/p1.png', 'h', '2026-12-20T00:00:00+00:00')"
            )
        )


def test_job_documents_links_job_and_document(db):
    with db.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ingest_jobs (source, status, created_at) "
                "VALUES ('folder', 'pending', '2026-12-20T00:00:00+00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO documents (status, created_at) "
                "VALUES ('RECEIVED', '2026-12-20T00:00:00+00:00')"
            )
        )
        conn.execute(text("INSERT INTO job_documents (job_id, document_id) VALUES (1, 1)"))
    with pytest.raises(IntegrityError), db.engine.begin() as conn:
        conn.execute(text("INSERT INTO job_documents (job_id, document_id) VALUES (1, 1)"))
