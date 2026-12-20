"""Home screen: at most four big buttons plus a small recent-activity list."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.ui.strings import t

HOME_SECTIONS: tuple[tuple[str, str], ...] = (
    ("scan", "home_scan"),
    ("find", "home_find"),
    ("letters", "home_letters"),
    ("ask", "home_ask"),
)


class HomeScreen(QWidget):
    navigate = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("homeScreen")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(20)

        heading = QLabel(t("home_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        grid = QGridLayout()
        grid.setSpacing(18)
        self.buttons: dict[str, QPushButton] = {}
        for index, (key, text_key) in enumerate(HOME_SECTIONS):
            button = QPushButton(t(text_key))
            button.setObjectName("homeButton")
            button.setProperty("section", key)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, k=key: self.navigate.emit(k))
            grid.addWidget(button, index // 2, index % 2)
            self.buttons[key] = button
        layout.addLayout(grid)

        recent_heading = QLabel(t("home_recent_heading"))
        recent_heading.setObjectName("subheading")
        layout.addWidget(recent_heading)
        self.recent_empty = QLabel(t("home_recent_empty"))
        self.recent_empty.setObjectName("mutedText")
        self.recent_empty.setWordWrap(True)
        layout.addWidget(self.recent_empty)
        layout.addStretch(1)

        if self.buttons:
            self.buttons["scan"].setFocus()
