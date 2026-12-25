"""Find Tesseract and check its English language data.

Lookup order (Phase 11 readiness):
1. the ``tesseract_path`` setting
2. the ``FOLIO_TESSERACT_CMD`` environment variable (launcher override)
3. Tesseract on PATH
4. ``C:\\Program Files\\Tesseract-OCR\\tesseract.exe``
5. ``C:\\Program Files (x86)\\Tesseract-OCR\\tesseract.exe``

Only paths and versions are reported. No document text or secret is read.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

SETTING_KEY = "tesseract_path"
ENV_VAR = "FOLIO_TESSERACT_CMD"
LANGUAGE = "eng"
DOWNLOAD_URL = "https://github.com/UB-Mannheim/tesseract/wiki"

_PROGRAM_FILES = (
    ("ProgramFiles", r"C:\Program Files"),
    ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
)


def find_tesseract(
    configured_path: str = "",
    *,
    which: Callable[[str], str | None] | None = None,
    exists: Callable[[str], bool] | None = None,
    env: Mapping[str, str] | None = None,
) -> Path | None:
    """Return the Tesseract executable path, or None when it is not found."""
    which_fn = shutil.which if which is None else which
    exists_fn = os.path.isfile if exists is None else exists
    environ = os.environ if env is None else env

    configured = str(configured_path or "").strip().strip('"')
    if configured:
        candidate = Path(configured)
        if exists_fn(str(candidate)):
            return candidate

    override = str(environ.get(ENV_VAR, "") or "").strip().strip('"')
    if override:
        candidate = Path(override)
        if exists_fn(str(candidate)):
            return candidate

    found = which_fn("tesseract")
    if found:
        return Path(found)

    for variable, default in _PROGRAM_FILES:
        base = str(environ.get(variable) or default)
        candidate = Path(base) / "Tesseract-OCR" / "tesseract.exe"
        if exists_fn(str(candidate)):
            return candidate
    return None


def has_language_data(
    tesseract_path: Path | str,
    language: str = LANGUAGE,
    *,
    runner: Callable[..., Any] | None = None,
) -> bool:
    """True when Tesseract lists the language data (default: eng)."""
    run = subprocess.run if runner is None else runner
    try:
        result = run(
            [str(tesseract_path), "--list-langs"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    output = f"{getattr(result, 'stdout', '') or ''}\n{getattr(result, 'stderr', '') or ''}"
    wanted = language.strip().lower()
    for line in output.splitlines():
        if line.strip().lower() == wanted:
            return True
    return False


def configured_path(settings: Any, actor: Any) -> str:
    """Read the tesseract_path setting, or "" when it cannot be read."""
    if settings is None or actor is None:
        return ""
    try:
        value = settings.get(actor, SETTING_KEY)
    except Exception:  # noqa: BLE001 - keep the UI and selftest alive
        return ""
    return str(value or "")
