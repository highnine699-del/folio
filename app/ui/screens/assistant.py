"""Ask for Help screen (Phase 9): question, answer and clickable sources."""

from __future__ import annotations

import logging
from collections.abc import Callable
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
from app.ui.background import UiTaskQueue, submit
from app.ui.strings import t

logger = logging.getLogger("folio.ui")


class AssistantScreen(QWidget):
    back_requested = Signal()
    open_document = Signal(int, int)
    open_review = Signal(int)

    def __init__(
        self,
        assistant: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
        *,
        search: Any = None,
        tasks: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("assistantScreen")
        self._service = assistant
        self._actor = actor
        self._search = search
        self._tasks = tasks
        self._library: Any = None
        self._provider = "none"
        self.result: Any = None
        self._busy = False
        self._results = UiTaskQueue(self, self._handle_result)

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

        library_row = QHBoxLayout()
        library_row.setSpacing(12)
        self.library_label = QLabel("")
        self.library_label.setObjectName("assistantLibraryCounts")
        self.library_label.setWordWrap(True)
        library_row.addWidget(self.library_label, 1)
        self.waiting_button = QPushButton(t("library_waiting_button"))
        self.waiting_button.setObjectName("assistantWaitingButton")
        self.waiting_button.setVisible(False)
        self.waiting_button.clicked.connect(self.open_waiting_review)
        library_row.addWidget(self.waiting_button)
        layout.addLayout(library_row)

        self.ai_status_label = QLabel("")
        self.ai_status_label.setObjectName("assistantAiStatus")
        self.ai_status_label.setWordWrap(True)
        self.ai_status_label.setVisible(False)
        layout.addWidget(self.ai_status_label)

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
    def _update_library(self) -> None:
        if self._search is None or self._actor is None:
            self._library = None
            self.library_label.setText("")
            self.waiting_button.setVisible(False)
            return
        try:
            counts = self._search.library_counts(self._actor)
        except (FolioError, AttributeError):
            self._library = None
            self.library_label.setText("")
            self.waiting_button.setVisible(False)
            return
        self._library = counts
        searchable = int(getattr(counts, "searchable", 0) or 0)
        waiting = int(getattr(counts, "waiting_review", 0) or 0)
        self.library_label.setText(
            t("library_counts", searchable=searchable, waiting=waiting)
        )
        first_waiting = getattr(counts, "first_waiting_document_id", None)
        self.waiting_button.setVisible(waiting > 0 and first_waiting is not None)

    def _nothing_approved_message(self) -> str:
        waiting = int(getattr(self._library, "waiting_review", 0) or 0)
        if waiting > 0:
            return t("library_nothing_approved_waiting", waiting=waiting)
        return t("library_nothing_approved_none")

    def open_waiting_review(self) -> None:
        first_waiting = getattr(self._library, "first_waiting_document_id", None)
        if first_waiting is None:
            self._show_error(t("library_waiting_missing"))
            return
        self.open_review.emit(int(first_waiting))

    def _read_status(self) -> bool:
        allow = False
        provider = "none"
        if self._service is not None and self._actor is not None:
            try:
                status = self._service.status(self._actor)
                allow = bool(status.get("allow_documents_ai"))
                provider = str(status.get("provider") or "none")
            except FolioError as exc:
                self._show_error(exc.message)
        self._provider = provider
        if provider == "none":
            self.ai_status_label.setText(t("assistant_no_provider"))
            self.ai_status_label.setVisible(True)
        else:
            self.ai_status_label.setText("")
            self.ai_status_label.setVisible(False)
        return allow

    def refresh(self) -> None:
        """Read the privacy switch and put the cursor in the question box."""
        self._clear_error()
        allow = self._read_status()
        self._update_library()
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

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.ask_button.setEnabled(not busy)
        self.question_input.setEnabled(not busy)
        can_switch = bool(
            self._actor is not None
            and getattr(self._actor, "role", "") == "supervisor"
        )
        self.allow_documents_checkbox.setEnabled(not busy and can_switch)

    def ask(self) -> None:
        if self._busy:
            return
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
        self._read_status()
        self._update_library()
        self.answer_label.setText(t("assistant_thinking"))
        self._set_busy(True)
        submit(self._tasks, self._ask_worker, question)
        self._results.drain()

    def _ask_worker(self, question: str) -> None:
        try:
            result = self._service.ask(self._actor, question)
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:
            logger.exception("Ask task failed")
            self._results.put("error", t("assistant_not_available"))
        else:
            self._results.put("answer", (question, result))

    def _handle_result(self, kind: str, payload: Any) -> None:
        if kind == "error":
            self._set_busy(False)
            self._show_error(str(payload))
        elif kind == "answer":
            self._set_busy(False)
            question, result = payload
            self._show_answer(question, result)

    def _show_answer(self, question: str, result: Any) -> None:
        self.result = result
        answer_text = str(result.answer or "")
        sources = tuple(getattr(result, "sources", ()) or ())
        if self._library is not None and self._library.searchable == 0:
            answer_text = self._nothing_approved_message()
        elif (
            self._library is not None
            and not sources
            and bool(getattr(result, "insufficient", False))
            and not bool(getattr(result, "needs_permission", False))
            and answer_text == t("assistant_insufficient")
        ):
            answer_text = t("assistant_no_match", query=question)
        self.answer_label.setText(answer_text)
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
