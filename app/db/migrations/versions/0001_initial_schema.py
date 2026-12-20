"""Initial Folio schema: Phase 0 foundational tables (specification 16.5).

Later-phase tables are created by their own migrations in the phase that
introduces them (16.5A).

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-20
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

# Exact foundational definitions from specification 16.5.
FOUNDATIONAL_TABLES = [
    """
    CREATE TABLE users (
      id INTEGER PRIMARY KEY, name TEXT NOT NULL,
      role TEXT NOT NULL CHECK (role IN ('operator','supervisor')),
      pin_hash TEXT NOT NULL, failed_attempts INTEGER NOT NULL DEFAULT 0,
      locked_until TEXT, created_at TEXT NOT NULL)
    """,
    """
    CREATE TABLE source_files (
      id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE,
      original_path TEXT NOT NULL, page_count INTEGER NOT NULL,
      imported_at TEXT NOT NULL, last_verified_at TEXT)
    """,
    """
    CREATE TABLE documents (
      id INTEGER PRIMARY KEY, title TEXT, doc_type TEXT, department TEXT,
      doc_date TEXT, folder_path TEXT,
      status TEXT NOT NULL CHECK (status IN ('RECEIVED','HASHED','ENHANCED','READ','SUGGESTED',
        'AWAITING_REVIEW','APPROVED','ARCHIVED','DUPLICATE','REJECTED','FAILED')),
      confirmed_by INTEGER REFERENCES users(id), confirmed_at TEXT,
      created_at TEXT NOT NULL)
    """,
    """
    CREATE TABLE document_source_ranges (
      id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
      source_file_id INTEGER NOT NULL REFERENCES source_files(id),
      start_page INTEGER NOT NULL, end_page INTEGER NOT NULL,
      CHECK (end_page >= start_page))
    """,
    """
    CREATE TABLE pages (
      id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
      page_no INTEGER NOT NULL,
      source_file_id INTEGER NOT NULL REFERENCES source_files(id),
      source_page_no INTEGER NOT NULL,
      selected_ocr TEXT CHECK (selected_ocr IN ('original','enhanced')),
      UNIQUE (document_id, page_no))
    """,
    """
    CREATE TABLE page_ocr_results (
      id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES pages(id),
      variant TEXT NOT NULL CHECK (variant IN ('original','enhanced')),
      text TEXT NOT NULL, confidence REAL,
      UNIQUE (page_id, variant))
    """,
    """
    CREATE TABLE document_files (
      id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
      page_id INTEGER REFERENCES pages(id),
      file_role TEXT NOT NULL CHECK (file_role IN ('page_render','page_enhanced','searchable_pdf','pdfa','other')),
      file_path TEXT NOT NULL, sha256 TEXT NOT NULL,
      parent_source_file_id INTEGER REFERENCES source_files(id),
      parent_document_file_id INTEGER REFERENCES document_files(id),
      created_at TEXT NOT NULL,
      CHECK (parent_source_file_id IS NOT NULL OR parent_document_file_id IS NOT NULL))
    """,
    """
    CREATE TABLE ingest_jobs (
      id INTEGER PRIMARY KEY, source TEXT NOT NULL, source_ref TEXT,
      status TEXT NOT NULL, current_stage TEXT,
      source_file_id INTEGER REFERENCES source_files(id), created_at TEXT NOT NULL)
    """,
    """
    CREATE TABLE job_documents (
      job_id INTEGER NOT NULL REFERENCES ingest_jobs(id),
      document_id INTEGER NOT NULL REFERENCES documents(id),
      PRIMARY KEY (job_id, document_id))
    """,
    """
    CREATE TABLE job_events (
      id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES ingest_jobs(id),
      stage TEXT NOT NULL, outcome TEXT NOT NULL,
      retryable INTEGER NOT NULL DEFAULT 0, error_message TEXT, at TEXT NOT NULL)
    """,
    """
    CREATE TABLE provenance_log (
      id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
      stage TEXT NOT NULL, detail_json TEXT, at TEXT NOT NULL)
    """,
    """
    CREATE TABLE audit_log (
      id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id),
      event_class TEXT NOT NULL CHECK (event_class IN ('read','change','admin')),
      action TEXT NOT NULL, target TEXT, at TEXT NOT NULL)
    """,
    """
    CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)
    """,
    # Regular FTS5 table that stores its text, so snippets and highlighting work.
    """
    CREATE VIRTUAL TABLE pages_fts USING fts5(text, tokenize='porter unicode61')
    """,
]

DEFAULT_SETTINGS = {
    "font_scale": "1.25",
    "high_contrast": "off",
    "ocr_language": "eng",
    "ocr_confidence_threshold": "70",
    "ai_provider": "none",
    "lock_after_minutes": "15",
    "pin_max_attempts": "5",
    "pin_lockout_minutes": "10",
    "archive_root": "",
    "incoming_folder": "",
}


def upgrade() -> None:
    for statement in FOUNDATIONAL_TABLES:
        op.execute(sa.text(statement))

    settings_table = sa.table(
        "app_settings", sa.column("key", sa.Text), sa.column("value", sa.Text)
    )
    op.bulk_insert(
        settings_table,
        [{"key": key, "value": value} for key, value in DEFAULT_SETTINGS.items()],
    )


def downgrade() -> None:
    for table in (
        "pages_fts",
        "app_settings",
        "audit_log",
        "provenance_log",
        "job_events",
        "job_documents",
        "ingest_jobs",
        "document_files",
        "page_ocr_results",
        "pages",
        "document_source_ranges",
        "documents",
        "source_files",
        "users",
    ):
        op.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))
