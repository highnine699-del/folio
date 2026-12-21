"""Filler: check and format field values, render Word output, make PDF.

Dates are typed as the user expects in Nigeria: day first (12/03/2026) or a
month name (12 March 2026), or ISO (2026-03-12). They are written into the
letter as ``12 March 2026``. Numbers may contain commas or spaces.

PDF output tries docx2pdf first (Microsoft Word must be installed), then
LibreOffice headless (``soffice`` or ``libreoffice`` on the PATH). When neither
works, the caller gets ``None`` and offers the Word file only with a plain
message.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from docxtpl import DocxTemplate

from app import strings
from app.errors import ValidationError

logger = logging.getLogger("folio.letters.filler")

MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

DATE_INPUT_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%d %B, %Y",
    "%d %b, %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
)

NUMBER_RE = re.compile(r"^[+-]?\d[\d,\s]*(\.\d+)?$")


def parse_date(text: str) -> datetime | None:
    """Parse a typed date. Returns None when the text is not a date."""
    clean = " ".join((text or "").split())
    if not clean:
        return None
    for fmt in DATE_INPUT_FORMATS:
        try:
            return datetime.strptime(clean, fmt)
        except ValueError:
            continue
    return None


def format_date(value: datetime) -> str:
    """The date as it appears in the letter: 12 March 2026."""
    return f"{value.day} {MONTH_NAMES[value.month - 1]} {value.year}"


def _raw_text(raw: object) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bool):
        return ""
    if isinstance(raw, (int, float)):
        return str(raw)
    if isinstance(raw, str):
        return raw.strip()
    return ""


def prepare_values(
    fields: list[dict[str, str]], values: dict[str, object]
) -> dict[str, str]:
    """Check every field has a value and format it for the letter.

    Missing values are reported by the field label shown to staff. Types are
    checked after that: dates are formatted, numbers must look like numbers.
    """
    if not isinstance(values, dict):
        values = {}
    missing: list[str] = []
    for field in fields:
        label = field.get("label") or field.get("name", "")
        if not _raw_text(values.get(field["name"])):
            missing.append(label)
    if missing:
        if len(missing) == 1:
            raise ValidationError(
                strings.t("error_field_required", field=missing[0])
            )
        raise ValidationError(
            strings.t("error_letter_missing_fields", fields=", ".join(missing))
        )
    clean: dict[str, str] = {}
    for field in fields:
        name = field["name"]
        label = field.get("label") or name
        text = _raw_text(values.get(name))
        ftype = field.get("type", "text")
        if ftype == "date":
            parsed = parse_date(text)
            if parsed is None:
                raise ValidationError(
                    strings.t("error_letter_bad_date", field=label)
                )
            clean[name] = format_date(parsed)
        elif ftype == "number":
            if not NUMBER_RE.fullmatch(text):
                raise ValidationError(
                    strings.t("error_letter_bad_number", field=label)
                )
            clean[name] = text
        else:
            clean[name] = text
    return clean


def render_docx(
    template_path: Path | str, context: dict[str, str], output_path: Path | str
) -> None:
    """Fill the template and save a new Word file.

    autoescape is on so that values with &, < or > stay valid Word XML and
    show exactly as typed.
    """
    template = DocxTemplate(str(template_path))
    template.render(context, autoescape=True)
    template.save(str(output_path))


def _word_to_pdf(docx_path: Path, pdf_path: Path) -> bool:
    """Try docx2pdf (Microsoft Word on Windows). Returns True when a PDF
    file was written."""
    try:
        import docx2pdf  # type: ignore[import-not-found]
    except ImportError:
        return False
    try:
        docx2pdf.convert(str(docx_path), str(pdf_path))
    except Exception:
        logger.exception("docx2pdf could not make a PDF")
        return False
    return pdf_path.is_file() and pdf_path.stat().st_size > 0


def _libreoffice_to_pdf(docx_path: Path, pdf_path: Path) -> bool:
    """Try LibreOffice headless. Returns True when a PDF file was written."""
    for name in ("soffice", "libreoffice"):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                completed = subprocess.run(
                    [
                        exe,
                        "--headless",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        tmp,
                        str(docx_path),
                    ],
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                produced = Path(tmp) / f"{docx_path.stem}.pdf"
                if completed.returncode != 0 or not produced.is_file():
                    logger.info("LibreOffice could not make a PDF")
                    continue
                if produced.stat().st_size <= 0:
                    continue
                shutil.move(str(produced), str(pdf_path))
                return True
        except (OSError, subprocess.SubprocessError) as exc:  # LibreOffice may be missing
            logger.info("LibreOffice could not run: %s", exc)
            continue
    return False


def convert_to_pdf(docx_path: Path | str, pdf_path: Path | str) -> str | None:
    """Make a PDF from a Word file. Returns the PDF path, or None when
    Microsoft Word and LibreOffice are both missing or failed."""
    docx = Path(docx_path)
    pdf = Path(pdf_path)
    try:
        pdf.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("Could not prepare the PDF folder: %s", exc)
        return None
    if _word_to_pdf(docx, pdf):
        return str(pdf)
    if _libreoffice_to_pdf(docx, pdf):
        return str(pdf)
    return None
