"""Letters and Forms screen (Phase 5).

A supervisor registers a Word template and chooses the type and label of each
placeholder. Every member of staff can then open a template, fill in the form
and make a letter. The Word file is always made; a PDF is made too when
Microsoft Word or LibreOffice headless is on the computer.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.services.letter_service import FieldSpec, GeneratedLetter, Template
from app.ui.background import UiTaskQueue, submit
from app.ui.strings import t

logger = logging.getLogger("folio.ui")


class LettersScreen(QWidget):
    back_requested = Signal()

    def __init__(
        self,
        letters: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
        *,
        tasks: Callable[..., Any] | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("lettersScreen")
        self.letters = letters
        self.actor = actor
        self.tasks = tasks
        self.templates: list[Template] = []
        self.current_template: Template | None = None
        self.current_fields: list[FieldSpec] = []
        self.last_letter: GeneratedLetter | None = None
        self.inputs: dict[str, QLineEdit] = {}
        self.is_supervisor = bool(actor is not None and getattr(actor, "role", "") == "supervisor")
        self._busy = False
        self._results = UiTaskQueue(self, self._handle_result)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(12)

        heading = QLabel(t("letters_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)

        # -- template list page -------------------------------------------
        self.list_page = QWidget()
        lp = QVBoxLayout(self.list_page)
        lp.setContentsMargins(0, 0, 0, 0)
        lp.setSpacing(10)

        self.list_empty = QLabel(t("letters_templates_empty"))
        self.list_empty.setObjectName("mutedText")
        self.list_empty.setWordWrap(True)
        lp.addWidget(self.list_empty)

        self.template_list = QListWidget()
        self.template_list.setObjectName("lettersTemplateList")
        self.template_list.itemClicked.connect(self._on_template_clicked)
        lp.addWidget(self.template_list, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addStretch(1)
        self.sample_button = QPushButton(t("letters_sample_button"))
        self.sample_button.setObjectName("lettersSampleButton")
        self.sample_button.setEnabled(self.is_supervisor)
        self.sample_button.clicked.connect(self.create_sample_template)
        buttons.addWidget(self.sample_button)
        self.add_button = QPushButton(t("letters_add_template"))
        self.add_button.setObjectName("lettersAddTemplateButton")
        self.add_button.setEnabled(self.is_supervisor)
        self.add_button.clicked.connect(self.add_template)
        buttons.addWidget(self.add_button)
        self.list_back_button = QPushButton(t("letters_back"))
        self.list_back_button.setObjectName("backButton")
        self.list_back_button.clicked.connect(self.back_requested.emit)
        buttons.addWidget(self.list_back_button)
        lp.addLayout(buttons)
        self.pages.addWidget(self.list_page)

        # -- fill page ----------------------------------------------------
        self.fill_page = QWidget()
        fp = QVBoxLayout(self.fill_page)
        fp.setContentsMargins(0, 0, 0, 0)
        fp.setSpacing(10)

        self.fill_title = QLabel(t("letters_fill_heading"))
        self.fill_title.setObjectName("subheading")
        self.fill_title.setWordWrap(True)
        fp.addWidget(self.fill_title)

        self.fill_hint = QLabel(t("letters_fill_hint"))
        self.fill_hint.setObjectName("mutedText")
        self.fill_hint.setWordWrap(True)
        fp.addWidget(self.fill_hint)

        self.fields_error = QLabel("")
        self.fields_error.setObjectName("errorText")
        self.fields_error.setWordWrap(True)
        self.fields_error.setVisible(False)
        fp.addWidget(self.fields_error)

        self.form_container = QWidget()
        self.form_layout = QVBoxLayout(self.form_container)
        self.form_layout.setContentsMargins(0, 0, 0, 0)
        self.form_layout.setSpacing(8)
        fp.addWidget(self.form_container)

        self.make_pdf_box = QCheckBox(t("letters_make_pdf"))
        self.make_pdf_box.setObjectName("lettersMakePdf")
        self.make_pdf_box.setChecked(True)
        fp.addWidget(self.make_pdf_box)

        self.result_label = QLabel("")
        self.result_label.setObjectName("messageText")
        self.result_label.setWordWrap(True)
        fp.addWidget(self.result_label)

        self.result_actions = QHBoxLayout()
        self.result_actions.setSpacing(12)
        self.open_word_button = QPushButton(t("letters_open_word"))
        self.open_word_button.setObjectName("lettersOpenWordButton")
        self.open_word_button.setEnabled(False)
        self.open_word_button.clicked.connect(self.open_word)
        self.result_actions.addWidget(self.open_word_button)
        self.open_pdf_button = QPushButton(t("letters_open_pdf"))
        self.open_pdf_button.setObjectName("lettersOpenPdfButton")
        self.open_pdf_button.setEnabled(False)
        self.open_pdf_button.clicked.connect(self.open_pdf)
        self.result_actions.addWidget(self.open_pdf_button)
        self.open_folder_button = QPushButton(t("letters_open_folder"))
        self.open_folder_button.setObjectName("lettersOpenFolderButton")
        self.open_folder_button.setEnabled(False)
        self.open_folder_button.clicked.connect(self.open_folder)
        self.result_actions.addWidget(self.open_folder_button)
        self.result_actions.addStretch(1)
        fp.addLayout(self.result_actions)

        fill_buttons = QHBoxLayout()
        fill_buttons.setSpacing(12)
        fill_buttons.addStretch(1)
        self.edit_fields_button = QPushButton(t("letters_edit_fields"))
        self.edit_fields_button.setObjectName("lettersEditFieldsButton")
        self.edit_fields_button.setEnabled(self.is_supervisor)
        self.edit_fields_button.clicked.connect(self.open_field_editor)
        fill_buttons.addWidget(self.edit_fields_button)
        self.generate_button = QPushButton(t("letters_generate"))
        self.generate_button.setObjectName("lettersGenerateButton")
        self.generate_button.clicked.connect(self.generate)
        fill_buttons.addWidget(self.generate_button)
        self.fill_back_button = QPushButton(t("letters_fill_back"))
        self.fill_back_button.setObjectName("backButton")
        self.fill_back_button.clicked.connect(self._back_to_list)
        fill_buttons.addWidget(self.fill_back_button)
        fp.addLayout(fill_buttons)
        self.pages.addWidget(self.fill_page)

        # -- field editor page -------------------------------------------
        self.fields_page = QWidget()
        fep = QVBoxLayout(self.fields_page)
        fep.setContentsMargins(0, 0, 0, 0)
        fep.setSpacing(10)

        fields_heading = QLabel(t("letters_fields_heading"))
        fields_heading.setObjectName("subheading")
        fields_heading.setWordWrap(True)
        fep.addWidget(fields_heading)

        fields_hint = QLabel(t("letters_fields_hint"))
        fields_hint.setObjectName("mutedText")
        fields_hint.setWordWrap(True)
        fep.addWidget(fields_hint)

        self.fields_table_error = QLabel("")
        self.fields_table_error.setObjectName("errorText")
        self.fields_table_error.setWordWrap(True)
        self.fields_table_error.setVisible(False)
        fep.addWidget(self.fields_table_error)

        self.fields_table = QTableWidget(0, 3)
        self.fields_table.setObjectName("lettersFieldsTable")
        self.fields_table.setHorizontalHeaderLabels(
            [t("letters_field_name"), t("letters_field_label"), t("letters_field_type")]
        )
        self.fields_table.horizontalHeader().setStretchLastSection(False)
        fep.addWidget(self.fields_table, 1)

        fields_buttons = QHBoxLayout()
        fields_buttons.setSpacing(12)
        fields_buttons.addStretch(1)
        self.save_fields_button = QPushButton(t("letters_save_fields"))
        self.save_fields_button.setObjectName("lettersSaveFieldsButton")
        self.save_fields_button.clicked.connect(self.save_fields)
        fields_buttons.addWidget(self.save_fields_button)
        self.cancel_fields_button = QPushButton(t("letters_cancel_fields"))
        self.cancel_fields_button.setObjectName("backButton")
        self.cancel_fields_button.clicked.connect(self._cancel_fields)
        fields_buttons.addWidget(self.cancel_fields_button)
        fep.addLayout(fields_buttons)
        self.pages.addWidget(self.fields_page)

    # -- data -------------------------------------------------------------
    def refresh(self) -> None:
        self._clear_error()
        self._load_templates()
        self.pages.setCurrentWidget(self.list_page)
        self.template_list.setFocus()

    def _load_templates(self) -> None:
        self.template_list.clear()
        self.templates = []
        if self.letters is None or self.actor is None:
            self.list_empty.setVisible(True)
            return
        try:
            self.templates = self.letters.list_templates(self.actor)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self.list_empty.setVisible(len(self.templates) == 0)
        for template in self.templates:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, template.id)
            item.setText(f"{template.name} ({template.kind})")
            self.template_list.addItem(item)

    def _on_template_clicked(self, item: QListWidgetItem) -> None:
        template_id = item.data(Qt.ItemDataRole.UserRole)
        for template in self.templates:
            if template.id == template_id:
                self.open_template(template)
                return

    def open_template(self, template: Template) -> None:
        self.current_template = template
        self.current_fields = list(template.fields)
        self.last_letter = None
        self._clear_error()
        self._clear_fields_error()
        self._build_form()
        self.result_label.setText("")
        self.open_word_button.setEnabled(False)
        self.open_pdf_button.setEnabled(False)
        self.open_folder_button.setEnabled(False)
        self.pages.setCurrentWidget(self.fill_page)
        self.fill_title.setText(template.name)
        if self.inputs:
            next(iter(self.inputs.values())).setFocus()

    def _build_form(self) -> None:
        # Clear the existing form widgets.
        while self.form_layout.count():
            child = self.form_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()
        self.inputs = {}
        for field in self.current_fields:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(12)
            label = QLabel(field.label)
            label.setObjectName("mutedText")
            row_layout.addWidget(label, 1)
            edit = QLineEdit()
            edit.setObjectName(f"letterField_{field.name}")
            edit.setAccessibleName(field.label)
            if field.type == "date":
                edit.setPlaceholderText(t("letters_date_hint"))
            row_layout.addWidget(edit, 2)
            self.form_layout.addWidget(row)
            self.inputs[field.name] = edit

    def add_template(self) -> None:
        if not self.is_supervisor or self.letters is None or self.actor is None:
            return
        path, _ = QFileDialog.getOpenFileName(
            self, t("letters_add_dialog_title"), "", "Word documents (*.docx)"
        )
        if not path:
            return
        name = Path(path).stem.strip() or "Template"
        try:
            template = self.letters.register_template(self.actor, path, name)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self._clear_error()
        self.templates.append(template)
        self._load_templates()
        self.open_template(template)

    def create_sample_template(self) -> None:
        if not self.is_supervisor or self.letters is None or self.actor is None:
            return
        self._clear_error()
        try:
            template = self.letters.create_sample_template(self.actor)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self._load_templates()
        self.open_template(template)
        self.result_label.setText(t("letters_sample_created"))

    def generate(self) -> None:
        if self._busy:
            return
        self._clear_error()
        self._clear_fields_error()
        if self.letters is None or self.actor is None or self.current_template is None:
            self._show_error(t("error_letter_template_missing"))
            return
        values = {name: edit.text() for name, edit in self.inputs.items()}
        template_id = self.current_template.id
        make_pdf = self.make_pdf_box.isChecked()
        self.result_label.setText(t("letters_generating"))
        self._set_busy(True)
        submit(self.tasks, self._generate_worker, template_id, values, make_pdf)
        self._results.drain()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (self.generate_button, self.fill_back_button, self.make_pdf_box):
            widget.setEnabled(not busy)
        self.edit_fields_button.setEnabled(not busy and self.is_supervisor)
        for edit in self.inputs.values():
            edit.setEnabled(not busy)

    def _generate_worker(
        self, template_id: int, values: dict[str, str], make_pdf: bool
    ) -> None:
        try:
            letter = self.letters.generate(
                self.actor, template_id, values, make_pdf
            )
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:
            logger.exception("Letter generation task failed")
            self._results.put("error", t("error_letter_generate_failed"))
        else:
            self._results.put("letter", letter)

    def _handle_result(self, kind: str, payload: Any) -> None:
        if kind == "letter":
            self._set_busy(False)
            self._show_letter(payload)
        elif kind == "error":
            self._set_busy(False)
            self.result_label.setText("")
            self._show_error(str(payload))

    def _show_letter(self, letter: GeneratedLetter) -> None:
        self.last_letter = letter
        self.result_label.setText(t("letters_result_saved", path=letter.docx_path))
        if letter.pdf_path:
            self.result_label.setText(
                t("letters_result_saved", path=letter.docx_path)
                + "\n"
                + t("letters_result_pdf", path=letter.pdf_path)
            )
        elif letter.pdf_requested and letter.pdf_message:
            self.result_label.setText(
                t("letters_result_saved", path=letter.docx_path)
                + "\n"
                + letter.pdf_message
            )
        self.open_word_button.setEnabled(True)
        self.open_pdf_button.setEnabled(bool(letter.pdf_path))
        self.open_folder_button.setEnabled(True)

    def open_field_editor(self) -> None:
        if not self.is_supervisor or self.current_template is None:
            return
        self._clear_fields_error()
        self.fields_table.setRowCount(0)
        for field in self.current_fields:
            row = self.fields_table.rowCount()
            self.fields_table.insertRow(row)
            name_item = QTableWidgetItem(field.name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.fields_table.setItem(row, 0, name_item)
            label_edit = QLineEdit(field.label)
            label_edit.setObjectName(f"letterFieldLabel_{field.name}")
            self.fields_table.setCellWidget(row, 1, label_edit)
            type_combo = QComboBox()
            type_combo.setObjectName(f"letterFieldType_{field.name}")
            for value, label in (
                ("text", t("letters_field_type_text")),
                ("number", t("letters_field_type_number")),
                ("date", t("letters_field_type_date")),
            ):
                type_combo.addItem(label, value)
            index = type_combo.findData(field.type)
            if index >= 0:
                type_combo.setCurrentIndex(index)
            self.fields_table.setCellWidget(row, 2, type_combo)
        self.pages.setCurrentWidget(self.fields_page)

    def save_fields(self) -> None:
        if self.letters is None or self.actor is None or self.current_template is None:
            return
        self._clear_fields_error()
        fields: list[dict[str, str]] = []
        for row in range(self.fields_table.rowCount()):
            name_item = self.fields_table.item(row, 0)
            name = name_item.text() if name_item is not None else ""
            label_widget = self.fields_table.cellWidget(row, 1)
            type_widget = self.fields_table.cellWidget(row, 2)
            label = label_widget.text() if isinstance(label_widget, QLineEdit) else ""
            ftype = type_widget.currentData() if isinstance(type_widget, QComboBox) else "text"
            fields.append({"name": name, "label": label, "type": ftype})
        try:
            updated = self.letters.save_fields(self.actor, self.current_template.id, fields)
        except FolioError as exc:
            self._show_fields_error(exc.message)
            return
        self.current_fields = list(updated)
        self.current_template = Template(
            id=self.current_template.id,
            name=self.current_template.name,
            kind=self.current_template.kind,
            file_path=self.current_template.file_path,
            fields=tuple(self.current_fields),
            created_at=self.current_template.created_at,
        )
        self._build_form()
        self.pages.setCurrentWidget(self.fill_page)
        self.result_label.setText(t("letters_fields_saved"))

    def _cancel_fields(self) -> None:
        self._clear_fields_error()
        self.pages.setCurrentWidget(self.fill_page)

    def _back_to_list(self) -> None:
        self._clear_error()
        self.pages.setCurrentWidget(self.list_page)
        self.template_list.setFocus()

    def open_word(self) -> None:
        if self.last_letter is None:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self.last_letter.docx_path)):
            self._show_error(t("letters_open_failed"))

    def open_pdf(self) -> None:
        if self.last_letter is None or not self.last_letter.pdf_path:
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self.last_letter.pdf_path)):
            self._show_error(t("letters_open_failed"))

    def open_folder(self) -> None:
        if self.last_letter is None:
            return
        folder = str(Path(self.last_letter.docx_path).parent)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            self._show_error(t("letters_open_failed"))

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.setVisible(False)

    def _show_fields_error(self, message: str) -> None:
        self.fields_table_error.setText(message)
        self.fields_table_error.setVisible(True)

    def _clear_fields_error(self) -> None:
        self.fields_table_error.setText("")
        self.fields_table_error.setVisible(False)
