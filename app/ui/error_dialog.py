"""Unexpected-error dialog with a Copy Diagnostics button."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import diagnostics
from app.ui.strings import t


class ErrorDialog(QDialog):
    """Plain message about an unexpected error and one copy button."""

    def __init__(
        self,
        message: str,
        config: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("errorDialog")
        self.setWindowTitle(t("error_title"))
        self._config = config
        self.resize(560, 260)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        self.message_label = QLabel(message)
        self.message_label.setObjectName("errorDialogMessage")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)
        self.status_label = QLabel("")
        self.status_label.setObjectName("errorDialogStatus")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addStretch(1)
        self.copy_button = QPushButton(t("error_dialog_copy"))
        self.copy_button.setObjectName("errorDialogCopyButton")
        self.copy_button.clicked.connect(self.copy_diagnostics)
        buttons.addWidget(self.copy_button)
        self.close_button = QPushButton(t("error_dialog_close"))
        self.close_button.setObjectName("errorDialogCloseButton")
        self.close_button.clicked.connect(self.accept)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

    def copy_diagnostics(self) -> str:
        """Copy version, self-test result and the last log lines. No secrets."""
        try:
            text = diagnostics.build_diagnostics(self._config)
            QApplication.clipboard().setText(text)
        except Exception:  # noqa: BLE001 - copy must never raise
            self.status_label.setText(t("settings_diagnostics_failed"))
            return ""
        self.status_label.setText(t("settings_diagnostics_copied"))
        return text
