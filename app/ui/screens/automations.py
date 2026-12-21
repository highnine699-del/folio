"""Automations screen (Phase 7): create and run automations."""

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

logger = logging.getLogger(__name__)


class AutomationsScreen(QWidget):
    def __init__(
        self,
        automations: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._automations = automations
        self._actor = actor

        layout = QVBoxLayout(self)
        self.heading = QLabel("Automations")
        layout.addWidget(self.heading)

        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget)

        button_row = QHBoxLayout()
        self.create_button = QPushButton("Create")
        self.add_button = self.create_button
        button_row.addWidget(self.create_button)

        self.run_button = QPushButton("Run")
        button_row.addWidget(self.run_button)

        self.refresh_button = QPushButton("Refresh")
        button_row.addWidget(self.refresh_button)

        layout.addLayout(button_row)

        self.message_label = QLabel("")
        layout.addWidget(self.message_label)

        self.back_button = QPushButton("Back to Home")
        layout.addWidget(self.back_button)

        self.back_requested = self.back_button.clicked

    def refresh(self) -> None:
        if self._automations is None or self._actor is None:
            self.message_label.setText("Automations are not available right now.")
            return
        try:
            items = self._automations.list_automations(self._actor)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Could not load automations")
            self.message_label.setText(str(exc))
            return
        self.list_widget.clear()
        for item in items:
            self.list_widget.addItem(getattr(item, "name", None) or str(item))
        self.message_label.setText("Automations loaded.")
