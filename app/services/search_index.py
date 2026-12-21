"""Search index helpers for the FTS5 table ``pages_fts``.

``pages_fts`` is a regular FTS5 table that stores its text. One row per page,
with the page id as rowid. Only archived documents are indexed, using the
chosen OCR text of each page. Queries are split into plain words, each word
is quoted (so punctuation and FTS syntax can never break a query) and the
words are joined with an implicit AND.
"""

from __future__ import annotations

import re
from html import escape
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

MAX_QUERY_TERMS = 24
MAX_QUERY_CHARS = 80

# Private control characters mark the matched words in a snippet.
MARK_OPEN = "\x02"
MARK_CLOSE = "\x03"

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def query_terms(query: str) -> list[str]:
    """Plain words from a user query, without duplicates; empty when none."""
    terms: list[str] = []
    seen: set[str] = set()
    used = 0
    for match in _WORD_RE.finditer(query or ""):
        term = match.group(0)
        key = term.lower()
        if key in seen:
            continue
        if terms and used + len(term) > MAX_QUERY_CHARS:
            break
        seen.add(key)
        terms.append(term)
        used += len(term)
        if len(terms) >= MAX_QUERY_TERMS:
            break
    return terms


def match_expression(query: str) -> str | None:
    """Safe FTS5 MATCH expression for a query, or None when there is no word."""
    terms = query_terms(query)
    if not terms:
        return None
    return " ".join('"' + term.replace('"', '""') + '"' for term in terms)


def plain_snippet(raw: str | None) -> str:
    """Snippet text without the highlight markers."""
    if not raw:
        return ""
    return raw.replace(MARK_OPEN, "").replace(MARK_CLOSE, "")


def snippet_html(raw: str | None) -> str:
    """Snippet as small rich text with the matched words in bold and underlined."""
    if not raw:
        return ""
    body = escape(raw, quote=True)
    body = body.replace(MARK_OPEN, "<b><u>").replace(MARK_CLOSE, "</u></b>")
    return body.replace(MARK_OPEN, "").replace(MARK_CLOSE, "")


def set_page_text(session: Session, page_id: int, body: str | None) -> None:
    """Replace the indexed text of one page (same transaction as the caller)."""
    session.execute(text("DELETE FROM pages_fts WHERE rowid = :rowid"), {"rowid": page_id})
    session.execute(
        text("INSERT INTO pages_fts (rowid, text) VALUES (:rowid, :body)"),
        {"rowid": page_id, "body": body or ""},
    )


def clear_index(session: Session) -> None:
    """Remove every indexed page."""
    session.execute(text("DELETE FROM pages_fts"))


def index_archived_documents(session: Session) -> int:
    """Index the chosen OCR text of every page of every archived document."""
    rows: Any = session.execute(
        text(
            "SELECT p.id, COALESCE(r.text, '') "
            "FROM pages p "
            "JOIN documents d ON d.id = p.document_id "
            "LEFT JOIN page_ocr_results r ON r.page_id = p.id "
            "AND r.variant = COALESCE(p.selected_ocr, 'original') "
            "WHERE d.status = 'ARCHIVED' "
            "ORDER BY p.id"
        )
    ).all()
    if rows:
        session.execute(
            text("INSERT INTO pages_fts (rowid, text) VALUES (:rowid, :body)"),
            [{"rowid": row[0], "body": row[1]} for row in rows],
        )
    return len(rows)


def rebuild_index_rows(session: Session) -> int:
    """Clear the index and rebuild it from archived documents."""
    clear_index(session)
    return index_archived_documents(session)
