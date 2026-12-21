"""Naming and folder rules for the archive (specification section 7).

Folder: Department / Year / Document Type / file.pdf
File:   Department_DocType_YYYYMMDD_ShortDescription.pdf

Names are cleaned so they work on Windows and can be browsed by hand.
"""

from __future__ import annotations

import re
from datetime import date

FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WHITESPACE = re.compile(r"\s+")

DEFAULT_DEPARTMENT = "General"
DEFAULT_DOC_TYPE = "Other"
DEFAULT_TITLE = "Document"


def clean_text(value: object, *, fallback: str = "", max_len: int = 80) -> str:
    """Remove characters that are not allowed in Windows paths and tidy spaces."""
    text = FORBIDDEN.sub(" ", str(value or ""))
    text = WHITESPACE.sub(" ", text).strip(" ._-")
    if not text:
        text = fallback
    return text[:max_len].strip(" ._-") or fallback


def parse_doc_date(doc_date: str | None) -> date | None:
    """Parse an ISO date (YYYY-MM-DD). Returns None when it is not valid."""
    value = (doc_date or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _date_bits(doc_date: str | None) -> tuple[str, str]:
    parsed = parse_doc_date(doc_date) or date.today()
    return f"{parsed.year:04d}", parsed.strftime("%Y%m%d")


def short_description(title: str, doc_type: str) -> str:
    """A short description for the file name, made from the title."""
    words = clean_text(title, fallback="", max_len=120).split()
    if not words:
        words = clean_text(doc_type, fallback=DEFAULT_TITLE).split()
    return "_".join(words[:6])


def _file_part(value: str, fallback: str) -> str:
    part = clean_text(value, fallback=fallback)
    return part.replace(" ", "_")


def folder_for(department: str, doc_type: str, doc_date: str | None) -> str:
    """Relative folder under the archive root: Department/Year/Document Type."""
    year, _yyyymmdd = _date_bits(doc_date)
    dept = clean_text(department, fallback=DEFAULT_DEPARTMENT)
    kind = clean_text(doc_type, fallback=DEFAULT_DOC_TYPE)
    return f"{dept}/{year}/{kind}"


def file_name_for(
    department: str, doc_type: str, doc_date: str | None, title: str
) -> str:
    """File name: Department_DocType_YYYYMMDD_ShortDescription.pdf."""
    _year, yyyymmdd = _date_bits(doc_date)
    dept = _file_part(department, DEFAULT_DEPARTMENT)
    kind = _file_part(doc_type, DEFAULT_DOC_TYPE)
    short = short_description(title, doc_type)
    return f"{dept}_{kind}_{yyyymmdd}_{short}.pdf"
