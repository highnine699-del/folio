"""Application entry point: build the context and show the right first screen."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

from app.automation.runner import AutomationRunner
from app.automation.scheduler import AutomationScheduler
from app.config import AppConfig, get_config
from app.db.session import Database, open_database
from app.logging_setup import setup_logging
from app.security.permissions import SYSTEM_ACTOR
from app.services.ai_settings_service import AiSettingsService
from app.services.archive_service import ArchiveService
from app.services.assistant_service import AssistantService
from app.services.audit_service import AuditService
from app.services.automation_service import AutomationService
from app.services.connector_service import ConnectorService
from app.services.ingest_service import IngestService
from app.services.job_service import JobService
from app.services.letter_service import LetterService
from app.services.reading_service import ReadingService
from app.services.review_service import ReviewService
from app.services.search_service import SearchService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService
from app.ui.main_window import MainWindow
from app.ui.screens.first_run import FirstRunWizard
from app.ui.screens.signin import SignInScreen
from app.ui.theme import ThemeManager
from app.workers.runner import JobRunner
from app.workers.tasks import BackgroundTasks
from app.workers.watcher import IncomingWatcher


@dataclass
class AppContext:
    config: AppConfig
    db: Database
    settings: SettingsService
    users: UserService
    jobs: JobService
    audit: AuditService
    ingest: IngestService
    reading: ReadingService
    archive: ArchiveService
    review: ReviewService
    search: SearchService
    letters: LetterService
    connectors: ConnectorService
    assistant: AssistantService
    ai_settings: AiSettingsService
    automations: AutomationService
    runner: JobRunner
    tasks: BackgroundTasks
    theme: ThemeManager
    watcher: IncomingWatcher | None = None
    automation_runner: AutomationRunner | None = None
    scheduler: AutomationScheduler | None = None

    def close(self) -> None:
        if self.scheduler is not None:
            self.scheduler.shutdown()
        if self.watcher is not None:
            self.watcher.stop()
        self.tasks.shutdown(wait=True)
        self.runner.shutdown(wait=True)
        self.db.close()


def build_context(data_root: Path | str | None = None) -> AppContext:
    """Create folders, migrate the database and wire the services."""
    config = get_config(data_root)
    config.ensure_dirs()
    setup_logging(config)
    db = open_database(config.db_path, migrate=True)
    factory = db.session_factory
    audit = AuditService(factory)
    settings = SettingsService(factory)
    users = UserService(factory, settings, audit)
    jobs = JobService(factory, audit)
    ingest = IngestService(factory, audit, jobs, config, settings=settings)
    reading = ReadingService(factory, config, settings, audit)
    archive = ArchiveService(factory, config, settings)
    review = ReviewService(factory, config, settings, audit, archive)
    search = SearchService(factory, config, settings, audit)
    letters = LetterService(factory, config, audit)
    connectors = ConnectorService(factory, config, settings, audit, ingest=ingest)
    assistant = AssistantService(factory, config, settings, audit)
    ai_settings = AiSettingsService(factory, settings, audit)
    automation_runner = AutomationRunner(
        factory,
        actor=SYSTEM_ACTOR,
        config=config,
        ingest=ingest,
        connector=connectors,
        letters=letters,
        settings=settings,
        audit=audit,
    )
    scheduler = AutomationScheduler(factory, automation_runner)
    connectors._set_dispatcher(scheduler)
    automations = AutomationService(
        factory,
        config,
        settings,
        audit,
        runner=automation_runner,
        scheduler=scheduler,
        ingest=ingest,
        connector=connectors,
        letters=letters,
    )
    runner = JobRunner(jobs)
    tasks = BackgroundTasks()
    theme = ThemeManager(settings, SYSTEM_ACTOR)
    context = AppContext(
        config=config,
        db=db,
        settings=settings,
        users=users,
        jobs=jobs,
        audit=audit,
        ingest=ingest,
        reading=reading,
        archive=archive,
        review=review,
        search=search,
        letters=letters,
        connectors=connectors,
        assistant=assistant,
        ai_settings=ai_settings,
        automations=automations,
        runner=runner,
        tasks=tasks,
        theme=theme,
        automation_runner=automation_runner,
        scheduler=scheduler,
    )
    # Flexible aliases for connector access.
    context.connector = connectors
    context.connections = connectors
    context.connection = connectors
    context.google = connectors
    context.email_assist = connectors
    context.email = connectors
    context.ask = assistant
    context.automation = automations
    context.automations = automations
    return context


def _open_main_window(context: AppContext, actor, windows: list) -> MainWindow:
    """Open the main window for the signed-in actor and start the folder watcher."""
    incoming_value = context.settings.get(actor, "incoming_folder")
    incoming = Path(incoming_value) if incoming_value else context.config.incoming_dir
    incoming.mkdir(parents=True, exist_ok=True)
    context.ingest.resume_unfinished_jobs(SYSTEM_ACTOR)
    watcher = IncomingWatcher(incoming, context.ingest, dispatcher=context.scheduler)
    watcher.start()
    context.watcher = watcher
    main_window = MainWindow(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=actor,
        scan_folder=str(incoming),
        watching=watcher.running,
        reading=context.reading,
        review=context.review,
        search=context.search,
        letters=context.letters,
        connectors=context.connectors,
        automations=context.automations,
        email_assist=context.email_assist,
        assistant=context.assistant,
        ai_settings=context.ai_settings,
        settings=context.settings,
    )
    windows.append(main_window)
    main_window.show()
    context.scheduler.start()
    return main_window


def _show_sign_in(context: AppContext, windows: list) -> SignInScreen:
    """Show the sign-in screen. A good sign-in opens the main window."""
    signin = SignInScreen(context.users)
    windows.append(signin)

    def _on_signed_in(actor) -> None:
        _open_main_window(context, actor, windows)
        if signin in windows:
            windows.remove(signin)
        signin.close()

    signin.signed_in.connect(_on_signed_in)
    return signin


def main(argv: list[str] | None = None) -> int:
    """Start Folio. Shows first-run setup when no user exists yet."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "selftest":
        from app.selftest import run_selftest

        return run_selftest(args[1:])
    if args and args[0] in ("rebuild-index", "rebuild_index"):
        from app.cli import run_rebuild_index

        return run_rebuild_index(args[1:])
    from PySide6.QtWidgets import QApplication

    app = QApplication(list(sys.argv if argv is None else argv))
    app.setApplicationName("Folio")
    app.setOrganizationName("Folio")

    context = build_context()
    context.theme.apply(app)

    windows: list = []
    if context.users.needs_setup():
        window = FirstRunWizard(
            context.config, context.users, context.settings, context.theme
        )

        def _on_setup_finished() -> None:
            window.close()
            signin = _show_sign_in(context, windows)
            signin.show()

        window.finished.connect(_on_setup_finished)
        windows.append(window)
        window.show()
    else:
        signin = _show_sign_in(context, windows)
        signin.show()

    try:
        return app.exec()
    finally:
        context.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
