"""Windows-testing fixes with real widget interaction (clicks, rows, timers)."""

from __future__ import annotations

import sys

import pytest
from docx import Document
from file_factory import make_pdf
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog

from app import __version__, diagnostics, strings
from app.ui.error_dialog import ErrorDialog
from app.ui.main_window import MainWindow
from app.ui.screens.automations import NewAutomationWizard
from app.ui.strings import t


def _inline_tasks(fn, *args, **kwargs):
    return fn(*args, **kwargs)


def _make_window(qtbot, context, qapp, tmp_path, actor):
    context.theme.apply(qapp)
    window = MainWindow(
        ingest=context.ingest,
        tasks=_inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
        review=context.review,
        split=context.split,
        search=context.search,
        letters=context.letters,
        connectors=context.connectors,
        automations=context.automations,
        assistant=context.assistant,
        ai_settings=context.ai_settings,
        settings=context.settings,
        retention=context.retention,
        reorganise=context.reorganise,
        users=context.users,
        theme=context.theme,
        config=context.config,
    )
    qtbot.addWidget(window)
    window.show()
    return window


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


# -- 1. Scan screen: selection and buttons survive the 500 ms timer --------


def test_scan_selection_survives_timer_and_review_opens_document(
    qtbot, context, boss, qapp, tmp_path
):
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.buttons["scan"], Qt.MouseButton.LeftButton)
    screen = window.scan

    # Nothing selected: all three buttons are disabled with a reason tooltip.
    assert screen.review_button.isEnabled() is False
    assert screen.review_button.toolTip() == t("scan_tip_select_job")
    assert screen.see_pages_button.toolTip() == t("scan_tip_select_job")
    assert screen.cancel_button.toolTip() == t("scan_tip_select_job")

    pdf = make_pdf(
        tmp_path / "receipt.pdf", text="Fee Payment Receipt Accounts 12/03/2026"
    )
    screen.add_files([str(pdf)])
    qtbot.waitUntil(
        lambda: screen.jobs_list.count() == 1
        and bool(screen._jobs)
        and screen._jobs[0].status == "done",
        timeout=5000,
    )
    document_id = screen._jobs[0].document_id
    assert document_id is not None

    item = screen.jobs_list.item(0)
    rect = screen.jobs_list.visualItemRect(item)
    qtbot.mouseClick(
        screen.jobs_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center()
    )
    assert item.isSelected() is True
    assert screen.review_button.isEnabled() is True
    assert screen.see_pages_button.isEnabled() is True
    assert screen.cancel_button.isEnabled() is False
    assert screen.cancel_button.toolTip() == t("scan_tip_cancel_finished")
    assert screen.review_button.toolTip() == t("scan_tip_review_ok")

    # Wait 1.5 s so at least two 500 ms timer ticks run.
    qtbot.wait(1600)
    assert screen.jobs_list.currentRow() == 0
    assert screen.jobs_list.item(0).isSelected() is True
    assert screen.review_button.isEnabled() is True
    assert screen.see_pages_button.isEnabled() is True
    assert screen.cancel_button.isEnabled() is False

    with qtbot.waitSignal(screen.open_review, timeout=1000) as signal:
        qtbot.mouseClick(screen.review_button, Qt.MouseButton.LeftButton)
    assert list(signal.args) == [document_id]
    review_screen = window.current_screen()
    assert review_screen.objectName() == "reviewScreen"
    assert review_screen.document_id == document_id


# -- 2. Automations: wizard Finish, use template, action inputs ------------


def _modal_fill(callback, errors):
    def run():
        widget = QApplication.activeModalWidget()
        try:
            callback(widget)
        except Exception as exc:  # noqa: BLE001 - keep the modal loop moving
            errors.append(exc)
            if widget is not None:
                widget.reject()

    return run


def test_automation_wizard_finish_creates_automation_with_clicks(
    qtbot, context, boss, qapp, tmp_path
):
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.automations_button, Qt.MouseButton.LeftButton)
    screen = window.automations

    errors: list[Exception] = []

    def fill(widget):
        assert isinstance(widget, NewAutomationWizard)
        widget.name_input.setText("Notify me daily")
        qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
        index = widget.action_combo.findData("notify")
        assert index >= 0
        widget.action_combo.setCurrentIndex(index)
        qtbot.mouseClick(widget.finish_button, Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, _modal_fill(fill, errors))
    QTimer.singleShot(4000, lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
    qtbot.mouseClick(screen.create_button, Qt.MouseButton.LeftButton)

    assert errors == []
    assert screen.list_widget.count() == 1
    assert "Notify me daily" in screen.list_widget.item(0).text()
    saved = context.automations.list_automations(boss)
    assert [item.name for item in saved] == ["Notify me daily"]
    assert screen.message_label.text() == t("automations_saved")


def test_use_template_opens_prefilled_wizard_and_saves(
    qtbot, context, boss, qapp, tmp_path
):
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.automations_button, Qt.MouseButton.LeftButton)
    screen = window.automations
    screen.tabs.setCurrentIndex(1)
    item = screen.templates_list.item(0)
    rect = screen.templates_list.visualItemRect(item)
    qtbot.mouseClick(
        screen.templates_list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center()
    )
    assert item.isSelected() is True

    seen: dict[str, object] = {}
    errors: list[Exception] = []

    def fill(widget):
        assert isinstance(widget, NewAutomationWizard)
        seen["name"] = widget.name_input.text()
        seen["trigger"] = widget.trigger_combo.currentData()
        seen["interval"] = widget.interval_input.value()
        seen["action"] = widget.action_combo.currentData()
        widget.name_input.setText("Save attachments test")
        qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(widget.finish_button, Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, _modal_fill(fill, errors))
    QTimer.singleShot(4000, lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().reject())
    qtbot.mouseClick(screen.use_template_button, Qt.MouseButton.LeftButton)

    assert errors == []
    assert seen == {
        "name": t("automations_template_attachments"),
        "trigger": "schedule",
        "interval": 180,
        "action": "save_attachments",
    }
    names = [row.name for row in context.automations.list_automations(boss)]
    assert names == ["Save attachments test"]


def test_wizard_hides_email_only_actions_and_asks_for_path_and_template(qtbot, qapp):
    wizard = NewAutomationWizard()
    qtbot.addWidget(wizard)
    wizard.show()
    wizard.name_input.setText("Import a file")
    qtbot.mouseClick(wizard.next_button, Qt.MouseButton.LeftButton)

    wizard.trigger_combo.setCurrentIndex(
        wizard.trigger_combo.findData("new_file")
    )
    actions = [
        wizard.action_combo.itemData(index)
        for index in range(wizard.action_combo.count())
    ]
    assert "add_label" not in actions
    assert "create_draft" not in actions
    assert "import_file" in actions

    wizard.action_combo.setCurrentIndex(
        wizard.action_combo.findData("import_file")
    )
    assert wizard.path_row.isVisible() is True
    assert wizard.template_row.isVisible() is False
    qtbot.mouseClick(wizard.finish_button, Qt.MouseButton.LeftButton)
    assert wizard.result() != QDialog.DialogCode.Accepted
    assert wizard.error_label.isVisible() is True
    wizard.path_input.setText("C:/papers/a.pdf")
    qtbot.mouseClick(wizard.finish_button, Qt.MouseButton.LeftButton)
    assert wizard.result() == QDialog.DialogCode.Accepted
    assert wizard.definition()["actions"] == [
        {"type": "import_file", "params": {"path": "C:/papers/a.pdf"}}
    ]

    letter_wizard = NewAutomationWizard()
    qtbot.addWidget(letter_wizard)
    letter_wizard.show()
    letter_wizard.name_input.setText("Make a letter")
    qtbot.mouseClick(letter_wizard.next_button, Qt.MouseButton.LeftButton)
    letter_wizard.action_combo.setCurrentIndex(
        letter_wizard.action_combo.findData("generate_letter")
    )
    assert letter_wizard.template_row.isVisible() is True
    qtbot.mouseClick(letter_wizard.finish_button, Qt.MouseButton.LeftButton)
    assert letter_wizard.result() != QDialog.DialogCode.Accepted
    assert letter_wizard.error_label.isVisible() is True
    letter_wizard.template_input.setValue(2)
    qtbot.mouseClick(letter_wizard.finish_button, Qt.MouseButton.LeftButton)
    assert letter_wizard.result() == QDialog.DialogCode.Accepted
    assert letter_wizard.definition()["actions"] == [
        {"type": "generate_letter", "params": {"template_id": 2}}
    ]

    email_wizard = NewAutomationWizard()
    qtbot.addWidget(email_wizard)
    email_wizard.show()
    email_wizard.name_input.setText("Draft a reply")
    qtbot.mouseClick(email_wizard.next_button, Qt.MouseButton.LeftButton)
    email_wizard.trigger_combo.setCurrentIndex(
        email_wizard.trigger_combo.findData("new_email_attachment")
    )
    email_actions = [
        email_wizard.action_combo.itemData(index)
        for index in range(email_wizard.action_combo.count())
    ]
    assert "add_label" in email_actions
    assert "create_draft" in email_actions
    email_wizard.action_combo.setCurrentIndex(
        email_wizard.action_combo.findData("create_draft")
    )
    assert email_wizard.body_row.isVisible() is True
    qtbot.mouseClick(email_wizard.finish_button, Qt.MouseButton.LeftButton)
    assert email_wizard.result() == QDialog.DialogCode.Accepted


# -- 3. Find and Ask: counts, waiting button, specific messages ------------


def test_find_shows_counts_specific_messages_and_opens_waiting_review(
    qtbot, context, boss, qapp, tmp_path
):
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.buttons["find"], Qt.MouseButton.LeftButton)
    screen = window.find

    assert screen.library_label.text() == t(
        "library_counts", searchable=0, waiting=0
    )
    assert screen.empty_label.text() == t("library_nothing_approved_none")
    assert screen.waiting_button.isVisible() is False

    pdf = make_pdf(
        tmp_path / "fee.pdf", text="Fee Payment Receipt Accounts 12/03/2026"
    )
    job = context.ingest.import_file(boss, str(pdf))
    screen.refresh()
    assert screen.library_label.text() == t(
        "library_counts", searchable=0, waiting=1
    )
    assert screen.empty_label.text() == t(
        "library_nothing_approved_waiting", waiting=1
    )
    assert screen.waiting_button.isVisible() is True

    with qtbot.waitSignal(screen.open_review, timeout=1000) as signal:
        qtbot.mouseClick(screen.waiting_button, Qt.MouseButton.LeftButton)
    assert list(signal.args) == [job.document_id]
    assert window.current_screen().objectName() == "reviewScreen"
    assert window.current_screen().document_id == job.document_id

    window.open_section("find")
    context.review.approve(boss, job.document_id)
    screen.refresh()
    assert screen.library_label.text() == t(
        "library_counts", searchable=1, waiting=0
    )
    assert screen.waiting_button.isVisible() is False

    screen.search_input.setText("Zebra")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.empty_label.text() == t("find_no_results", query="Zebra")
    assert "Zebra" in screen.empty_label.text()

    screen.search_input.setText("receipt")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.results.count() >= 1


def test_ask_shows_counts_no_ai_message_nothing_approved_and_no_match(
    qtbot, context, boss, qapp, tmp_path
):
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.buttons["ask"], Qt.MouseButton.LeftButton)
    screen = window.assistant

    assert screen.library_label.text() == t(
        "library_counts", searchable=0, waiting=0
    )
    assert screen.ai_status_label.isVisible() is True
    assert screen.ai_status_label.text() == t("assistant_no_provider")
    screen.question_input.setText("fees")
    qtbot.mouseClick(screen.ask_button, Qt.MouseButton.LeftButton)
    assert screen.answer_label.text() == t("library_nothing_approved_none")

    pdf = make_pdf(
        tmp_path / "fee.pdf", text="Fee Payment Receipt Accounts 12/03/2026"
    )
    job = context.ingest.import_file(boss, str(pdf))
    screen.refresh()
    assert screen.library_label.text() == t(
        "library_counts", searchable=0, waiting=1
    )
    assert screen.waiting_button.isVisible() is True
    with qtbot.waitSignal(screen.open_review, timeout=1000) as signal:
        qtbot.mouseClick(screen.waiting_button, Qt.MouseButton.LeftButton)
    assert list(signal.args) == [job.document_id]

    context.review.approve(boss, job.document_id)
    window.open_section("ask")
    screen.question_input.setText("Zebra")
    qtbot.mouseClick(screen.ask_button, Qt.MouseButton.LeftButton)
    assert screen.answer_label.text() == t("assistant_no_match", query="Zebra")
    assert "Zebra" in screen.answer_label.text()

    screen.question_input.setText("Fee payment receipt")
    qtbot.mouseClick(screen.ask_button, Qt.MouseButton.LeftButton)
    assert screen.answer_label.text() == t("assistant_no_ai")
    assert screen.sources_list.count() >= 1


# -- 4. Letters: no-placeholder message, sample template, detection --------


def _mixed_placeholder_docx(path) -> None:
    document = Document()
    paragraph = document.add_paragraph("Dear ")
    paragraph.add_run("{{na")
    paragraph.add_run("me}}")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).paragraphs[0].add_run("Amount {{amount}}")
    header = document.sections[0].header
    header_paragraph = (
        header.paragraphs[0] if header.paragraphs else header.add_paragraph()
    )
    header_paragraph.add_run("Ref {{reference}}")
    document.save(str(path))


def test_placeholders_split_across_runs_table_and_header(
    context, boss, tmp_path
):
    path = tmp_path / "mixed.docx"
    _mixed_placeholder_docx(path)
    template = context.letters.register_template(boss, str(path), "Mixed")
    assert {field.name for field in template.fields} == {
        "name",
        "amount",
        "reference",
    }


def test_letters_no_placeholder_message_and_sample_template_button(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.letters

    plain = tmp_path / "Plain Letter.docx"
    document = Document()
    document.add_paragraph("Dear {name}, your reference is [ref].")
    document.save(str(plain))
    monkeypatch.setattr(
        "PySide6.QtWidgets.QFileDialog.getOpenFileName",
        staticmethod(lambda *a, **k: (str(plain), "Word documents (*.docx)")),
    )
    qtbot.mouseClick(screen.add_button, Qt.MouseButton.LeftButton)
    assert screen.template_list.count() == 0
    assert screen.error_label.isVisible() is True
    message = screen.error_label.text()
    assert t("error_letter_no_placeholders", found="{name}, [ref]") == message or (
        "{{name}}" in message and "{name}" in message and "[ref]" in message
    )
    assert "{{name}}" in message
    assert "plain text" in message

    qtbot.mouseClick(screen.sample_button, Qt.MouseButton.LeftButton)
    assert screen.template_list.count() == 1
    assert screen.pages.currentWidget() is screen.fill_page
    assert set(screen.inputs) == {"name", "amount", "date"}
    assert screen.result_label.text() == t("letters_sample_created")
    templates = context.letters.list_templates(boss)
    assert len(templates) == 1
    assert (context.config.data_root / templates[0].file_path).is_file()


# -- 5. Copy diagnostics: Settings button and error dialog -----------------


def test_diagnostics_text_has_version_selftest_last_100_lines_and_no_secrets(
    context,
):
    lines = [f"LOG-ENTRY-{index:03d}" for index in range(1, 121)]
    lines.append(
        "password=hunter2 Bearer abc.def email someone@example.com "
        "key AIzaSyABCDEFGH12345678"
    )
    context.config.log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    text = diagnostics.build_diagnostics(context.config)
    assert f"Folio version: {__version__}" in text
    assert __version__ == "0.9.0"
    assert "Self-test:" in text
    assert any(label in text for label in ("[PASS]", "[FAIL]", "[OPTIONAL]"))
    # 121 log lines: only the last 100 are shown.
    assert "LOG-ENTRY-022" in text
    assert "LOG-ENTRY-021" not in text
    assert "LOG-ENTRY-120" in text
    assert "hunter2" not in text
    assert "someone@example.com" not in text
    assert "AIzaSyABCDEFGH12345678" not in text
    assert "password=[removed]" in text
    assert "[removed-key]" in text
    assert "[email]" in text


def test_settings_copy_diagnostics_button_copies_safe_text(
    qtbot, context, boss, qapp, tmp_path
):
    context.config.log_path.write_text(
        "token=SECRET123\nnormal line\n", encoding="utf-8"
    )
    window = _make_window(qtbot, context, qapp, tmp_path, boss)
    qtbot.mouseClick(window.home.settings_button, Qt.MouseButton.LeftButton)
    screen = window.settings
    qtbot.mouseClick(
        screen.copy_diagnostics_button, Qt.MouseButton.LeftButton
    )
    copied = QApplication.clipboard().text()
    assert f"Folio version: {__version__}" in copied
    assert "Self-test:" in copied
    assert "normal line" in copied
    assert "SECRET123" not in copied
    assert screen.diagnostics_message.text() == t(
        "settings_diagnostics_copied"
    )


def test_error_dialog_copy_diagnostics_button(qtbot, context, qapp):
    context.config.log_path.write_text(
        "api_key=LEAKME\nnormal line\n", encoding="utf-8"
    )
    dialog = ErrorDialog(t("error_unexpected"), context.config)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog.copy_button, Qt.MouseButton.LeftButton)
    copied = QApplication.clipboard().text()
    assert f"Folio version: {__version__}" in copied
    assert "Self-test:" in copied
    assert "normal line" in copied
    assert "LEAKME" not in copied
    assert dialog.status_label.text() == t("settings_diagnostics_copied")


def test_excepthook_opens_error_dialog_with_copy_button(
    qapp, context, monkeypatch
):
    from app import main as main_module
    from app.ui import error_dialog

    seen: list[str] = []
    monkeypatch.setattr(
        error_dialog.ErrorDialog,
        "exec",
        lambda self: seen.append(self.message_label.text()) or 0,
    )
    original = sys.excepthook
    try:
        main_module.install_excepthook(context.config)
        sys.excepthook(ValueError, ValueError("boom"), None)
    finally:
        sys.excepthook = original
    assert seen == [t("error_unexpected")]


def test_strings_module_has_all_new_keys():
    for key in (
        "scan_tip_select_job",
        "scan_tip_cancel_finished",
        "automations_param_required",
        "library_counts",
        "find_no_results",
        "assistant_no_match",
        "letters_sample_button",
        "settings_diagnostics_button",
        "error_dialog_copy",
    ):
        assert strings.TEXT.get(key), key
