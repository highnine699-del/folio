"""Connectors screen (Phase 6): connect, test and fetch Gmail attachments."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.strings import t

logger = logging.getLogger(__name__)


class ConnectorsScreen(QWidget):
    open_email_assist = Signal()

    def __init__(
        self,
        connectors: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._connectors = connectors
        self._actor = actor
        self._items: list[Any] = []

        layout = QVBoxLayout(self)
        self.heading = QLabel(t("connectors_heading"))
        layout.addWidget(self.heading)

        self.hint_label = QLabel(t("connectors_connect_hint"))
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        button_row = QHBoxLayout()
        self.connect_button = QPushButton(t("connectors_connect"))
        self.connect_google_button = self.connect_button
        self.add_button = self.connect_button
        button_row.addWidget(self.connect_button)

        self.disconnect_button = QPushButton(t("connectors_disconnect"))
        self.remove_button = self.disconnect_button
        button_row.addWidget(self.disconnect_button)

        self.test_button = QPushButton(t("connectors_test"))
        button_row.addWidget(self.test_button)

        self.fetch_button = QPushButton(t("connectors_fetch"))
        button_row.addWidget(self.fetch_button)

        self.email_assist_button = QPushButton(t("connectors_email_assist"))
        button_row.addWidget(self.email_assist_button)

        self.refresh_button = QPushButton(t("connectors_refresh"))
        button_row.addWidget(self.refresh_button)

        layout.addLayout(button_row)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        self.back_button = QPushButton(t("connectors_back"))
        layout.addWidget(self.back_button)

        self.back_requested = self.back_button.clicked
        self.email_assist_button.clicked.connect(self.open_email_assist.emit)
        self.connect_button.clicked.connect(self.connect_google)
        self.refresh_button.clicked.connect(self.refresh)
        self.fetch_button.clicked.connect(self.fetch_attachments)
        self.test_button.clicked.connect(self.test_connection)
        self.disconnect_button.clicked.connect(self.disconnect_selected)

    def _selected_item(self) -> Any:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def refresh(self) -> None:
        if self._connectors is None or self._actor is None:
            self.message_label.setText(t("connectors_not_available"))
            return
        try:
            items = self._connectors.list_connectors(self._actor)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Could not load connectors")
            self.message_label.setText(getattr(exc, "message", None) or t("connectors_not_available"))
            return
        self._items = list(items)
        self.list_widget.clear()
        for item in self._items:
            self.list_widget.addItem(
                getattr(item, "name", None)
                or getattr(item, "account_email", None)
                or str(item)
            )
        if not self._items:
            self.message_label.setText(t("connectors_empty"))
        else:
            self.message_label.setText(t("connectors_loaded"))

    def connect_google(self) -> None:
        if self._connectors is None or self._actor is None:
            self.message_label.setText(t("connectors_not_available"))
            return
        try:
            self._connectors.connect_google_interactive(self._actor)
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not connect Google")
            self.message_label.setText(t("error_google_sign_in_failed"))
            return
        self.refresh()
        self.message_label.setText(t("connectors_connect_done"))

    def fetch_attachments(self) -> None:
        if self._connectors is None or self._actor is None:
            self.message_label.setText(t("connectors_not_available"))
            return
        item = self._selected_item()
        connector_id = getattr(item, "id", None) if item is not None else None
        try:
            results = self._connectors.fetch_gmail_attachments(
                self._actor, connector_id
            )
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not fetch Gmail attachments")
            self.message_label.setText(t("error_google_unreachable"))
            return
        self.message_label.setText(t("connectors_fetch_done", count=len(results)))

    def test_connection(self) -> None:
        if self._connectors is None or self._actor is None:
            self.message_label.setText(t("connectors_not_available"))
            return
        item = self._selected_item()
        if item is None:
            self.message_label.setText(t("connectors_select_hint"))
            return
        try:
            ok = self._connectors.test_connection(self._actor, item.id)
        except Exception:  # noqa: BLE001  # pragma: no cover - defensive
            self.message_label.setText(t("error_google_unreachable"))
            return
        self.message_label.setText(
            t("connectors_loaded") if ok else t("error_google_reconnect")
        )

    def disconnect_selected(self) -> None:
        if self._connectors is None or self._actor is None:
            self.message_label.setText(t("connectors_not_available"))
            return
        item = self._selected_item()
        if item is None:
            self.message_label.setText(t("connectors_select_hint"))
            return
        try:
            self._connectors.disconnect(self._actor, item.id)
        except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive
            self.message_label.setText(getattr(exc, "message", None) or t("connectors_not_available"))
            return
        self.refresh()
