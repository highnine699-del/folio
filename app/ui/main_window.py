"""Main window: home screen, Scan or Add Papers, Pages and text, placeholders."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMainWindow, QMessageBox, QStackedWidget, QWidget

from app.ui.screens.assistant import AssistantScreen
from app.ui.screens.automations import AutomationsScreen
from app.ui.screens.connectors import ConnectorsScreen
from app.ui.screens.email_assist import EmailAssistScreen
from app.ui.screens.find import FindScreen
from app.ui.screens.home import HomeScreen
from app.ui.screens.letters import LettersScreen
from app.ui.screens.placeholders import PlaceholderScreen
from app.ui.screens.reading import ReadingScreen
from app.ui.screens.review import ReviewScreen
from app.ui.screens.scan import ScanScreen
from app.ui.screens.settings import SettingsScreen
from app.ui.screens.viewer import DocumentViewerScreen
from app.ui.strings import t

PLACEHOLDER_TITLES: dict[str, str] = {}


class MainWindow(QMainWindow):
    sign_out_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        ingest: Any = None,
        tasks: Callable[..., Any] | None = None,
        actor: Any = None,
        scan_folder: str | None = None,
        watching: bool = False,
        reading: Any = None,
        review: Any = None,
        search: Any = None,
        letters: Any = None,
        connectors: Any = None,
        automations: Any = None,
        email_assist: Any = None,
        assistant: Any = None,
        ai_settings: Any = None,
        settings: Any = None,
        retention: Any = None,
        backup: Any = None,
        split: Any = None,
        reorganise: Any = None,
        users: Any = None,
        theme: Any = None,
        config: Any = None,
    ):
        super().__init__(parent)
        self._config = config
        self.setWindowTitle(t("app_title"))
        self.resize(1024, 720)
        self._ingest_service = ingest
        self._tasks = tasks
        self._reading_service = reading
        self._review_service = review
        self._split_service = split
        self._search_service = search
        self._letters_service = letters
        self._connectors_service = connectors
        self._automations_service = automations
        self._email_assist_service = email_assist or connectors
        self._assistant_service = assistant
        self._ai_settings_service = ai_settings
        self._settings_service = settings
        self._retention_service = retention
        self._backup_service = backup
        self._users_service = users
        self._theme = theme
        self._actor = actor
        self._reading_screen: ReadingScreen | None = None
        self._review_screen: ReviewScreen | None = None
        self._viewer_screen: DocumentViewerScreen | None = None

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.home = HomeScreen()
        self.stack.addWidget(self.home)
        self.home.navigate.connect(self.open_section)
        self.home.sign_out.connect(self.sign_out_requested.emit)

        self.scan = ScanScreen(
            ingest=ingest,
            tasks=tasks,
            actor=actor,
            scan_folder=scan_folder,
            watching=watching,
            settings=settings,
            reorganise=reorganise,
        )
        self.scan.back_requested.connect(self.go_home)
        self.scan.open_reading.connect(self.open_reading)
        self.scan.open_review.connect(self.open_review)
        self.stack.addWidget(self.scan)

        self.find = FindScreen(search=search, actor=actor)
        self.find.back_requested.connect(self.go_home)
        self.find.open_document.connect(self.open_viewer)
        self.find.open_review.connect(self.open_review)
        self.stack.addWidget(self.find)

        self.letters = LettersScreen(letters=letters, actor=actor, tasks=tasks)
        self.letters.back_requested.connect(self.go_home)
        self.stack.addWidget(self.letters)

        self.connectors = ConnectorsScreen(
            connectors=connectors, actor=actor, tasks=tasks
        )
        if hasattr(self.connectors, "back_requested"):
            self.connectors.back_requested.connect(self.go_home)
        self.connectors.open_email_assist.connect(self.open_email_assist)
        self.stack.addWidget(self.connectors)

        self.email_assist = EmailAssistScreen(
            email_assist=self._email_assist_service, actor=actor, tasks=tasks
        )
        self.email_assist.back_requested.connect(
            lambda: self.open_section("connectors")
        )
        self.stack.addWidget(self.email_assist)

        self.assistant = AssistantScreen(
            assistant=assistant, actor=actor, search=search, tasks=tasks
        )
        self.assistant.back_requested.connect(self.go_home)
        self.assistant.open_document.connect(self.open_viewer)
        self.assistant.open_review.connect(self.open_review)
        self.stack.addWidget(self.assistant)

        self.automations = AutomationsScreen(
            automations=automations, actor=actor, tasks=tasks
        )
        if hasattr(self.automations, "back_requested"):
            self.automations.back_requested.connect(self.go_home)
        self.stack.addWidget(self.automations)

        self.settings = SettingsScreen(
            ai_settings=ai_settings,
            actor=actor,
            settings=settings,
            theme=theme,
            users=users,
            config=config,
            backup=backup,
            tasks=tasks,
        )
        self.settings.back_requested.connect(self.go_home)
        self.stack.addWidget(self.settings)

        self.placeholders: dict[str, PlaceholderScreen] = {}
        for key, title_key in PLACEHOLDER_TITLES.items():
            screen = PlaceholderScreen(title_key)
            screen.back_requested.connect(self.go_home)
            self.placeholders[key] = screen
            self.stack.addWidget(screen)

    def is_busy(self) -> bool:
        """True while any screen has a background task in progress."""
        for index in range(self.stack.count()):
            screen = self.stack.widget(index)
            if getattr(screen, "_busy", False):
                return True
            if getattr(screen, "_reorganise_busy", False):
                return True
        return False

    def show_wait_message(self) -> None:
        """Tell the user to wait until the running task ends."""
        self.statusBar().showMessage(t("please_wait_task"))

    def closeEvent(self, event) -> None:
        if self.is_busy():
            self.show_wait_message()
            QMessageBox.information(self, t("app_title"), t("please_wait_close"))
            event.ignore()
            return
        super().closeEvent(event)

    def open_section(self, key: str) -> None:
        if key == "scan":
            self.stack.setCurrentWidget(self.scan)
            self.scan.refresh_jobs()
            self.scan.refresh_tesseract_notice()
            self.scan.add_button.setFocus()
            return
        if key == "find":
            self.stack.setCurrentWidget(self.find)
            self.find.refresh()
            return
        if key == "letters":
            self.stack.setCurrentWidget(self.letters)
            self.letters.refresh()
            return
        if key == "connectors":
            self.stack.setCurrentWidget(self.connectors)
            self.connectors.refresh()
            return
        if key == "email_assist":
            self.open_email_assist()
            return
        if key == "ask":
            self.stack.setCurrentWidget(self.assistant)
            self.assistant.refresh()
            return
        if key == "automations":
            self.stack.setCurrentWidget(self.automations)
            self.automations.refresh()
            return
        if key == "settings":
            self.stack.setCurrentWidget(self.settings)
            self.settings.refresh()
            return
        screen = self.placeholders.get(key)
        if screen is None:
            return
        self.stack.setCurrentWidget(screen)
        screen.back_button.setFocus()

    def open_email_assist(self) -> None:
        self.stack.setCurrentWidget(self.email_assist)
        self.email_assist.refresh()

    def open_reading(self, document_id: int) -> None:
        if self._reading_service is None or self._actor is None:
            return
        if self._reading_screen is not None:
            self.stack.removeWidget(self._reading_screen)
            self._reading_screen.deleteLater()
        screen = ReadingScreen(self._reading_service, self._actor, document_id)
        screen.back_requested.connect(lambda: self.open_section("scan"))
        self._reading_screen = screen
        self.stack.addWidget(screen)
        self.stack.setCurrentWidget(screen)
        screen.back_button.setFocus()

    def open_review(self, document_id: int) -> None:
        if self._review_service is None or self._actor is None:
            return
        if self._review_screen is not None:
            self.stack.removeWidget(self._review_screen)
            self._review_screen.deleteLater()
        screen = ReviewScreen(
            self._review_service,
            self._actor,
            document_id,
            split=self._split_service,
            tasks=self._tasks,
        )
        screen.back_requested.connect(lambda: self.open_section("scan"))
        self._review_screen = screen
        self.stack.addWidget(screen)
        self.stack.setCurrentWidget(screen)
        screen.back_button.setFocus()

    def open_viewer(self, document_id: int, page_no: int = 1) -> None:
        if self._search_service is None or self._actor is None:
            return
        if self._viewer_screen is not None:
            self.stack.removeWidget(self._viewer_screen)
            self._viewer_screen.deleteLater()
        screen = DocumentViewerScreen(
            self._search_service,
            self._actor,
            document_id,
            page_no,
            retention=self._retention_service,
            tasks=self._tasks,
        )
        screen.back_requested.connect(lambda: self.open_section("find"))
        self._viewer_screen = screen
        self.stack.addWidget(screen)
        self.stack.setCurrentWidget(screen)
        screen.back_button.setFocus()

    def go_home(self) -> None:
        self._refresh_recent()
        self.stack.setCurrentWidget(self.home)
        self.home.buttons["scan"].setFocus()

    def _refresh_recent(self) -> None:
        """Show a few short lines of recent job activity on the home screen."""
        if self._ingest_service is None or self._actor is None:
            return
        try:
            jobs = self._ingest_service.list_jobs(self._actor, limit=3)
        except Exception:  # noqa: BLE001 - the home screen must still open
            return
        lines: list[str] = []
        for job in jobs:
            name = str(getattr(job, "source_ref", "") or "")
            name = name.replace("\\", "/").rsplit("/", 1)[-1]
            status = t(f"job_status_{getattr(job, 'status', '')}")
            lines.append(t("home_recent_item", name=name, status=status))
        self.home.set_recent(lines)

    def current_screen(self) -> QWidget:
        return self.stack.currentWidget()
