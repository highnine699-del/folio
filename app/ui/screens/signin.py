"""Sign-in screen: name and PIN, with the lockout from UserService."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.strings import t


class SignInScreen(QWidget):
    signed_in = Signal(object)

    def __init__(
        self, users: Any = None, parent: QWidget | None = None, *, locked: bool = False
    ):
        super().__init__(parent)
        self.setObjectName("signInScreen")
        self.setWindowTitle(t("signin_window_title"))
        self.resize(560, 360)
        self.users = users
        self.locked = locked

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(16)

        heading = QLabel(t("signin_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        hint = QLabel(t("signin_locked_hint" if locked else "signin_hint"))
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        form = QFormLayout()
        form.setSpacing(10)

        self.name_input = QLineEdit()
        self.name_input.setObjectName("signInNameInput")
        self.name_input.setAccessibleName(t("signin_name"))
        form.addRow(t("signin_name"), self.name_input)

        self.pin_input = QLineEdit()
        self.pin_input.setObjectName("signInPinInput")
        self.pin_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin_input.setMaxLength(8)
        self.pin_input.setAccessibleName(t("signin_pin"))
        form.addRow(t("signin_pin"), self.pin_input)

        layout.addLayout(form)
        layout.addStretch(1)

        self.sign_in_button = QPushButton(t("signin_button"))
        self.sign_in_button.setObjectName("signInButton")
        self.sign_in_button.setDefault(True)
        self.sign_in_button.clicked.connect(self.submit)
        layout.addWidget(self.sign_in_button, alignment=Qt.AlignmentFlag.AlignRight)

        self.name_input.returnPressed.connect(self.pin_input.setFocus)
        self.pin_input.returnPressed.connect(self.submit)
        self.name_input.setFocus()

    def show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.setVisible(False)

    def submit(self) -> None:
        if self.users is None:
            return
        name = self.name_input.text()
        pin = self.pin_input.text()
        try:
            actor = self.users.sign_in(name, pin)
        except FolioError as exc:
            self.pin_input.clear()
            self.show_error(exc.message)
            self.pin_input.setFocus()
            return
        self.clear_error()
        self.pin_input.clear()
        self.signed_in.emit(actor)
