"""Email Assist screen (Phase 8): priority, draft preview and Create Draft."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.background import UiTaskQueue, submit
from app.ui.strings import t

logger = logging.getLogger(__name__)


class EmailAssistScreen(QWidget):
    def __init__(
        self,
        email_assist: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
        *,
        tasks: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = email_assist
        self._actor = actor
        self._tasks = tasks
        self._items: list[Any] = []
        self._busy = False
        self._results = UiTaskQueue(self, self._handle_result)

        layout = QVBoxLayout(self)
        self.heading = QLabel(t("email_assist_heading"))
        self.heading.setObjectName("heading")
        layout.addWidget(self.heading)

        self.consent_label = QLabel(t("email_assist_consent_warning"))
        self.consent_label.setWordWrap(True)
        layout.addWidget(self.consent_label)

        switch_row = QHBoxLayout()
        self.enable_button = QPushButton(t("email_assist_enable"))
        self.disable_button = QPushButton(t("email_assist_disable"))
        self.reconnect_button = QPushButton(t("email_assist_reconnect"))
        self.refresh_button = QPushButton(t("email_assist_refresh"))
        switch_row.addWidget(self.enable_button)
        switch_row.addWidget(self.disable_button)
        switch_row.addWidget(self.reconnect_button)
        switch_row.addWidget(self.refresh_button)
        layout.addLayout(switch_row)

        self.allow_ai_checkbox = QCheckBox(t("email_assist_allow_ai"))
        layout.addWidget(self.allow_ai_checkbox)
        self.allow_ai_hint = QLabel(t("email_assist_allow_ai_hint"))
        self.allow_ai_hint.setWordWrap(True)
        layout.addWidget(self.allow_ai_hint)

        self.messages_heading = QLabel(t("email_assist_messages_heading"))
        layout.addWidget(self.messages_heading)
        self.messages_list = QListWidget()
        layout.addWidget(self.messages_list)

        self.draft_heading = QLabel(t("email_assist_draft_heading"))
        layout.addWidget(self.draft_heading)
        self.draft_preview = QPlainTextEdit()
        self.draft_preview.setReadOnly(True)
        self.draft_preview.setPlaceholderText(t("email_assist_draft_empty"))
        layout.addWidget(self.draft_preview)

        self.create_draft_button = QPushButton(t("email_assist_create_draft"))
        layout.addWidget(self.create_draft_button)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        self.back_button = QPushButton(t("email_assist_back"))
        layout.addWidget(self.back_button)

        self.back_requested = self.back_button.clicked
        self.enable_button.clicked.connect(self.enable_assist)
        self.disable_button.clicked.connect(self.disable_assist)
        self.reconnect_button.clicked.connect(self.reconnect)
        self.refresh_button.clicked.connect(self.refresh)
        self.allow_ai_checkbox.toggled.connect(self.set_allow_ai)
        self.messages_list.currentRowChanged.connect(self._show_preview)
        self.create_draft_button.clicked.connect(self.create_draft)

    def _selected_item(self) -> Any:
        row = self.messages_list.currentRow()
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def _status_message(self, status: dict[str, Any]) -> str:
        if status.get("needs_reconnect"):
            return str(status.get("message") or t("email_assist_reconnect_needed"))
        return t("email_assist_enabled") if status.get("enabled") else t("email_assist_disabled")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for button in (
            self.enable_button,
            self.disable_button,
            self.reconnect_button,
            self.refresh_button,
            self.create_draft_button,
        ):
            button.setEnabled(not busy)
        self.allow_ai_checkbox.setEnabled(not busy)

    def _show_error(self, message: str) -> None:
        self.message_label.setText(message)
        self._items = []
        self.messages_list.clear()
        self.draft_preview.setPlainText("")

    def refresh(self) -> None:
        if self._busy:
            return
        if self._service is None or self._actor is None:
            self.message_label.setText(t("email_assist_not_available"))
            return
        self.message_label.setText(t("email_assist_loading"))
        self._set_busy(True)
        submit(self._tasks, self._refresh_worker)
        self._results.drain()

    def _refresh_worker(self) -> None:
        try:
            status = self._service.email_assist_status(self._actor)
            items = self._service.recent_email_messages(self._actor)
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not load Email Assist data")
            self._results.put("error", t("email_assist_not_available"))
        else:
            self._results.put("loaded", (status, items))

    def _apply_loaded(self, status: dict[str, Any], items: Any) -> None:
        self._items = list(items)
        self.messages_list.clear()
        for item in self._items:
            line = f"{item.sender} — {item.subject} — {t('email_assist_priority', priority=item.priority)}"
            if item.automatic:
                line = f"{line} — {t('email_assist_automatic')}"
            self.messages_list.addItem(line)
        if not self._items:
            self.message_label.setText(t("email_assist_messages_empty"))
        else:
            self.message_label.setText(self._status_message(status))
        self.allow_ai_checkbox.blockSignals(True)
        self.allow_ai_checkbox.setChecked(bool(status.get("allow_ai")))
        self.allow_ai_checkbox.blockSignals(False)
        if self._items:
            self.messages_list.setCurrentRow(0)

    def _handle_result(self, kind: str, payload: Any) -> None:
        if kind == "loaded":
            self._set_busy(False)
            status, items = payload
            self._apply_loaded(status, items)
        elif kind == "error":
            self._set_busy(False)
            self._show_error(str(payload))
        elif kind == "reconnected":
            self._set_busy(False)
            self.refresh()
            self.message_label.setText(t("connectors_connect_done"))
        elif kind == "draft_created":
            self._set_busy(False)
            result = payload
            message = result.get("message") if isinstance(result, dict) else None
            self.message_label.setText(
                str(message or t("email_assist_draft_created"))
            )

    def _show_preview(self, row: int) -> None:
        if 0 <= row < len(self._items):
            preview = getattr(self._items[row], "draft_preview", "") or ""
            self.draft_preview.setPlainText(preview)
        else:
            self.draft_preview.setPlainText("")

    def enable_assist(self) -> None:
        if self._service is None or self._actor is None:
            self.message_label.setText(t("email_assist_not_available"))
            return
        try:
            result = self._service.enable_email_assist(self._actor, True)
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        if result.get("needs_reconnect"):
            self.message_label.setText(t("email_assist_reconnect_needed"))
        else:
            self.message_label.setText(t("email_assist_enabled"))

    def disable_assist(self) -> None:
        if self._service is None or self._actor is None:
            self.message_label.setText(t("email_assist_not_available"))
            return
        try:
            self._service.enable_email_assist(self._actor, False)
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        self.message_label.setText(t("email_assist_disabled"))

    def reconnect(self) -> None:
        if self._service is None or self._actor is None:
            self.message_label.setText(t("email_assist_not_available"))
            return
        if self._busy:
            return
        self.message_label.setText(t("email_assist_reconnecting"))
        self._set_busy(True)
        submit(self._tasks, self._reconnect_worker)
        self._results.drain()

    def _reconnect_worker(self) -> None:
        try:
            self._service.reconnect_google(self._actor)
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not reconnect Google for Email Assist")
            self._results.put("error", t("error_google_sign_in_failed"))
        else:
            self._results.put("reconnected")

    def set_allow_ai(self, checked: bool) -> None:
        if self._service is None or self._actor is None:
            return
        try:
            self._service.set_email_assist_allow_ai(self._actor, bool(checked))
        except FolioError as exc:
            self.message_label.setText(exc.message)

    def create_draft(self) -> None:
        if self._service is None or self._actor is None:
            self.message_label.setText(t("email_assist_not_available"))
            return
        if self._busy:
            return
        item = self._selected_item()
        if item is None:
            self.message_label.setText(t("error_gmail_message_required"))
            return
        message_id = item.id
        self.message_label.setText(t("email_assist_drafting"))
        self._set_busy(True)
        submit(self._tasks, self._draft_worker, message_id)
        self._results.drain()

    def _draft_worker(self, message_id: Any) -> None:
        try:
            result = self._service.create_draft(
                self._actor, message_id=message_id
            )
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not create Gmail draft")
            self._results.put("error", t("error_google_unreachable"))
        else:
            self._results.put("draft_created", result)
