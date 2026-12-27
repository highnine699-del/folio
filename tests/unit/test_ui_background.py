"""Real-widget tests for service calls moved off the UI thread."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from file_factory import make_pdf
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from app import strings
from app.errors import FolioError
from app.security.permissions import SYSTEM_ACTOR
from app.services.archive_service import ArchiveResult
from app.ui.main_window import MainWindow
from app.ui.screens.assistant import AssistantScreen
from app.ui.screens.automations import AutomationsScreen
from app.ui.screens.connectors import ConnectorsScreen
from app.ui.screens.email_assist import EmailAssistScreen
from app.ui.screens.letters import LettersScreen
from app.ui.screens.review import ReviewScreen
from app.ui.screens.scan import ReorganiseDialog, ScanScreen
from app.ui.screens.settings import SettingsScreen
from app.ui.screens.viewer import DocumentViewerScreen, RemoveDocumentDialog
from app.ui.strings import t


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _start_ticks():
    ticks: list[int] = []
    timer = QTimer()
    timer.setInterval(50)
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start()
    return timer, ticks


# -- Review: approve keeps the event loop alive ---------------------------


def test_approve_runs_slow_archive_in_background_and_keeps_ui_responsive(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    context.theme.apply(qapp)
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    pdf = make_pdf(
        tmp_path / "fees.pdf",
        pages=2,
        text="Fee Payment Receipt 12/03/2026 Accounts",
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"

    window = MainWindow(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=boss,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
        review=context.review,
        split=context.split,
        search=context.search,
        settings=context.settings,
    )
    qtbot.addWidget(window)
    window.show()
    window.open_review(job.document_id)
    screen = window.current_screen()
    assert isinstance(screen, ReviewScreen)
    assert screen.item is not None and len(screen.item.pages) == 2

    progress_seen: list[tuple[int, int]] = []

    def slow_archive(actor, document_id, *, progress=None):
        if progress is not None:
            progress(1, 2)
            progress_seen.append((1, 2))
        time.sleep(2.0)
        if progress is not None:
            progress(2, 2)
            progress_seen.append((2, 2))
        return ArchiveResult(
            document_id=document_id,
            folder_path="Accounts/2026/Receipt",
            file_name="Accounts_Receipt_20260312_Fee.pdf",
            archive_path="Accounts/2026/Receipt/Accounts_Receipt_20260312_Fee.pdf",
            sha256="0" * 64,
        )

    monkeypatch.setattr(context.archive, "archive", slow_archive)

    timer, ticks = _start_ticks()
    try:
        qtbot.mouseClick(screen.approve_button, Qt.MouseButton.LeftButton)
        assert screen.approve_button.isEnabled() is False
        assert screen.reject_button.isEnabled() is False
        assert screen.split_button.isEnabled() is False
        assert screen.update_button.isEnabled() is False
        assert screen.use_original_button.isEnabled() is False
        assert screen.use_cleaned_button.isEnabled() is False
        assert screen.previous_button.isEnabled() is False
        assert screen.next_button.isEnabled() is False
        assert screen.message_label.text() == t(
            "review_archiving_page", page=1, total=2
        )

        qtbot.wait(350)
        assert len(ticks) >= 2, "the event loop stopped during approve"
        assert screen.message_label.text() == t(
            "review_archiving_page", page=1, total=2
        )
        assert screen.approve_button.isEnabled() is False

        qtbot.waitUntil(lambda: screen._busy is False, timeout=6000)
    finally:
        timer.stop()

    assert progress_seen == [(1, 2), (2, 2)]
    assert screen.message_label.text() == t(
        "review_approved",
        folder="Accounts/2026/Receipt/Accounts_Receipt_20260312_Fee.pdf",
    )
    assert screen.error_label.isVisible() is False
    assert screen.approve_button.isEnabled() is True
    assert screen.reject_button.isEnabled() is True
    assert screen.split_button.isEnabled() is True
    assert screen.next_button.isEnabled() is True


def test_approve_error_re_enables_controls_and_shows_plain_message(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    context.theme.apply(qapp)
    pdf = make_pdf(tmp_path / "fees.pdf", pages=1, text="Fee Payment Receipt Accounts")
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    screen = ReviewScreen(
        context.review,
        boss,
        job.document_id,
        split=context.split,
        tasks=context.tasks.submit,
    )
    qtbot.addWidget(screen)
    screen.show()

    def failing_archive(actor, document_id, *, progress=None):
        time.sleep(0.4)
        raise FolioError(strings.t("error_archive_failed"))

    monkeypatch.setattr(context.archive, "archive", failing_archive)
    timer, ticks = _start_ticks()
    try:
        qtbot.mouseClick(screen.approve_button, Qt.MouseButton.LeftButton)
        assert screen._busy is True
        assert screen.approve_button.isEnabled() is False
        qtbot.wait(150)
        assert len(ticks) >= 1
        qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
    finally:
        timer.stop()

    assert screen.error_label.isVisible() is True
    assert screen.error_label.text() == strings.t("error_archive_failed")
    assert screen.approve_button.isEnabled() is True
    assert screen.reject_button.isEnabled() is True
    assert screen.split_button.isEnabled() is True
    assert screen.update_button.isEnabled() is True


def test_apply_split_runs_in_background(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    context.theme.apply(qapp)
    pdf = make_pdf(
        tmp_path / "split.pdf", pages=2, text="Fee Payment Receipt Accounts 12/03/2026"
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    screen = ReviewScreen(
        context.review,
        boss,
        job.document_id,
        split=context.split,
        tasks=context.tasks.submit,
    )
    qtbot.addWidget(screen)
    screen.show()
    screen.open_split()
    screen.split_ranges_input.setText("1-1, 2-2")

    def slow_split(actor, document_id, ranges):
        time.sleep(0.4)
        return [
            SimpleNamespace(document_id=document_id, start_page=1, end_page=1),
            SimpleNamespace(document_id=document_id, start_page=2, end_page=2),
        ]

    monkeypatch.setattr(context.split, "apply_split", slow_split)
    timer, ticks = _start_ticks()
    try:
        qtbot.mouseClick(screen.split_apply_button, Qt.MouseButton.LeftButton)
        assert screen._busy is True
        assert screen.split_apply_button.isEnabled() is False
        assert screen.approve_button.isEnabled() is False
        assert screen.message_label.text() == t("review_split_working")
        qtbot.wait(150)
        assert len(ticks) >= 1
        qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
    finally:
        timer.stop()

    assert screen.message_label.text() == t("split_done", count=2)
    assert screen.approve_button.isEnabled() is True
    assert screen.split_button.isEnabled() is True
    assert screen.error_label.isVisible() is False


# -- Scan: reorganise preview and filing ----------------------------------


def test_reorganise_preview_and_filing_run_in_background(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    context.theme.apply(qapp)
    folder = tmp_path / "messy"
    folder.mkdir()
    make_pdf(
        folder / "Fee payment receipt Accounts.pdf",
        pages=1,
        text="Fee Payment Receipt Accounts 12/03/2026",
    )
    plan = context.reorganise.preview_folder(boss, str(folder))

    def slow_preview(actor, folder_path):
        time.sleep(0.5)
        return plan

    def slow_file(actor, folder_path):
        time.sleep(0.5)
        return [
            SimpleNamespace(
                name="Fee payment receipt Accounts.pdf",
                job_id=1,
                document_id=1,
                archive_path="Accounts/2026/Receipt/fee.pdf",
                message=None,
            )
        ]

    monkeypatch.setattr(context.reorganise, "preview_folder", slow_preview)
    monkeypatch.setattr(context.reorganise, "file_folder", slow_file)

    screen = ScanScreen(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=boss,
        scan_folder=str(tmp_path / "incoming"),
        reorganise=context.reorganise,
    )
    qtbot.addWidget(screen)
    screen.show()

    state = {
        "ticks": 0,
        "saw_preview_disabled": False,
        "saw_filing_message": False,
        "saw_filing_disabled": False,
        "accepted": False,
    }

    def poll():
        state["ticks"] += 1
        if screen._reorganise_busy and not screen.reorganise_button.isEnabled():
            if screen.message_label.text() == t("scan_reorganise_previewing"):
                state["saw_preview_disabled"] = True
            if screen.message_label.text() == t("scan_reorganise_filing"):
                state["saw_filing_message"] = True
                state["saw_filing_disabled"] = True
        widget = QApplication.activeModalWidget()
        if isinstance(widget, ReorganiseDialog) and not state["accepted"]:
            state["accepted"] = True
            widget.file_button.click()

    poller = QTimer()
    poller.setInterval(20)
    poller.timeout.connect(poll)
    poller.start()
    try:
        assert screen.start_reorganise(str(folder)) is True
        assert screen.reorganise_button.isEnabled() is False
        assert screen.message_label.text() == t("scan_reorganise_previewing")
        qtbot.waitUntil(
            lambda: state["accepted"]
            and screen._reorganise_busy is False
            and screen.message_label.text() == t("reorganise_done", count=1),
            timeout=8000,
        )
    finally:
        poller.stop()

    assert state["ticks"] >= 5
    assert state["saw_preview_disabled"] is True
    assert state["saw_filing_message"] is True
    assert state["saw_filing_disabled"] is True
    assert screen.reorganise_button.isEnabled() is True
    assert screen.message_label.text() == t("reorganise_done", count=1)


# -- Letters: generate ----------------------------------------------------


def test_letters_generate_runs_in_background(
    qtbot, context, boss, qapp, monkeypatch
):
    context.theme.apply(qapp)
    screen = LettersScreen(
        letters=context.letters, actor=boss, tasks=context.tasks.submit
    )
    qtbot.addWidget(screen)
    screen.show()
    qtbot.mouseClick(screen.sample_button, Qt.MouseButton.LeftButton)
    assert screen.current_template is not None
    screen.inputs["name"].setText("Ada")
    screen.inputs["amount"].setText("10")
    screen.inputs["date"].setText("12/03/2026")

    real_generate = context.letters.generate

    def slow_generate(*args, **kwargs):
        time.sleep(0.4)
        return real_generate(*args, **kwargs)

    monkeypatch.setattr(context.letters, "generate", slow_generate)
    timer, ticks = _start_ticks()
    try:
        qtbot.mouseClick(screen.generate_button, Qt.MouseButton.LeftButton)
        assert screen._busy is True
        assert screen.generate_button.isEnabled() is False
        assert screen.fill_back_button.isEnabled() is False
        assert screen.inputs["name"].isEnabled() is False
        assert screen.result_label.text() == t("letters_generating")
        qtbot.wait(150)
        assert len(ticks) >= 1
        qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
    finally:
        timer.stop()

    assert "saved" in screen.result_label.text().lower()
    assert screen.error_label.isVisible() is False
    assert screen.generate_button.isEnabled() is True
    assert screen.fill_back_button.isEnabled() is True
    assert screen.inputs["name"].isEnabled() is True
    assert screen.last_letter is not None


# -- Connections: connect, fetch and test connection ----------------------


class _SlowConnectorItem:
    def __init__(self):
        self.id = 7
        self.name = "Ada Lovelace"
        self.account_email = "ada@example.com"


class _SlowConnectors:
    def list_connectors(self, actor):
        return [_SlowConnectorItem()]

    def connect_google_interactive(self, actor):
        time.sleep(0.4)

    def fetch_gmail_attachments(self, actor, connector_id):
        time.sleep(0.4)
        return [{"id": 1}]

    def test_connection(self, actor, connector_id):
        time.sleep(0.4)
        return True


def test_connectors_connect_fetch_and_test_run_in_background(
    qtbot, boss, qapp
):
    from app.main import BackgroundTasks

    tasks = BackgroundTasks()
    try:
        screen = ConnectorsScreen(
            connectors=_SlowConnectors(), actor=boss, tasks=tasks.submit
        )
        qtbot.addWidget(screen)
        screen.show()
        screen.refresh()
        screen.list_widget.setCurrentRow(0)
        timer, ticks = _start_ticks()
        try:
            qtbot.mouseClick(screen.connect_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.connect_button.isEnabled() is False
            assert screen.message_label.text() == t("connectors_connecting")
            qtbot.wait(120)
            assert len(ticks) >= 1
            qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
            assert screen.message_label.text() == t("connectors_connect_done")

            screen.list_widget.setCurrentRow(0)
            qtbot.mouseClick(screen.fetch_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.fetch_button.isEnabled() is False
            assert screen.test_button.isEnabled() is False
            assert screen.message_label.text() == t("connectors_fetching")
            qtbot.wait(120)
            qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
            assert screen.message_label.text() == t(
                "connectors_fetch_done", count=1
            )

            screen.list_widget.setCurrentRow(0)
            qtbot.mouseClick(screen.test_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.test_button.isEnabled() is False
            assert screen.message_label.text() == t("connectors_testing")
            qtbot.wait(120)
            qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
            assert screen.message_label.text() == t("connectors_loaded")
        finally:
            timer.stop()
        assert screen.connect_button.isEnabled() is True
        assert screen.fetch_button.isEnabled() is True
        assert screen.test_button.isEnabled() is True
    finally:
        tasks.shutdown(wait=True)


# -- Email Assist: refresh, reconnect and draft ---------------------------


class _SlowEmailAssist:
    def email_assist_status(self, actor):
        time.sleep(0.4)
        return {
            "enabled": True,
            "allow_ai": False,
            "needs_reconnect": False,
        }

    def recent_email_messages(self, actor):
        time.sleep(0.4)
        return [
            SimpleNamespace(
                id=11,
                sender="Ada Lovelace",
                subject="Budget",
                priority="high",
                automatic=False,
                draft_preview="Draft body",
            )
        ]

    def reconnect_google(self, actor):
        time.sleep(0.4)

    def create_draft(self, actor, message_id):
        time.sleep(0.4)
        return {"message": "Draft created."}


def test_email_assist_refresh_reconnect_and_draft_run_in_background(
    qtbot, boss, qapp
):
    from app.main import BackgroundTasks

    tasks = BackgroundTasks()
    try:
        screen = EmailAssistScreen(
            email_assist=_SlowEmailAssist(), actor=boss, tasks=tasks.submit
        )
        qtbot.addWidget(screen)
        screen.show()
        timer, ticks = _start_ticks()
        try:
            qtbot.mouseClick(screen.refresh_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.refresh_button.isEnabled() is False
            assert screen.allow_ai_checkbox.isEnabled() is False
            assert screen.message_label.text() == t("email_assist_loading")
            qtbot.wait(150)
            assert len(ticks) >= 1
            qtbot.waitUntil(lambda: screen._busy is False, timeout=5000)
            assert screen.messages_list.count() == 1
            assert screen.message_label.text() == t("email_assist_enabled")
            assert screen.messages_list.currentRow() == 0

            qtbot.mouseClick(screen.reconnect_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.reconnect_button.isEnabled() is False
            assert screen.message_label.text() == t(
                "email_assist_reconnecting"
            )
            qtbot.waitUntil(
                lambda: screen._busy is False
                and screen.message_label.text() == t("email_assist_enabled"),
                timeout=7000,
            )
            assert screen.messages_list.count() == 1

            qtbot.mouseClick(
                screen.create_draft_button, Qt.MouseButton.LeftButton
            )
            assert screen._busy is True
            assert screen.create_draft_button.isEnabled() is False
            assert screen.message_label.text() == t("email_assist_drafting")
            qtbot.wait(150)
            qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
            assert screen.message_label.text() == "Draft created."
        finally:
            timer.stop()
        assert screen.refresh_button.isEnabled() is True
        assert screen.reconnect_button.isEnabled() is True
        assert screen.create_draft_button.isEnabled() is True
        assert screen.allow_ai_checkbox.isEnabled() is True
    finally:
        tasks.shutdown(wait=True)


# -- Settings: test connection and copy diagnostics -----------------------


class _SlowAiSettings:
    def status(self, actor):
        return {
            "provider": "none",
            "gemini_model": "",
            "ollama_model": "",
            "keyring_available": True,
            "has_gemini_key": False,
            "gemini_calls_today": 0,
            "gemini_calls_total": 0,
        }

    def test_connection(self, actor):
        time.sleep(0.4)
        return {"message": "Connection works."}


def test_settings_test_connection_and_diagnostics_run_in_background(
    qtbot, context, boss, qapp, monkeypatch
):
    context.theme.apply(qapp)
    screen = SettingsScreen(
        ai_settings=_SlowAiSettings(),
        actor=boss,
        settings=context.settings,
        theme=context.theme,
        users=context.users,
        config=context.config,
        tasks=context.tasks.submit,
    )
    qtbot.addWidget(screen)
    screen.show()
    screen.refresh()
    timer, ticks = _start_ticks()
    try:
        qtbot.mouseClick(screen.test_button, Qt.MouseButton.LeftButton)
        assert screen._busy is True
        assert screen.test_button.isEnabled() is False
        assert screen.save_button.isEnabled() is False
        assert screen.copy_diagnostics_button.isEnabled() is False
        assert screen.message_label.text() == t("settings_testing")
        qtbot.wait(150)
        assert len(ticks) >= 1
        qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
        assert screen.message_label.text() == "Connection works."
        assert screen.test_button.isEnabled() is True

        def slow_diagnostics(_config):
            time.sleep(0.4)
            return "diagnostics text"

        monkeypatch.setattr(
            "app.ui.screens.settings.diagnostics.build_diagnostics",
            slow_diagnostics,
        )
        before = len(ticks)
        qtbot.mouseClick(
            screen.copy_diagnostics_button, Qt.MouseButton.LeftButton
        )
        assert screen._busy is True
        assert screen.copy_diagnostics_button.isEnabled() is False
        assert screen.test_button.isEnabled() is False
        assert screen.diagnostics_message.text() == t(
            "settings_diagnostics_working"
        )
        qtbot.wait(150)
        assert len(ticks) > before
        qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
        assert QApplication.clipboard().text() == "diagnostics text"
        assert screen.diagnostics_message.text() == t(
            "settings_diagnostics_copied"
        )
    finally:
        timer.stop()
    assert screen.test_button.isEnabled() is True
    assert screen.save_button.isEnabled() is True
    assert screen.copy_diagnostics_button.isEnabled() is True


# -- Ask: ask the assistant -----------------------------------------------


class _SlowAssistant:
    def status(self, actor):
        return {"provider": "none", "allow_documents_ai": False}

    def ask(self, actor, question):
        time.sleep(0.4)
        return SimpleNamespace(answer="The answer.", sources=(), citations=())

    def set_allow_documents_ai(self, actor, allow):
        pass


def test_assistant_ask_runs_in_background(qtbot, boss, qapp):
    from app.main import BackgroundTasks

    tasks = BackgroundTasks()
    try:
        screen = AssistantScreen(
            assistant=_SlowAssistant(),
            actor=boss,
            search=None,
            tasks=tasks.submit,
        )
        qtbot.addWidget(screen)
        screen.show()
        screen.question_input.setText("What is the fee?")
        timer, ticks = _start_ticks()
        try:
            qtbot.mouseClick(screen.ask_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.ask_button.isEnabled() is False
            assert screen.question_input.isEnabled() is False
            assert screen.allow_documents_checkbox.isEnabled() is False
            assert screen.answer_label.text() == t("assistant_thinking")
            qtbot.wait(150)
            assert len(ticks) >= 1
            qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
        finally:
            timer.stop()
        assert screen.answer_label.text() == "The answer."
        assert screen.error_label.isVisible() is False
        assert screen.ask_button.isEnabled() is True
        assert screen.question_input.isEnabled() is True
        assert screen.allow_documents_checkbox.isEnabled() is True
    finally:
        tasks.shutdown(wait=True)


# -- Automations: run selected -------------------------------------------


class _SlowAutomations:
    def list_automations(self, actor):
        return [SimpleNamespace(id=1, name="Notify me", enabled=True)]

    def list_runs(self, actor):
        return []

    def run_automation(self, actor, automation_id):
        time.sleep(0.4)
        return SimpleNamespace(status="success")


def test_automations_run_selected_runs_in_background(qtbot, boss, qapp):
    from app.main import BackgroundTasks

    tasks = BackgroundTasks()
    try:
        screen = AutomationsScreen(
            automations=_SlowAutomations(), actor=boss, tasks=tasks.submit
        )
        qtbot.addWidget(screen)
        screen.show()
        screen.refresh()
        screen.list_widget.setCurrentRow(0)
        timer, ticks = _start_ticks()
        try:
            qtbot.mouseClick(screen.run_button, Qt.MouseButton.LeftButton)
            assert screen._busy is True
            assert screen.run_button.isEnabled() is False
            assert screen.create_button.isEnabled() is False
            assert screen.toggle_button.isEnabled() is False
            assert screen.refresh_button.isEnabled() is False
            assert screen.message_label.text() == t("automations_running")
            qtbot.wait(150)
            assert len(ticks) >= 1
            qtbot.waitUntil(lambda: screen._busy is False, timeout=4000)
        finally:
            timer.stop()
        assert screen.message_label.text() == t(
            "automations_run_done", status="success"
        )
        assert screen.run_button.isEnabled() is True
        assert screen.create_button.isEnabled() is True
        assert screen.toggle_button.isEnabled() is True
        assert screen.refresh_button.isEnabled() is True
    finally:
        tasks.shutdown(wait=True)


# -- Viewer: remove document files ---------------------------------------


class _ViewerPage:
    page_no = 1
    image_png = None
    text = "Page text"


class _ViewerView:
    title = "Old Receipt"
    department = "Accounts"
    doc_type = "Receipt"
    doc_date = "2026-03-12"
    archive_path = "Accounts/2026/Receipt/old.pdf"
    history = ()
    pages = (_ViewerPage(),)
    folder_full_path = ""


class _ViewerSearch:
    def get_document(self, actor, document_id):
        return _ViewerView()


class _SlowRetention:
    def preview_removal(self, actor, document_id):
        return SimpleNamespace(
            document_id=document_id,
            title="Old Receipt",
            status="ARCHIVED",
            already_removed=False,
            files=(
                SimpleNamespace(
                    role="archive",
                    path="Accounts/2026/Receipt/old.pdf",
                    size_bytes=10,
                ),
            ),
            total_bytes=10,
            shared_files_kept=(),
        )

    def remove_document_files(self, actor, document_id, reason):
        time.sleep(0.4)


def test_viewer_remove_document_runs_in_background(qtbot, boss, qapp):
    from app.main import BackgroundTasks

    tasks = BackgroundTasks()
    try:
        screen = DocumentViewerScreen(
            _ViewerSearch(),
            boss,
            1,
            retention=_SlowRetention(),
            tasks=tasks.submit,
        )
        qtbot.addWidget(screen)
        screen.show()
        state = {
            "ticks": 0,
            "saw_busy": False,
            "saw_disabled": False,
            "accepted": False,
        }

        def poll():
            state["ticks"] += 1
            if screen._busy:
                state["saw_busy"] = True
                if (
                    not screen.remove_button.isEnabled()
                    and not screen.open_folder_button.isEnabled()
                    and not screen.next_button.isEnabled()
                ):
                    state["saw_disabled"] = True
            widget = QApplication.activeModalWidget()
            if isinstance(widget, RemoveDocumentDialog) and not state["accepted"]:
                state["accepted"] = True
                widget.reason_input.setText("lawful request")
                widget.confirm_button.click()

        poller = QTimer()
        poller.setInterval(20)
        poller.timeout.connect(poll)
        poller.start()
        try:
            qtbot.mouseClick(screen.remove_button, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(
                lambda: state["accepted"]
                and screen._busy is False
                and screen.message_label.text() == t("retention_done"),
                timeout=5000,
            )
        finally:
            poller.stop()

        assert state["ticks"] >= 5
        assert state["saw_busy"] is True
        assert state["saw_disabled"] is True
        assert screen.message_label.text() == t("retention_done")
        assert screen.error_label.isVisible() is False
        assert screen.remove_button.isEnabled() is False
        assert screen.open_folder_button.isEnabled() is False
    finally:
        tasks.shutdown(wait=True)


# -- Closing or locking during archive -----------------------------------

def _slow_archive_fixture(qtbot, context, boss, qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    context.theme.apply(qapp)
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    pdf = make_pdf(
        tmp_path / "fees.pdf", pages=1, text="Fee Payment Receipt Accounts 12/03/2026"
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    window = MainWindow(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=boss,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
        review=context.review,
        split=context.split,
        search=context.search,
        settings=context.settings,
    )
    qtbot.addWidget(window)
    window.show()
    window.open_review(job.document_id)
    screen = window.current_screen()
    assert isinstance(screen, ReviewScreen)

    def slow_archive(actor, document_id, *, progress=None):
        if progress is not None:
            progress(1, 1)
        time.sleep(1.3)
        return ArchiveResult(
            document_id=document_id,
            folder_path="Accounts/2026/Receipt",
            file_name="Accounts_Receipt_20260312_Fee.pdf",
            archive_path="Accounts/2026/Receipt/Accounts_Receipt_20260312_Fee.pdf",
            sha256="0" * 64,
        )

    monkeypatch.setattr(context.archive, "archive", slow_archive)
    qtbot.mouseClick(screen.approve_button, Qt.MouseButton.LeftButton)
    assert screen._busy is True
    assert window.is_busy() is True
    return window, screen, QMessageBox


def test_close_during_archive_asks_to_wait_and_keeps_the_window_open(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    window, screen, QMessageBox = _slow_archive_fixture(
        qtbot, context, boss, qapp, tmp_path, monkeypatch
    )
    dialogs: list[str] = []

    def fake_information(_parent, _title, text, *args, **kwargs):
        dialogs.append(text)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "information", staticmethod(fake_information))

    assert window.close() is False
    assert window.isVisible() is True
    assert dialogs == [t("please_wait_close")]
    assert window.statusBar().currentMessage() == t("please_wait_task")
    qtbot.waitUntil(lambda: screen._busy is False, timeout=6000)

    assert window.is_busy() is False
    closed = window.close()
    if not closed:
        qtbot.wait(50)
    assert window.isVisible() is False


def test_lock_during_archive_waits_until_archive_finishes(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    from app.main import _leave_session
    from app.ui.screens.signin import SignInScreen

    window, screen, _QMessageBox = _slow_archive_fixture(
        qtbot, context, boss, qapp, tmp_path, monkeypatch
    )
    windows = [window]

    assert (
        _leave_session(context, boss, windows, window, None, locked=True) is False
    )
    assert window.isVisible() is True
    assert window in windows
    assert window.current_screen() is screen
    assert window.statusBar().currentMessage() == t("please_wait_task")

    qtbot.waitUntil(lambda: screen._busy is False, timeout=6000)
    try:
        assert (
            _leave_session(context, boss, windows, window, None, locked=True) is True
        )
        assert window.isVisible() is False
        assert window not in windows
        signins = [widget for widget in windows if isinstance(widget, SignInScreen)]
        assert len(signins) == 1
    finally:
        for widget in windows:
            if widget is not window:
                widget.close()
                widget.deleteLater()
