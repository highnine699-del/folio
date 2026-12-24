"""Ask for Help screen (Phase 9): question, answer and clickable sources."""

from __future__ import annotations

from html import escape
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.strings import t


class AssistantScreen(QWidget):
    back_requested = Signal()
    open_document = Signal(int, int)

    def __init__(
        self,
        assistant: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("assistantScreen")
        self._service = assistant
        self._actor = actor
        self.result: Any = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(12)

        self.heading = QLabel(t("assistant_heading"))
        self.heading.setObjectName("heading")
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)

        self.hint_label = QLabel(t("assistant_hint"))
        self.hint_label.setObjectName("mutedText")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.switch_row = QHBoxLayout()
        self.allow_documents_checkbox = QCheckBox(t("assistant_allow_documents"))
        self.allow_documents_checkbox.setObjectName("assistantAllowDocuments")
        self.allow_documents_checkbox.setEnabled(
            bool(self._actor is not None and getattr(self._actor, "role", "") == "supervisor")
        )
        self.allow_documents_checkbox.toggled.connect(self.set_allow_documents)
        self.switch_row.addWidget(self.allow_documents_checkbox)
        layout.addLayout(self.switch_row)
        self.allow_documents_hint = QLabel(t("assistant_allow_documents_hint"))
        self.allow_documents_hint.setObjectName("mutedText")
        self.allow_documents_hint.setWordWrap(True)
        layout.addWidget(self.allow_documents_hint)

        question_row = QHBoxLayout()
        question_row.setSpacing(12)
        self.question_input = QLineEdit()
        self.question_input.setObjectName("assistantQuestionInput")
        self.question_input.setAccessibleName(t("assistant_question_label"))
        self.question_input.setPlaceholderText(t("assistant_placeholder"))
        self.question_input.returnPressed.connect(self.ask)
        self.ask_button = QPushButton(t("assistant_ask"))
        self.ask_button.setObjectName("assistantAskButton")
        self.ask_button.clicked.connect(self.ask)
        question_row.addWidget(self.question_input, 1)
        question_row.addWidget(self.ask_button)
        layout.addLayout(question_row)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.answer_heading = QLabel(t("assistant_answer_heading"))
        self.answer_heading.setObjectName("subheading")
        layout.addWidget(self.answer_heading)

        self.answer_label = QLabel("")
        self.answer_label.setObjectName("assistantAnswer")
        self.answer_label.setWordWrap(True)
        self.answer_label.setTextFormat(Qt.TextFormat.PlainText)
        self.answer_label.setOpenExternalLinks(False)
        self.answer_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.answer_label)

        self.sources_heading = QLabel(t("assistant_sources_heading"))
        self.sources_heading.setObjectName("subheading")
        layout.addWidget(self.sources_heading)

        self.sources_list = QListWidget()
        self.sources_list.setObjectName("assistantSourcesList")
        self.sources_list.itemClicked.connect(self._open_source)
        layout.addWidget(self.sources_list, 1)

        self.sources_heading.setVisible(False)
        self.sources_list.setVisible(False)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addStretch(1)
        self.back_button = QPushButton(t("assistant_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        buttons.addWidget(self.back_button)
        layout.addLayout(buttons)

    # -- data -------------------------------------------------------------
    def refresh(self) -> None:
        """Read the privacy switch and put the cursor in the question box."""
        self._clear_error()
        allow = False
        if self._service is not None and self._actor is not None:
            try:
                status = self._service.status(self._actor)
                allow = bool(status.get("allow_documents_ai"))
            except FolioError as exc:
                self._show_error(exc.message)
        self.allow_documents_checkbox.blockSignals(True)
        self.allow_documents_checkbox.setChecked(allow)
        self.allow_documents_checkbox.blockSignals(False)
        self.question_input.setFocus()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))

    def _clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.setVisible(False)

    def set_allow_documents(self, checked: bool) -> None:
        if self._service is None or self._actor is None:
            self._show_error(t("assistant_not_available"))
            return
        try:
            self._service.set_allow_documents_ai(self._actor, bool(checked))
        except FolioError as exc:
            self._show_error(exc.message)
            self.allow_documents_checkbox.blockSignals(True)
            self.allow_documents_checkbox.setChecked(not bool(checked))
            self.allow_documents_checkbox.blockSignals(False)

    def ask(self) -> None:
        question = self.question_input.text().strip()
        self._clear_error()
        self.answer_label.setText("")
        self.sources_list.clear()
        self.sources_heading.setVisible(False)
        self.sources_list.setVisible(False)
        self.result = None
        if not question:
            self._show_error(t("assistant_question_required"))
            return
        if self._service is None or self._actor is None:
            self._show_error(t("assistant_not_available"))
            return
        try:
            result = self._service.ask(self._actor, question)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self.result = result
        self.answer_label.setText(str(result.answer or ""))
        sources = tuple(getattr(result, "sources", ()) or ())
        if sources:
            self.sources_heading.setVisible(True)
            self.sources_list.setVisible(True)
            for source in sources:
                title = source.title or t("find_untitled")
                item = QListWidgetItem(
                    t(
                        "assistant_source_item",
                        title=title,
                        page=source.page_no,
                    )
                )
                item.setData(Qt.ItemDataRole.UserRole, source.document_id)
                item.setData(int(Qt.ItemDataRole.UserRole) + 1, source.page_no)
                self.sources_list.addItem(item)
                snippet = str(getattr(source, "snippet", "") or "")
                if snippet:
                    label = QLabel()
                    label.setObjectName("assistantSnippet")
                    label.setTextFormat(Qt.TextFormat.RichText)
                    label.setOpenExternalLinks(False)
                    label.setTextInteractionFlags(
                        Qt.TextInteractionFlag.NoTextInteraction
                    )
                    label.setWordWrap(True)
                    label.setText(
                        f"<b>{escape(title)} — Page {int(source.page_no)}</b>"
                        f"<br>{snippet}"
                    )
                    label.setAttribute(
                        Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                    )
                    label.setStyleSheet("background: transparent;")
                    label.setMinimumHeight(56)
                    self.sources_list.setItemWidget(item, label)

    def _open_source(self, item: QListWidgetItem) -> None:
        document_id = item.data(Qt.ItemDataRole.UserRole)
        page_no = item.data(int(Qt.ItemDataRole.UserRole) + 1)
        if document_id is None:
            return
        self.open_document.emit(int(document_id), int(page_no or 1))
