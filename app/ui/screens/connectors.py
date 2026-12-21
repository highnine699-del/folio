"""Connectors screen (Phase 6): connect and manage external services."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.ui.strings import t

logger = logging.getLogger(__name__)


class ConnectorsScreen(QWidget):
    def __init__(
        self,
        connectors: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._connectors = connectors
        self._actor = actor

        layout = QVBoxLayout(self)
        self.heading = QLabel(t("connectors_heading"))
        layout.addWidget(self.heading)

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

        self.refresh_button = QPushButton(t("connectors_refresh"))
        button_row.addWidget(self.refresh_button)

        layout.addLayout(button_row)

        self.message_label = QLabel("")
        layout.addWidget(self.message_label)

        self.back_button = QPushButton(t("connectors_back"))
        layout.addWidget(self.back_button)

        self.back_requested = self.back_button.clicked

    def refresh(self) -> None:
        if self._connectors is None or self._actor is None:
            self.message_label.setText(t("connectors_not_available"))
            return
        try:
            items = self._connectors.list_connectors(self._actor)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Could not load connectors")
            self.message_label.setText(str(exc))
            return
        self.list_widget.clear()
        for item in items:
            self.list_widget.addItem(getattr(item, "name", None) or getattr(item, "account_email", "") or str(item))
        self.message_label.setText(t("connectors_loaded"))
