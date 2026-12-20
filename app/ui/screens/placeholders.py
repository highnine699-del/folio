"""Placeholder screens for parts that arrive in later phases."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from app.ui.strings import t


class PlaceholderScreen(QWidget):
    back_requested = Signal()

    def __init__(self, title_key: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("placeholderScreen")
        self.title_key = title_key
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(20)

        self.title_label = QLabel(t(title_key))
        self.title_label.setObjectName("heading")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.body_label = QLabel(t("placeholder_body"))
        self.body_label.setObjectName("mutedText")
        self.body_label.setWordWrap(True)
        layout.addWidget(self.body_label)

        self.back_button = QPushButton(t("placeholder_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        layout.addWidget(self.back_button)
        layout.addStretch(1)
