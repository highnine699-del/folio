"""Rule-based suggestions: dates and a keyword map in an editable settings file.

Rules propose a title, document type, department, date, folder and file name.
Dates include day-month-year forms common in Nigeria (12/03/2026, 12-03-2026,
12th March 2026). The keyword map lives in <data root>/settings/doc_types.json
and is re-read on every run, so the user can edit it without a restart.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.config import AppConfig
from app.errors import FolioError, ValidationError
from app.pipeline import naming

logger = logging.getLogger("folio.pipeline")

DEFAULT_KEYWORD_MAP: dict[str, dict[str, list[str]]] = {
    "documents": {
        "Receipt": ["receipt", "paid", "payment", "invoice", "fees", "bursary"],
        "Letter": ["letter", "dear", "yours faithfully", "sincerely", "kindly"],
        "Memo": ["memorandum", "memo", "internal", "circular"],
        "Form": ["form", "application", "please complete", "questionnaire"],
        "Certificate": ["certificate", "certify", "awarded", "completed her", "completed his"],
        "Report": ["report", "summary", "findings", "statement of"],
        "ID Card": ["identity card", "identification", "student id", "staff id"],
        "Transcript": ["transcript", "results", "grades", "academic record"],
    },
    "departments": {
        "Accounts": ["accounts", "bursar", "payment", "invoice", "fees", "salary"],
        "Registrar": ["registrar", "registration", "admission", "academic", "session"],
        "Health": ["health", "clinic", "medical", "patient", "hospital"],
        "Human Resources": ["human resources", "staff", "leave", "employment", "appointment"],
        "Library": ["library", "book", "borrow", "overdue"],
    },
}

MONTH_NAMES: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_MONTH_PATTERN = "|".join(sorted(MONTH_NAMES, key=len, reverse=True))

ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DAY_MONTH_NAME_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_PATTERN})\s*,?\s*(\d{{4}})\b", re.IGNORECASE
)
MONTH_DAY_NAME_RE = re.compile(
    rf"\b({_MONTH_PATTERN})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})\b", re.IGNORECASE
)
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{4})\b")


@dataclass(frozen=True)
class Suggestion:
    title: str
    doc_type: str
    department: str
    doc_date: str
    folder_path: str
    file_name: str
    confidence: float
    source: str = "rules"


# -- editable keyword map -------------------------------------------------
def keyword_map_path(config: AppConfig) -> Path:
    return config.settings_dir / "doc_types.json"


def ensure_keyword_map(config: AppConfig) -> Path:
    """Create the editable keyword map file with the defaults if it is missing."""
    path = keyword_map_path(config)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(DEFAULT_KEYWORD_MAP, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return path


def _clean_mapping(value: object) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        raise TypeError("mapping must be an object")
    result: dict[str, list[str]] = {}
    for name, keywords in value.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("mapping name must be text")
        if not isinstance(keywords, list) or not all(
            isinstance(item, str) for item in keywords
        ):
            raise TypeError("keywords must be a list of words")
        result[name.strip()] = [item for item in keywords if item.strip()]
    return result


def load_keyword_map(config: AppConfig) -> dict[str, dict[str, list[str]]]:
    """Read the editable keyword map. Bad or missing files fall back to defaults."""
    path = ensure_keyword_map(config)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError("top level must be an object")
        documents = _clean_mapping(data.get("documents", {}))
        departments = _clean_mapping(data.get("departments", {}))
        if not documents and not departments:
            raise ValueError("map is empty")
        return {"documents": documents, "departments": departments}
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("Keyword map could not be read; using defaults: %s", exc)
        return copy.deepcopy(DEFAULT_KEYWORD_MAP)


# -- dates ----------------------------------------------------------------
def _valid_iso(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_date(text: str) -> str | None:
    """Find the first valid date in the text and return it as YYYY-MM-DD.

    Day-month-year is the office convention in Nigeria, so 12/03/2026 means
    12 March 2026. A numeric date that only works month-first is accepted too.
    """
    if not text:
        return None
    candidates: list[tuple[int, str]] = []
    for match in ISO_DATE_RE.finditer(text):
        year, month, day = (int(part) for part in match.groups())
        iso = _valid_iso(year, month, day)
        if iso:
            candidates.append((match.start(), iso))
    for match in DAY_MONTH_NAME_RE.finditer(text):
        day = int(match.group(1))
        month = MONTH_NAMES[match.group(2).lower()]
        year = int(match.group(3))
        iso = _valid_iso(year, month, day)
        if iso:
            candidates.append((match.start(), iso))
    for match in MONTH_DAY_NAME_RE.finditer(text):
        month = MONTH_NAMES[match.group(1).lower()]
        day = int(match.group(2))
        year = int(match.group(3))
        iso = _valid_iso(year, month, day)
        if iso:
            candidates.append((match.start(), iso))
    for match in NUMERIC_DATE_RE.finditer(text):
        first, second, year = (int(part) for part in match.groups())
        iso = _valid_iso(year, second, first) or _valid_iso(year, first, second)
        if iso:
            candidates.append((match.start(), iso))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][1]


# -- keywords -------------------------------------------------------------
def _match_mapping(text_lower: str, mapping: dict[str, list[str]]) -> tuple[str | None, int]:
    best_name: str | None = None
    best_score = 0
    for name, keywords in mapping.items():
        score = 0
        for keyword in keywords:
            word = keyword.strip().lower()
            if not word:
                continue
            score += len(re.findall(rf"\b{re.escape(word)}\b", text_lower))
        if score > best_score:
            best_score = score
            best_name = name
    return best_name, best_score


def _first_line_title(text: str) -> str:
    for raw_line in (text or "").splitlines():
        line = naming.clean_text(raw_line, fallback="", max_len=80)
        if line:
            return line
    return ""


# -- suggestions ----------------------------------------------------------
def build_suggestion(
    *,
    title: str,
    doc_type: str,
    department: str,
    doc_date: str | None,
    confidence: float,
    source: str,
) -> Suggestion:
    """Fill gaps with plain defaults and compute the folder and file name."""
    clean_title = naming.clean_text(title, fallback="", max_len=80)
    clean_type = naming.clean_text(doc_type, fallback=naming.DEFAULT_DOC_TYPE, max_len=60)
    clean_dept = naming.clean_text(
        department, fallback=naming.DEFAULT_DEPARTMENT, max_len=60
    )
    if not clean_title:
        clean_title = clean_type
    parsed = naming.parse_doc_date(doc_date)
    iso_date = parsed.isoformat() if parsed else date.today().isoformat()
    folder = naming.folder_for(clean_dept, clean_type, iso_date)
    file_name = naming.file_name_for(clean_dept, clean_type, iso_date, clean_title)
    return Suggestion(
        title=clean_title,
        doc_type=clean_type,
        department=clean_dept,
        doc_date=iso_date,
        folder_path=folder,
        file_name=file_name,
        confidence=round(max(0.0, min(1.0, float(confidence))), 2),
        source=source,
    )


def suggest_from_text(text: str, config: AppConfig) -> Suggestion:
    """Rule-based suggestion from the read text."""
    mapping = load_keyword_map(config)
    body = text or ""
    lowered = body.lower()
    doc_type, type_score = _match_mapping(lowered, mapping["documents"])
    department, dept_score = _match_mapping(lowered, mapping["departments"])
    doc_date = extract_date(body)
    title = _first_line_title(body) or (doc_type or naming.DEFAULT_DOC_TYPE)
    confidence = 0.4
    if doc_type:
        confidence += 0.2 + min(0.1, 0.02 * type_score)
    if department:
        confidence += 0.2 + min(0.1, 0.02 * dept_score)
    if doc_date:
        confidence += 0.1
    return build_suggestion(
        title=title,
        doc_type=doc_type or naming.DEFAULT_DOC_TYPE,
        department=department or naming.DEFAULT_DEPARTMENT,
        doc_date=doc_date,
        confidence=confidence,
        source="rules",
    )


def merge_ai_suggestion(rules: Suggestion, ai: object) -> Suggestion:
    """Use the validated AI suggestion for the fields it provides."""
    return build_suggestion(
        title=ai.title,  # type: ignore[attr-defined]
        doc_type=ai.doc_type,  # type: ignore[attr-defined]
        department=ai.department,  # type: ignore[attr-defined]
        doc_date=ai.doc_date,  # type: ignore[attr-defined]
        confidence=ai.confidence,  # type: ignore[attr-defined]
        source="ai",
    )


def suggest_document(text: str, config: AppConfig, provider: object | None = None) -> Suggestion:
    """Rules first, then the AI provider when one is set. AI output is only a suggestion."""
    rules = suggest_from_text(text, config)
    if provider is None:
        return rules
    from app.ai.validation import parse_ai_suggestion

    try:
        raw = provider.suggest(text=text, rule_suggestion=rules)  # type: ignore[attr-defined]
        if raw is None:
            return rules
        parsed = parse_ai_suggestion(raw)
        return merge_ai_suggestion(rules, parsed)
    except ValidationError as exc:
        logger.info("AI suggestion rejected: %s", exc.message)
        return rules
    except FolioError as exc:
        logger.info("AI suggestion unavailable: %s", exc.message)
        return rules
    except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as exc:
        logger.warning("AI suggestion failed: %s", exc)
        return rules
