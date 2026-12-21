"""Phase 5 Letters UI tests: list, add, fill, generate, field editor, Word open."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel

from app import strings
from app.ui.main_window import MainWindow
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
        search=context.search,
        letters=context.letters,
    )
    qtbot.addWidget(window)
    window.show()
    return window


def _template_docx(tmp_path):
    from docx import Document

    path = tmp_path / "template.docx"
    doc = Document()
    doc.add_paragraph("Dear {{ recipient_name }},")
    doc.add_paragraph("Date: {{ letter_date }}. Amount: {{ amount }}.")
    doc.save(str(path))
    return path


@pytest.fixture
def letters_window(qtbot, context, supervisor, qapp, tmp_path):
    actor = context.users.sign_in("Ada Boss", "2468")
    window = _make_window(qtbot, context, qapp, tmp_path, actor)
    return window, context, actor, tmp_path


def test_home_letters_button_opens_letters_screen(qtbot, letters_window):
    window, _context, _actor, _tmp = letters_window
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.current_screen()
    assert screen is window.letters
    assert screen.objectName() == "lettersScreen"
    qtbot.mouseClick(screen.list_back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.home


def test_letters_screen_empty_and_add_disabled_for_operator(qtbot, context, qapp, tmp_path):
    from app.security.permissions import SYSTEM_ACTOR as SA

    context.users.create_first_supervisor(SA, "Boss", "2468")
    boss = context.users.sign_in("Boss", "2468")
    context.users.create_user(boss, "Op", "operator", "1357")
    operator = context.users.sign_in("Op", "1357")
    context.theme.apply(qapp)
    window = MainWindow(
        ingest=context.ingest,
        tasks=_inline_tasks,
        actor=operator,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
        review=context.review,
        search=context.search,
        letters=context.letters,
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.letters
    assert screen.add_button.isEnabled() is False
    assert screen.edit_fields_button.isEnabled() is False


def test_add_template_and_fill_form(qtbot, letters_window, monkeypatch):
    window, _context, _actor, tmp_path = letters_window
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.letters

    src = _template_docx(tmp_path)
    monkeypatch.setattr(
        "PySide6.QtWidgets.QFileDialog.getOpenFileName",
        staticmethod(lambda *a, **k: (str(src), "Word documents (*.docx)")),
    )
    qtbot.mouseClick(screen.add_button, Qt.MouseButton.LeftButton)

    assert screen.template_list.count() == 1
    item = screen.template_list.item(0)
    assert "template" in item.text().lower() or "Template" in item.text()
    # fill page open
    assert screen.pages.currentWidget() is screen.fill_page
    assert set(screen.inputs) == {"recipient_name", "letter_date", "amount"}
    assert screen.inputs["recipient_name"].accessibleName() == "Recipient name"


def test_generate_and_open_word(qtbot, letters_window, monkeypatch):
    window, context, _actor, tmp_path = letters_window
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.letters

    # no PDF converter available -> Word only message
    context.letters._pdf_converter = lambda docx_path, pdf_path: None

    src = _template_docx(tmp_path)
    monkeypatch.setattr(
        "PySide6.QtWidgets.QFileDialog.getOpenFileName",
        staticmethod(lambda *a, **k: (str(src), "Word documents (*.docx)")),
    )
    qtbot.mouseClick(screen.add_button, Qt.MouseButton.LeftButton)

    screen.inputs["recipient_name"].setText("Ada & Co")
    screen.inputs["letter_date"].setText("12/03/2026")
    screen.inputs["amount"].setText("1,500")

    opened: list[str] = []
    monkeypatch.setattr(
        QDesktopServices,
        "openUrl",
        staticmethod(lambda url: opened.append(url.toLocalFile()) or True),
    )
    qtbot.mouseClick(screen.generate_button, Qt.MouseButton.LeftButton)

    assert screen.result_label.isVisible() if hasattr(screen.result_label, "isVisible") else True
    assert "Letter saved" in screen.result_label.text() or "saved" in screen.result_label.text().lower()
    assert strings.t("error_letter_pdf_unavailable") in screen.result_label.text()
    assert screen.open_word_button.isEnabled() is True
    assert screen.open_pdf_button.isEnabled() is False

    qtbot.mouseClick(screen.open_word_button, Qt.MouseButton.LeftButton)
    assert opened and opened[-1].endswith(".docx")


def test_missing_value_shows_error(qtbot, letters_window, monkeypatch):
    window, _context, _actor, tmp_path = letters_window
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.letters

    src = _template_docx(tmp_path)
    monkeypatch.setattr(
        "PySide6.QtWidgets.QFileDialog.getOpenFileName",
        staticmethod(lambda *a, **k: (str(src), "Word documents (*.docx)")),
    )
    qtbot.mouseClick(screen.add_button, Qt.MouseButton.LeftButton)

    screen.inputs["recipient_name"].setText("")
    screen.inputs["letter_date"].setText("2026-03-12")
    screen.inputs["amount"].setText("10")
    qtbot.mouseClick(screen.generate_button, Qt.MouseButton.LeftButton)
    assert screen.error_label.isVisible() is True
    assert "Recipient name" in screen.error_label.text() or "recipient" in screen.error_label.text().lower()


def test_field_editor_saves_type_and_label(qtbot, letters_window, monkeypatch):
    window, _context, _actor, tmp_path = letters_window
    qtbot.mouseClick(window.home.buttons["letters"], Qt.MouseButton.LeftButton)
    screen = window.letters

    src = _template_docx(tmp_path)
    monkeypatch.setattr(
        "PySide6.QtWidgets.QFileDialog.getOpenFileName",
        staticmethod(lambda *a, **k: (str(src), "Word documents (*.docx)")),
    )
    qtbot.mouseClick(screen.add_button, Qt.MouseButton.LeftButton)

    # open field editor
    qtbot.mouseClick(screen.edit_fields_button, Qt.MouseButton.LeftButton)
    assert screen.pages.currentWidget() is screen.fields_page

    # change recipient_name to date with a new label
    for row in range(screen.fields_table.rowCount()):
        name_item = screen.fields_table.item(row, 0)
        if name_item is not None and name_item.text() == "recipient_name":
            label_widget = screen.fields_table.cellWidget(row, 1)
            type_widget = screen.fields_table.cellWidget(row, 2)
            label_widget.setText("Recipient")
            index = type_widget.findData("date")
            type_widget.setCurrentIndex(index)

    qtbot.mouseClick(screen.save_fields_button, Qt.MouseButton.LeftButton)
    assert screen.pages.currentWidget() is screen.fill_page
    assert "Fields saved" in screen.result_label.text() or "saved" in screen.result_label.text().lower()
    assert screen.inputs["recipient_name"].placeholderText() == t("letters_date_hint")
    # label updated
    # find label widget text
    found = False
    for i in range(screen.form_container.layout().count()):
        w = screen.form_container.layout().itemAt(i).widget()
        if w is not None:
            for child in w.children():
                if isinstance(child, QLabel) and child.text() == "Recipient":
                    found = True
    assert found
