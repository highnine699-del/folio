"""Main window: home screen, the Scan or Add Papers screen and placeholders."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QMainWindow, QStackedWidget, QWidget

from app.ui.screens.home import HomeScreen
from app.ui.screens.placeholders import PlaceholderScreen
from app.ui.screens.scan import ScanScreen
from app.ui.strings import t

PLACEHOLDER_TITLES: dict[str, str] = {
    "find": "placeholder_find_title",
    "letters": "placeholder_letters_title",
    "ask": "placeholder_ask_title",
}


class MainWindow(QMainWindow):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        ingest: Any = None,
        tasks: Callable[..., Any] | None = None,
        actor: Any = None,
        scan_folder: str | None = None,
        watching: bool = False,
    ):
        super().__init__(parent)
        self.setWindowTitle(t("app_title"))
        self.resize(1024, 720)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.home = HomeScreen()
        self.stack.addWidget(self.home)
        self.home.navigate.connect(self.open_section)

        self.scan = ScanScreen(
            ingest=ingest,
            tasks=tasks,
            actor=actor,
            scan_folder=scan_folder,
            watching=watching,
        )
        self.scan.back_requested.connect(self.go_home)
        self.stack.addWidget(self.scan)

        self.placeholders: dict[str, PlaceholderScreen] = {}
        for key, title_key in PLACEHOLDER_TITLES.items():
            screen = PlaceholderScreen(title_key)
            screen.back_requested.connect(self.go_home)
            self.placeholders[key] = screen
            self.stack.addWidget(screen)

    def open_section(self, key: str) -> None:
        if key == "scan":
            self.stack.setCurrentWidget(self.scan)
            self.scan.refresh_jobs()
            self.scan.add_button.setFocus()
            return
        screen = self.placeholders.get(key)
        if screen is None:
            return
        self.stack.setCurrentWidget(screen)
        screen.back_button.setFocus()

    def go_home(self) -> None:
        self.stack.setCurrentWidget(self.home)
        self.home.buttons["scan"].setFocus()

    def current_screen(self) -> QWidget:
        return self.stack.currentWidget()
