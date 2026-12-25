"""Home screen: at most four big buttons plus a small recent-activity list."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.ui.strings import t

HOME_SECTIONS: tuple[tuple[str, str], ...] = (
    ("scan", "home_scan"),
    ("find", "home_find"),
    ("letters", "home_letters"),
    ("ask", "home_ask"),
)


class HomeScreen(QWidget):
    navigate = Signal(str)
    sign_out = Signal()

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
        self.recent_list = QLabel("")
        self.recent_list.setObjectName("mutedText")
        self.recent_list.setWordWrap(True)
        self.recent_list.setVisible(False)
        layout.addWidget(self.recent_list)

        # Small links for connections and automations. These are not one of
        # the four big home buttons.
        links = QHBoxLayout()
        self.connectors_button = QPushButton(t("home_connectors_link"))
        self.connectors_button.setObjectName("linkButton")
        self.connectors_button.clicked.connect(lambda: self.navigate.emit("connectors"))
        links.addWidget(self.connectors_button)
        self.automations_button = QPushButton(t("home_automations_link"))
        self.automations_button.setObjectName("linkButton")
        self.automations_button.clicked.connect(lambda: self.navigate.emit("automations"))
        links.addWidget(self.automations_button)
        self.settings_button = QPushButton(t("home_settings_link"))
        self.settings_button.setObjectName("linkButton")
        self.settings_button.clicked.connect(lambda: self.navigate.emit("settings"))
        links.addWidget(self.settings_button)
        links.addStretch(1)
        self.sign_out_button = QPushButton(t("home_sign_out"))
        self.sign_out_button.setObjectName("signOutButton")
        self.sign_out_button.clicked.connect(self.sign_out.emit)
        links.addWidget(self.sign_out_button)
        layout.addLayout(links)
        layout.addStretch(1)

        if self.buttons:
            self.buttons["scan"].setFocus()

    def set_recent(self, lines: list[str]) -> None:
        """Show a few short recent-activity lines, or the empty note."""
        text = "\n".join(line for line in lines if line)
        self.recent_list.setText(text)
        self.recent_list.setVisible(bool(text))
        self.recent_empty.setVisible(not text)
