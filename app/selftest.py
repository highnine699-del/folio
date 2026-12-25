"""Self-test for the Windows readiness checks.

Run with ``python -m app.main selftest``. Each check prints PASS, FAIL or
OPTIONAL in plain words. Only versions, paths and backend names are printed.
No secret, document text or question text is printed or logged.
"""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app import strings
from app import tesseract as tesseract_lookup
from app.ai import key_store
from app.config import SUBFOLDERS, AppConfig, get_config
from app.db.models import AppSetting
from app.db.session import open_database

STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_OPTIONAL = "optional"


@dataclass(frozen=True)
class CheckResult:
    key: str
    status: str
    detail: str


def check_python(version_info: Any = None) -> CheckResult:
    info = sys.version_info if version_info is None else version_info
    try:
        parts = tuple(int(part) for part in tuple(info)[:3])
    except (TypeError, ValueError):
        return CheckResult("python", STATUS_FAIL, strings.t("selftest_python_error"))
    version = ".".join(str(part) for part in parts)
    if parts[:2] >= (3, 11):
        return CheckResult(
            "python", STATUS_PASS, strings.t("selftest_python_ok", version=version)
        )
    return CheckResult(
        "python", STATUS_FAIL, strings.t("selftest_python_old", version=version)
    )


def check_tesseract(
    configured_path: str = "",
    *,
    finder: Callable[[str], Path | None] | None = None,
    language_checker: Callable[[Path | str], bool] | None = None,
) -> CheckResult:
    find = tesseract_lookup.find_tesseract if finder is None else finder
    try:
        path = find(configured_path)
    except Exception:  # noqa: BLE001 - a check must never crash the report
        path = None
    if path is None:
        return CheckResult(
            "tesseract", STATUS_FAIL, strings.t("selftest_tesseract_missing")
        )
    check = (
        tesseract_lookup.has_language_data
        if language_checker is None
        else language_checker
    )
    try:
        ok = bool(check(path))
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        return CheckResult(
            "tesseract",
            STATUS_FAIL,
            strings.t("selftest_tesseract_no_english", path=str(path)),
        )
    return CheckResult(
        "tesseract",
        STATUS_PASS,
        strings.t("selftest_tesseract_found", path=str(path)),
    )


def check_opencv() -> CheckResult:
    try:
        import cv2

        version = str(getattr(cv2, "__version__", "") or "unknown")
    except Exception:  # noqa: BLE001
        return CheckResult(
            "opencv", STATUS_FAIL, strings.t("selftest_opencv_missing")
        )
    return CheckResult(
        "opencv", STATUS_PASS, strings.t("selftest_opencv_ok", version=version)
    )


def check_pymupdf() -> CheckResult:
    try:
        import pymupdf

        version = str(
            getattr(pymupdf, "__version__", "")
            or getattr(pymupdf, "VersionBind", "")
            or "unknown"
        )
    except Exception:  # noqa: BLE001
        return CheckResult(
            "pymupdf", STATUS_FAIL, strings.t("selftest_pymupdf_missing")
        )
    return CheckResult(
        "pymupdf", STATUS_PASS, strings.t("selftest_pymupdf_ok", version=version)
    )


def check_keyring(
    available_checker: Callable[[], bool] | None = None,
    backend_reader: Callable[[], str] | None = None,
) -> CheckResult:
    available = key_store.keyring_available if available_checker is None else available_checker
    try:
        ok = bool(available())
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        return CheckResult(
            "keyring", STATUS_FAIL, strings.t("selftest_keyring_missing")
        )
    reader = key_store.keyring_backend_name if backend_reader is None else backend_reader
    try:
        backend = str(reader() or "unknown")
    except Exception:  # noqa: BLE001
        backend = "unknown"
    return CheckResult(
        "keyring", STATUS_PASS, strings.t("selftest_keyring_ok", backend=backend)
    )


def _database_check(config: AppConfig) -> tuple[CheckResult, str]:
    """Open and migrate the database. Return the result and tesseract_path."""
    setting = ""
    try:
        db = open_database(config.db_path, migrate=True)
        try:
            with db.session() as session:
                row = session.get(AppSetting, tesseract_lookup.SETTING_KEY)
                setting = row.value if row is not None else ""
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        return (
            CheckResult(
                "database", STATUS_FAIL, strings.t("selftest_database_fail")
            ),
            "",
        )
    return (
        CheckResult(
            "database", STATUS_PASS, strings.t("selftest_database_ok")
        ),
        setting,
    )


def check_folders(config: AppConfig) -> CheckResult:
    unwritable: list[str] = []
    try:
        config.ensure_dirs()
    except OSError:
        return CheckResult(
            "folders", STATUS_FAIL, strings.t("selftest_folders_fail", folders="data folder")
        )
    for sub in SUBFOLDERS:
        probe = config.data_root / sub / f".write-test-{uuid.uuid4().hex}.tmp"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError:
            unwritable.append(sub)
    if unwritable:
        return CheckResult(
            "folders",
            STATUS_FAIL,
            strings.t("selftest_folders_fail", folders=", ".join(unwritable)),
        )
    return CheckResult(
        "folders", STATUS_PASS, strings.t("selftest_folders_ok")
    )


def find_pdf_tool(
    *,
    which: Callable[[str], str | None] | None = None,
    exists: Callable[[str], bool] | None = None,
    env: dict[str, str] | None = None,
) -> str | None:
    """Return "LibreOffice" or "Microsoft Word" when one is present."""
    which_fn = shutil.which if which is None else which
    exists_fn = os.path.isfile if exists is None else exists
    environ = os.environ if env is None else env
    for name, label in (("soffice", "LibreOffice"), ("libreoffice", "LibreOffice")):
        if which_fn(name):
            return label
    for variable, default in (
        ("ProgramFiles", r"C:\Program Files"),
        ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
    ):
        base = str(environ.get(variable) or default)
        for sub in (
            Path("Microsoft Office") / "root" / "Office16" / "WINWORD.EXE",
            Path("Microsoft Office") / "Office16" / "WINWORD.EXE",
        ):
            candidate = str(Path(base) / sub)
            if exists_fn(candidate):
                return "Microsoft Word"
    if which_fn("winword"):
        return "Microsoft Word"
    return None


def check_pdf_tool(*, finder: Callable[[], str | None] | None = None) -> CheckResult:
    find = find_pdf_tool if finder is None else finder
    try:
        tool = find()
    except Exception:  # noqa: BLE001
        tool = None
    if tool:
        return CheckResult(
            "pdf_tool", STATUS_PASS, strings.t("selftest_pdf_tool_ok", tool=tool)
        )
    return CheckResult(
        "pdf_tool", STATUS_OPTIONAL, strings.t("selftest_pdf_tool_missing")
    )


def gmail_config_location(
    config: AppConfig,
    *,
    env: dict[str, str] | None = None,
) -> str | None:
    """Return where a Gmail client config is, or None. Never reads the file."""
    environ = os.environ if env is None else env
    candidates: list[Path] = []
    env_path = environ.get("FOLIO_GOOGLE_CLIENT_CONFIG")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.append(Path(config.data_root) / "settings" / "google_client.json")
    for path in candidates:
        try:
            if path.is_file():
                return str(path)
        except OSError:
            continue
    if isinstance(getattr(config, "google_client_config", None), dict):
        return "app config"
    return None


def check_gmail_config(
    config: AppConfig,
    *,
    locator: Callable[[AppConfig], str | None] | None = None,
) -> CheckResult:
    find = gmail_config_location if locator is None else locator
    try:
        location = find(config)
    except Exception:  # noqa: BLE001
        location = None
    if location is None:
        return CheckResult(
            "gmail", STATUS_OPTIONAL, strings.t("selftest_gmail_missing")
        )
    return CheckResult(
        "gmail", STATUS_PASS, strings.t("selftest_gmail_ok", path=location)
    )


def _status_label(status: str) -> str:
    if status == STATUS_PASS:
        return strings.t("selftest_status_pass")
    if status == STATUS_FAIL:
        return strings.t("selftest_status_fail")
    return strings.t("selftest_status_optional")


def _line(result: CheckResult) -> str:
    name = strings.t(f"selftest_name_{result.key}")
    return f"[{_status_label(result.status)}] {name}: {result.detail}"


def _finish(lines: list[str], out: Callable[[str], Any] | None, config: AppConfig, code: int) -> int:
    if out is not None:
        for line in lines:
            out(line)
        return code
    if sys.stdout is not None:
        for line in lines:
            print(line)
        return code
    # Windowed PyInstaller build on Windows has no console. Keep the report.
    try:
        config.ensure_dirs()
        (config.logs_dir / "selftest.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
    except OSError:
        pass
    return code


def run_selftest(
    argv: list[str] | None = None,
    *,
    data_root: Path | str | None = None,
    out: Callable[[str], Any] | None = None,
    finder: Callable[[str], Path | None] | None = None,
    language_checker: Callable[[Path | str], bool] | None = None,
) -> int:
    """Run every check and return 0 when all required checks pass."""
    args = list(argv or [])
    config = get_config(data_root)
    lines: list[str] = [strings.t("selftest_title")]
    if args:
        lines.append(strings.t("selftest_usage"))
        return _finish(lines, out, config, 2)

    database_result, tesseract_setting = _database_check(config)
    results = [
        check_python(),
        check_tesseract(
            tesseract_setting, finder=finder, language_checker=language_checker
        ),
        check_opencv(),
        check_pymupdf(),
        check_keyring(),
        database_result,
        check_folders(config),
        check_pdf_tool(),
        check_gmail_config(config),
    ]
    lines.extend(_line(result) for result in results)
    failed = any(result.status == STATUS_FAIL for result in results)
    lines.append(
        strings.t("selftest_summary_fail" if failed else "selftest_summary_pass")
    )
    return _finish(lines, out, config, 1 if failed else 0)
