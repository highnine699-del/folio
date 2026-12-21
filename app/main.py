"""Application entry point: build the context and show the right first screen."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

from app.config import AppConfig, get_config
from app.db.session import Database, open_database
from app.logging_setup import setup_logging
from app.security.permissions import SYSTEM_ACTOR
from app.services.audit_service import AuditService
from app.services.ingest_service import IngestService
from app.services.job_service import JobService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService
from app.ui.main_window import MainWindow
from app.ui.screens.first_run import FirstRunWizard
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
    runner: JobRunner
    tasks: BackgroundTasks
    theme: ThemeManager
    watcher: IncomingWatcher | None = None

    def close(self) -> None:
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
    ingest = IngestService(factory, audit, jobs, config)
    runner = JobRunner(jobs)
    tasks = BackgroundTasks()
    theme = ThemeManager(settings, SYSTEM_ACTOR)
    return AppContext(
        config=config,
        db=db,
        settings=settings,
        users=users,
        jobs=jobs,
        audit=audit,
        ingest=ingest,
        runner=runner,
        tasks=tasks,
        theme=theme,
    )


def _open_main_window(context: AppContext, windows: list) -> MainWindow:
    """Open the main window with the local session actor and the folder watcher."""
    actor = context.users.start_local_session()
    incoming_value = context.settings.get(actor, "incoming_folder")
    incoming = Path(incoming_value) if incoming_value else context.config.incoming_dir
    incoming.mkdir(parents=True, exist_ok=True)
    context.ingest.resume_unfinished_jobs(SYSTEM_ACTOR)
    watcher = IncomingWatcher(incoming, context.ingest)
    watcher.start()
    context.watcher = watcher
    main_window = MainWindow(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=actor,
        scan_folder=str(incoming),
        watching=watcher.running,
    )
    windows.append(main_window)
    main_window.show()
    return main_window


def main(argv: list[str] | None = None) -> int:
    """Start Folio. Shows first-run setup when no user exists yet."""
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
    else:
        window = _open_main_window(context, windows)
    windows.append(window)
    window.show()

    def _on_setup_finished() -> None:
        _open_main_window(context, windows)
        window.close()

    if isinstance(window, FirstRunWizard):
        window.finished.connect(_on_setup_finished)

    try:
        return app.exec()
    finally:
        context.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
