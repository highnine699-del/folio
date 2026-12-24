"""Retrieval for the Ask for Help assistant (Phase 9).

A question becomes a safe FTS5 query: plain words from the question are
lower-cased, common question words are removed, each word is quoted and the
words are joined with OR. The raw question text never reaches MATCH. Matches
are ranked with ``bm25(pages_fts)`` and only pages of ARCHIVED documents are
used. The top pages are truncated to a fixed length.

A page is weak when too few of the question's words appear on it. The
coverage threshold was chosen from the measurement fixture in
``tests/fixtures/assistant_eval.py``; see docs/DECISIONS.md.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

TOP_PAGES = 6
MAX_PAGE_CHARS = 2000
CANDIDATE_LIMIT = 60
MAX_QUERY_TERMS = 24
# Chosen from the measurement fixture (see docs/DECISIONS.md).
MIN_COVERAGE = 0.5

_WORD_RE = re.compile(r"\w+", re.UNICODE)

STOPWORDS = frozenset(
    {
        "a",
        "about",
        "after",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "being",
        "between",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "done",
        "for",
        "from",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "more",
        "most",
        "my",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "ours",
        "out",
        "over",
        "please",
        "she",
        "should",
        "so",
        "some",
        "such",
        "tell",
        "than",
        "that",
        "the",
        "their",
        "theirs",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "too",
        "under",
        "up",
        "us",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "yours",
    }
)


@dataclass(frozen=True)
class RetrievedPage:
    page_id: int
    document_id: int
    title: str
    page_no: int
    text: str
    score: float
    coverage: float


def question_terms(question: str) -> list[str]:
    """Plain question words without stop words or repeats."""
    terms: list[str] = []
    seen: set[str] = set()
    for match in _WORD_RE.finditer(str(question or "").lower()):
        term = match.group(0)
        if len(term) < 2 or term in STOPWORDS or term in seen:
            continue
        seen.add(term)
        terms.append(term)
        if len(terms) >= MAX_QUERY_TERMS:
            break
    return terms


def safe_match(question: str) -> str | None:
    """Safe FTS5 MATCH expression from question words, or None when empty."""
    terms = question_terms(question)
    if not terms:
        return None
    return " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)


def _page_words(body: str) -> set[str]:
    return set(_WORD_RE.findall(str(body or "").lower()))


def _term_found(term: str, words: set[str]) -> bool:
    if term in words:
        return True
    if len(term) >= 4:
        prefix = term[:4]
        for word in words:
            if len(word) >= 4 and word.startswith(prefix) and (
                word.startswith(term) or term.startswith(word)
            ):
                return True
    return False


def coverage_for_terms(terms: list[str], body: str) -> float:
    """Share of the question's words that appear on a page."""
    if not terms:
        return 0.0
    words = _page_words(body)
    found = sum(1 for term in terms if _term_found(term, words))
    return found / len(terms)


SNIPPET_CHARS = 240


def highlight_snippet(body: str, question: str, max_chars: int = SNIPPET_CHARS) -> str:
    """Return a snippet with question words in <mark>.

    Every part of the document text is HTML-escaped first. Only the escaped
    words get <mark> markup added, so document text can never inject HTML or
    links.
    """
    raw = str(body or "")
    terms = question_terms(question)
    start = 0
    if terms:
        for match in _WORD_RE.finditer(raw):
            word = match.group(0).lower()
            if any(_term_found(term, {word}) for term in terms):
                start = max(0, match.start() - max_chars // 4)
                break
    snippet = raw[start : start + max_chars]
    parts: list[str] = []
    if start > 0:
        parts.append(html.escape("..."))
    last = 0
    for match in _WORD_RE.finditer(snippet):
        # Escape the plain text before the word, then the word itself, and
        # only then add the <mark> markup.
        parts.append(html.escape(snippet[last : match.start()]))
        word = match.group(0)
        escaped_word = html.escape(word)
        if terms and any(_term_found(term, {word.lower()}) for term in terms):
            parts.append(f"<mark>{escaped_word}</mark>")
        else:
            parts.append(escaped_word)
        last = match.end()
    parts.append(html.escape(snippet[last:]))
    if start + max_chars < len(raw):
        parts.append(html.escape("..."))
    return "".join(parts)


def retrieve_pages(
    session_factory: sessionmaker[Session],
    question: str,
    *,
    limit: int = TOP_PAGES,
    min_coverage: float = MIN_COVERAGE,
) -> list[RetrievedPage]:
    """Return up to ``limit`` archived pages ranked by bm25, weak pages removed."""
    match = safe_match(question)
    if match is None:
        return []
    terms = question_terms(question)
    limit_value = max(int(limit or TOP_PAGES), 1)
    candidate_limit = max(CANDIDATE_LIMIT, limit_value * 10)
    sql = (
        "SELECT p.id AS page_id, p.document_id, d.title, p.page_no, "
        "pages_fts.text, bm25(pages_fts) AS score "
        "FROM pages_fts "
        "JOIN pages p ON p.id = pages_fts.rowid "
        "JOIN documents d ON d.id = p.document_id "
        "WHERE pages_fts MATCH :match AND d.status = 'ARCHIVED' "
        "ORDER BY bm25(pages_fts), d.id DESC, p.page_no "
        "LIMIT :candidate_limit"
    )
    with session_factory() as session:
        rows = session.execute(
            text(sql), {"match": match, "candidate_limit": candidate_limit}
        ).all()
    pages: list[RetrievedPage] = []
    for row in rows:
        body = str(row[4] or "")
        coverage = coverage_for_terms(terms, body)
        if coverage + 1e-9 < min_coverage:
            continue
        pages.append(
            RetrievedPage(
                page_id=int(row[0]),
                document_id=int(row[1]),
                title=str(row[2] or ""),
                page_no=int(row[3]),
                text=body[:MAX_PAGE_CHARS],
                score=float(row[5]),
                coverage=round(coverage, 4),
            )
        )
        if len(pages) >= limit_value:
            break
    return pages
