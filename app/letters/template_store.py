"""Template store: copy Word templates and detect their placeholders.

Placeholder detection uses docxtpl's undeclared-variable listing
(``DocxTemplate.get_undeclared_template_variables``). Each placeholder becomes
one field with a default type ``text`` and a plain label made from the
placeholder name. The supervisor can change the type and label later.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from pathlib import Path
from typing import Any

from docxtpl import DocxTemplate

from app import strings
from app.config import AppConfig
from app.errors import FolioError, ValidationError

logger = logging.getLogger("folio.letters.store")

FIELD_TYPES = ("text", "number", "date")
KINDS = ("letter", "memo", "report")


def humanize(name: str) -> str:
    """Plain label for a placeholder name: recipient_name -> Recipient name."""
    parts = [part for part in re.split(r"[_\-\s]+", (name or "").strip()) if part]
    if not parts:
        return "Field"
    text = " ".join(parts)
    return text[:1].upper() + text[1:]


def detect_placeholders(docx_path: Path | str) -> list[str]:
    """Return the sorted placeholder names in a Word template.

    Raises ValidationError with a plain message when the file cannot be read
    as a Word template.
    """
    try:
        template = DocxTemplate(str(docx_path))
        names = template.get_undeclared_template_variables()
    except Exception as exc:  # docxtpl, zipfile and lxml errors
        logger.warning("Could not read Word template: %s", exc)
        raise ValidationError(strings.t("error_letter_template_bad")) from exc
    clean = sorted({str(name).strip() for name in names if str(name).strip()})
    return clean


def default_fields(placeholders: list[str]) -> list[dict[str, str]]:
    """One text field per placeholder, with a label made from its name."""
    return [
        {"name": name, "type": "text", "label": humanize(name)}
        for name in placeholders
    ]


def fields_from_json(text: str) -> list[dict[str, str]]:
    """Read stored fields_json into a clean list of field dictionaries."""
    try:
        raw: Any = json.loads(text or "[]")
    except (ValueError, TypeError) as exc:
        raise ValidationError(strings.t("error_letter_template_bad")) from exc
    if not isinstance(raw, list):
        raise ValidationError(strings.t("error_letter_template_bad"))
    fields: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValidationError(strings.t("error_letter_template_bad"))
        name = str(item.get("name", "")).strip()
        ftype = str(item.get("type", "text")).strip()
        label = str(item.get("label", "")).strip() or humanize(name)
        if not name:
            raise ValidationError(strings.t("error_letter_template_bad"))
        if ftype not in FIELD_TYPES:
            ftype = "text"
        fields.append({"name": name, "type": ftype, "label": label})
    return fields


def fields_to_json(fields: list[dict[str, str]]) -> str:
    return json.dumps(fields, ensure_ascii=False, sort_keys=True)


def safe_file_stem(name: str, *, fallback: str = "letter", max_len: int = 60) -> str:
    """A safe file name stem: letters, digits, dash and underscore only."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", (name or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_-")
    if not cleaned:
        cleaned = fallback
    return cleaned[:max_len]


def store_template_copy(config: AppConfig, source: Path, name: str) -> str:
    """Copy a Word template into the templates folder. Returns its path
    relative to the data root (posix). Never overwrites another template."""
    directory = config.templates_dir
    try:
        directory.mkdir(parents=True, exist_ok=True)
        data = Path(source).read_bytes()
    except OSError as exc:
        logger.warning("Could not read template file: %s", exc)
        raise ValidationError(strings.t("error_letter_file_not_found")) from exc
    stem = safe_file_stem(name, fallback="template")
    for _attempt in range(20):
        candidate = directory / f"{stem}_{secrets.token_hex(4)}.docx"
        try:
            with open(candidate, "xb") as handle:
                handle.write(data)
                handle.flush()
            return candidate.relative_to(config.data_root).as_posix()
        except FileExistsError:
            continue
        except OSError as exc:
            logger.warning("Could not save template copy: %s", exc)
            raise FolioError(
                strings.t("error_letter_template_copy"), retryable=True
            ) from exc
    raise FolioError(strings.t("error_letter_template_copy"), retryable=True)
