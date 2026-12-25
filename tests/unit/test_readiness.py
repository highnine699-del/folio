"""Phase 11 readiness tests: Tesseract lookup, self-test, frozen resources.

These tests run on Linux. Windows paths and the PyInstaller bundle are mocked.
"""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

from app import resources, strings
from app import tesseract as tesseract_lookup
from app.ai import key_store
from app.config import get_config
from app.main import MainWindow, build_context
from app.pipeline import ocr
from app.selftest import (
    STATUS_FAIL,
    STATUS_OPTIONAL,
    STATUS_PASS,
    CheckResult,
    check_folders,
    check_gmail_config,
    check_keyring,
    check_pdf_tool,
    check_python,
    check_tesseract,
    run_selftest,
)
from app.ui.screens.first_run import FirstRunWizard
from app.ui.strings import t

REPO_ROOT = Path(__file__).resolve().parents[2]


def _win_candidate(base: str) -> str:
    return str(Path(base) / "Tesseract-OCR" / "tesseract.exe")


# -- Tesseract discovery -------------------------------------------------
def test_tesseract_found_from_the_setting_first():
    configured = _win_candidate(r"C:\Custom Tools")
    path_on_which = _win_candidate(r"C:\Program Files")
    calls = []

    def which(name):
        calls.append(name)
        return path_on_which

    found = tesseract_lookup.find_tesseract(
        configured,
        which=which,
        exists=lambda path: path in (configured, path_on_which),
        env={},
    )
    assert found == Path(configured)
    assert calls == []


def test_tesseract_found_from_path():
    found = tesseract_lookup.find_tesseract(
        "",
        which=lambda name: "/opt/tess/bin/tesseract",
        exists=lambda path: False,
        env={},
    )
    assert found == Path("/opt/tess/bin/tesseract")


def test_tesseract_found_in_program_files():
    expected = _win_candidate(r"C:\Program Files")
    found = tesseract_lookup.find_tesseract(
        "",
        which=lambda name: None,
        exists=lambda path: path == expected,
        env={
            "ProgramFiles": r"C:\Program Files",
            "ProgramFiles(x86)": r"C:\Program Files (x86)",
        },
    )
    assert found == Path(expected)


def test_tesseract_found_in_program_files_x86():
    expected = _win_candidate(r"C:\Program Files (x86)")
    found = tesseract_lookup.find_tesseract(
        "",
        which=lambda name: None,
        exists=lambda path: path == expected,
        env={
            "ProgramFiles": r"C:\Program Files",
            "ProgramFiles(x86)": r"C:\Program Files (x86)",
        },
    )
    assert found == Path(expected)


def test_tesseract_not_found_returns_none():
    found = tesseract_lookup.find_tesseract(
        "",
        which=lambda name: None,
        exists=lambda path: False,
        env={},
    )
    assert found is None


def test_english_language_data_present_and_missing():
    present = SimpleNamespace(
        stdout="List of available languages in C:/tess (2):\neng\nosd\n", stderr=""
    )
    missing = SimpleNamespace(stdout="List of available languages (1):\nosd\n", stderr="")
    assert tesseract_lookup.has_language_data(
        "/fake/tesseract", runner=lambda *a, **k: present
    )
    assert not tesseract_lookup.has_language_data(
        "/fake/tesseract", runner=lambda *a, **k: missing
    )

    def boom(*args, **kwargs):
        raise OSError("missing")

    assert not tesseract_lookup.has_language_data("/fake/tesseract", runner=boom)


def test_configured_path_setting_is_read_and_errors_are_ignored():
    class Settings:
        def get(self, actor, key):
            assert key == "tesseract_path"
            return r"D:\Tools\tesseract.exe"

    assert tesseract_lookup.configured_path(Settings(), object()) == r"D:\Tools\tesseract.exe"

    class BadSettings:
        def get(self, actor, key):
            raise RuntimeError("no")

    assert tesseract_lookup.configured_path(BadSettings(), object()) == ""
    assert tesseract_lookup.configured_path(None, None) == ""


def test_ocr_uses_the_configured_tesseract(monkeypatch):
    import pytesseract

    original = pytesseract.pytesseract.tesseract_cmd
    seen = []

    def fake_find(configured="", **kwargs):
        seen.append(configured)
        return Path(r"D:\Tools\tesseract.exe") if configured else None

    monkeypatch.setattr("app.tesseract.find_tesseract", fake_find)
    try:
        ocr.configure_tesseract(r"D:\Tools\tesseract.exe")
        ocr._tesseract()
        assert pytesseract.pytesseract.tesseract_cmd == r"D:\Tools\tesseract.exe"
        assert seen == [r"D:\Tools\tesseract.exe"]
    finally:
        ocr.configure_tesseract("")
        pytesseract.pytesseract.tesseract_cmd = original


# -- Tesseract messages in the wizard and the Scan screen ----------------
def test_first_run_wizard_shows_download_steps_when_tesseract_missing(
    qtbot, context, qapp, monkeypatch
):
    context.theme.apply(qapp)
    monkeypatch.setattr("app.tesseract.find_tesseract", lambda configured="", **k: None)
    wizard = FirstRunWizard(context.config, context.users, context.settings, context.theme)
    qtbot.addWidget(wizard)
    wizard.show()
    assert wizard.tesseract_label.isVisible() is True
    assert wizard.tesseract_label.text() == t("tesseract_missing_steps")
    assert "https://github.com/UB-Mannheim/tesseract/wiki" in wizard.tesseract_label.text()
    assert "English language data" in wizard.tesseract_label.text()


def test_first_run_wizard_hides_message_when_tesseract_found(
    qtbot, context, qapp, monkeypatch
):
    context.theme.apply(qapp)
    monkeypatch.setattr(
        "app.tesseract.find_tesseract", lambda configured="", **k: Path("/fake/tesseract")
    )
    wizard = FirstRunWizard(context.config, context.users, context.settings, context.theme)
    qtbot.addWidget(wizard)
    wizard.show()
    assert wizard.tesseract_label.isVisible() is False


def _inline_tasks(fn, *args, **kwargs):
    return fn(*args, **kwargs)


def test_scan_screen_shows_download_steps_and_reads_the_setting(
    qtbot, context, supervisor, qapp, monkeypatch, tmp_path
):
    context.theme.apply(qapp)
    actor = context.users.sign_in("Ada Boss", "2468")
    custom = str(tmp_path / "custom tesseract" / "tesseract.exe")
    context.settings.set(actor, "tesseract_path", custom)
    seen = []

    def fake_find(configured="", **kwargs):
        seen.append(configured)

    monkeypatch.setattr("app.tesseract.find_tesseract", fake_find)
    window = MainWindow(
        ingest=context.ingest,
        tasks=_inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=False,
        settings=context.settings,
    )
    qtbot.addWidget(window)
    window.show()
    window.open_section("scan")
    assert window.scan.tesseract_label.text() == t("tesseract_missing_steps")
    assert window.scan.tesseract_label.isVisible() is True
    assert custom in seen


def test_scan_screen_hides_tesseract_message_when_found(
    qtbot, context, supervisor, qapp, monkeypatch, tmp_path
):
    context.theme.apply(qapp)
    actor = context.users.sign_in("Ada Boss", "2468")
    monkeypatch.setattr(
        "app.tesseract.find_tesseract", lambda configured="", **k: Path("/fake/tesseract")
    )
    window = MainWindow(
        ingest=context.ingest,
        tasks=_inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=False,
        settings=context.settings,
    )
    qtbot.addWidget(window)
    window.show()
    window.open_section("scan")
    assert window.scan.tesseract_label.isVisible() is False


# -- Self-test checks ----------------------------------------------------
def test_python_version_check():
    assert check_python((3, 10, 9)).status == STATUS_FAIL
    assert check_python((3, 11, 0)).status == STATUS_PASS
    assert check_python((3, 12, 3)).status == STATUS_PASS
    assert "3.12.3" in check_python((3, 12, 3)).detail


def test_tesseract_check_pass_fail_and_no_english():
    missing = check_tesseract("", finder=lambda configured: None)
    assert missing.status == STATUS_FAIL
    assert tesseract_lookup.DOWNLOAD_URL in missing.detail

    no_eng = check_tesseract(
        "",
        finder=lambda configured: Path("/fake/tesseract"),
        language_checker=lambda path: False,
    )
    assert no_eng.status == STATUS_FAIL
    assert "eng" in no_eng.detail

    ok = check_tesseract(
        "",
        finder=lambda configured: Path("/fake/tesseract"),
        language_checker=lambda path: True,
    )
    assert ok.status == STATUS_PASS
    assert "/fake/tesseract" in ok.detail


def test_keyring_check_uses_backend_name_only():
    ok = check_keyring(
        available_checker=lambda: True, backend_reader=lambda: "FakeKeyring"
    )
    assert ok.status == STATUS_PASS
    assert "FakeKeyring" in ok.detail
    missing = check_keyring(available_checker=lambda: False)
    assert missing.status == STATUS_FAIL
    assert missing.detail == strings.t("selftest_keyring_missing")


def test_optional_checks_report_optional_when_missing(tmp_path):
    assert check_pdf_tool(finder=lambda: None).status == STATUS_OPTIONAL
    assert check_pdf_tool(finder=lambda: "LibreOffice").status == STATUS_PASS
    config = get_config(tmp_path / "data")
    config.ensure_dirs()
    missing = check_gmail_config(
        config, locator=lambda cfg: None
    )
    assert missing.status == STATUS_OPTIONAL


def test_gmail_config_check_never_prints_file_contents(tmp_path):
    data_root = tmp_path / "data"
    settings_dir = data_root / "settings"
    settings_dir.mkdir(parents=True)
    config_file = settings_dir / "google_client.json"
    config_file.write_text(
        '{"installed": {"client_id": "id", "client_secret": "TOP-SECRET-VALUE"}}',
        encoding="utf-8",
    )
    config = get_config(data_root)
    result = check_gmail_config(config)
    assert result.status == STATUS_PASS
    assert "TOP-SECRET-VALUE" not in result.detail
    assert str(config_file) in result.detail


def test_folder_check_fails_when_data_root_is_a_file(tmp_path):
    blocker = tmp_path / "not a folder"
    blocker.write_text("x", encoding="utf-8")
    result = check_folders(get_config(blocker))
    assert result.status == STATUS_FAIL


def _make_required_checks_pass(monkeypatch):
    monkeypatch.setattr(
        "app.tesseract.find_tesseract", lambda configured="", **k: Path("/fake/tesseract")
    )
    monkeypatch.setattr("app.tesseract.has_language_data", lambda path, language="eng", **k: True)
    monkeypatch.setattr(key_store, "keyring_available", lambda *a, **k: True)
    monkeypatch.setattr(key_store, "keyring_backend_name", lambda *a, **k: "FakeKeyring")


def test_selftest_prints_pass_for_every_required_check(tmp_path, monkeypatch):
    _make_required_checks_pass(monkeypatch)
    monkeypatch.setattr(
        "app.selftest.check_pdf_tool",
        lambda: CheckResult("pdf_tool", STATUS_OPTIONAL, strings.t("selftest_pdf_tool_missing")),
    )
    monkeypatch.setattr(
        "app.selftest.check_gmail_config",
        lambda config: CheckResult("gmail", STATUS_OPTIONAL, strings.t("selftest_gmail_missing")),
    )
    lines: list[str] = []
    data_root = tmp_path / "data"
    code = run_selftest(data_root=data_root, out=lines.append)
    joined = "\n".join(lines)
    assert code == 0
    assert lines[0] == strings.t("selftest_title")
    for name_key in (
        "selftest_name_python",
        "selftest_name_tesseract",
        "selftest_name_opencv",
        "selftest_name_pymupdf",
        "selftest_name_keyring",
        "selftest_name_database",
        "selftest_name_folders",
    ):
        assert f"[PASS] {strings.t(name_key)}:" in joined
    assert "[OPTIONAL]" in joined
    assert lines[-1] == strings.t("selftest_summary_pass")
    assert (data_root / "db" / "folio.db").is_file()
    assert (data_root / "logs").is_dir()


def test_selftest_fails_with_plain_words_when_keyring_missing(tmp_path, monkeypatch):
    _make_required_checks_pass(monkeypatch)
    monkeypatch.setattr(key_store, "keyring_available", lambda *a, **k: False)
    monkeypatch.setattr(
        "app.selftest.check_pdf_tool",
        lambda: CheckResult("pdf_tool", STATUS_OPTIONAL, strings.t("selftest_pdf_tool_missing")),
    )
    monkeypatch.setattr(
        "app.selftest.check_gmail_config",
        lambda config: CheckResult("gmail", STATUS_OPTIONAL, strings.t("selftest_gmail_missing")),
    )
    lines: list[str] = []
    code = run_selftest(data_root=tmp_path / "data", out=lines.append)
    joined = "\n".join(lines)
    assert code == 1
    assert f"[FAIL] {strings.t('selftest_name_keyring')}: {strings.t('selftest_keyring_missing')}" in joined
    assert lines[-1] == strings.t("selftest_summary_fail")


def test_selftest_optional_items_do_not_fail(tmp_path, monkeypatch):
    _make_required_checks_pass(monkeypatch)
    monkeypatch.setattr("app.selftest.find_pdf_tool", lambda **kwargs: None)
    monkeypatch.delenv("FOLIO_GOOGLE_CLIENT_CONFIG", raising=False)
    lines: list[str] = []
    code = run_selftest(data_root=tmp_path / "data", out=lines.append)
    joined = "\n".join(lines)
    assert code == 0
    assert f"[OPTIONAL] {strings.t('selftest_name_pdf_tool')}:" in joined
    assert f"[OPTIONAL] {strings.t('selftest_name_gmail')}:" in joined
    assert "[FAIL]" not in joined


def test_selftest_database_failure_is_reported_and_does_not_crash(tmp_path, monkeypatch):
    _make_required_checks_pass(monkeypatch)

    def broken_open(path, migrate=True):
        raise RuntimeError("cannot open")

    monkeypatch.setattr("app.selftest.open_database", broken_open)
    monkeypatch.setattr(
        "app.selftest.check_pdf_tool",
        lambda: CheckResult("pdf_tool", STATUS_OPTIONAL, strings.t("selftest_pdf_tool_missing")),
    )
    monkeypatch.setattr(
        "app.selftest.check_gmail_config",
        lambda config: CheckResult("gmail", STATUS_OPTIONAL, strings.t("selftest_gmail_missing")),
    )
    lines: list[str] = []
    code = run_selftest(data_root=tmp_path / "data", out=lines.append)
    joined = "\n".join(lines)
    assert code == 1
    assert f"[FAIL] {strings.t('selftest_name_database')}:" in joined


def test_selftest_rejects_extra_arguments(tmp_path):
    lines: list[str] = []
    code = run_selftest(["extra"], data_root=tmp_path / "data", out=lines.append)
    assert code == 2
    assert strings.t("selftest_usage") in lines


def test_main_dispatches_selftest_before_qt(monkeypatch):
    seen: list[list[str]] = []

    def fake_selftest(argv=None):
        seen.append(list(argv or []))
        return 0

    monkeypatch.setattr("app.selftest.run_selftest", fake_selftest)
    from app.main import main

    assert main(["selftest"]) == 0
    assert seen == [[]]


# -- Frozen resources ----------------------------------------------------
def test_source_resource_paths_exist():
    assert resources.is_frozen() is False
    assert resources.bundle_root() == REPO_ROOT
    assert resources.alembic_ini_path() == REPO_ROOT / "alembic.ini"
    assert resources.alembic_ini_path().is_file()
    assert resources.migrations_dir() == REPO_ROOT / "app" / "db" / "migrations"
    assert (resources.migrations_dir() / "env.py").is_file()
    assert (resources.migrations_dir() / "versions" / "0001_initial_schema.py").is_file()


def test_frozen_bundle_resources_database_and_logs(tmp_path, monkeypatch):
    bundle = tmp_path / "meipass"
    shutil.copytree(
        REPO_ROOT / "app" / "db" / "migrations",
        bundle / "app" / "db" / "migrations",
    )
    shutil.copy2(REPO_ROOT / "alembic.ini", bundle / "alembic.ini")
    (bundle / "templates").mkdir(parents=True)
    (bundle / "templates" / "letter.docx").write_bytes(b"template-bytes")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)

    assert resources.is_frozen() is True
    assert resources.bundle_root() == bundle
    assert resources.alembic_ini_path() == bundle / "alembic.ini"
    assert resources.migrations_dir() == bundle / "app" / "db" / "migrations"
    assert resources.templates_dir() == bundle / "templates"
    assert resources.resource_path("templates", "letter.docx").read_bytes() == b"template-bytes"

    data_root = tmp_path / "userdata"
    context = build_context(data_root)
    logger = logging.getLogger("folio")
    try:
        assert context.config.log_path == data_root / "logs" / "folio.log"
        assert (data_root / "db" / "folio.db").is_file()
        logger.info("frozen readiness test line")
        for handler in logger.handlers:
            handler.flush()
        assert "frozen readiness test line" in (data_root / "logs" / "folio.log").read_text()
        # No logs or database are written into the bundle folder.
        assert not (bundle / "logs").exists()
        assert not (bundle / "db").exists()
    finally:
        context.close()
        target = str(data_root / "logs" / "folio.log")
        for handler in list(logger.handlers):
            if getattr(handler, "baseFilename", None) == target:
                logger.removeHandler(handler)
                handler.close()
