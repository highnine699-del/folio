"""Application entry point: build the context and show the right first screen."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app import __version__, strings
from app.automation.runner import AutomationRunner, recover_interrupted_runs
from app.automation.scheduler import AutomationScheduler
from app.config import AppConfig, get_config
from app.db.session import Database, open_database
from app.errors import FolioError
from app.logging_setup import setup_logging
from app.recovery import cleanup_orphan_archive_files, cleanup_part_files
from app.security.permissions import SYSTEM_ACTOR
from app.services.ai_settings_service import AiSettingsService
from app.services.archive_service import ArchiveService
from app.services.assistant_service import AssistantService
from app.services.audit_service import AuditService
from app.services.automation_service import AutomationService
from app.services.backup_service import BackupService
from app.services.connector_service import ConnectorService
from app.services.ingest_service import IngestService
from app.services.job_service import JobService
from app.services.letter_service import LetterService
from app.services.reading_service import ReadingService
from app.services.reorganise_service import ReorganiseService
from app.services.retention_service import RetentionService
from app.services.review_service import ReviewService
from app.services.search_service import SearchService
from app.services.settings_service import SettingsService
from app.services.split_service import SplitService
from app.services.user_service import UserService
from app.timing import install_slow_call_logging
from app.workers.runner import JobRunner

if TYPE_CHECKING:  # pragma: no cover - type hints only, no Qt import at module load
    from app.ui.idle import IdleLocker
    from app.ui.main_window import MainWindow
    from app.ui.screens.signin import SignInScreen
    from app.ui.theme import ThemeManager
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
    retention: RetentionService
    backup: BackupService
    split: SplitService
    reorganise: ReorganiseService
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
    try:
        recover_interrupted_runs(factory)
    except Exception as exc:  # noqa: BLE001 - recovery must never block startup
        logging.getLogger("folio.main").debug("Recovery skipped: %s", type(exc).__name__)
    removed_parts = cleanup_part_files(config)
    if removed_parts:
        logging.getLogger("folio.main").info(
            "Removed %s unfinished temporary files", removed_parts
        )
    audit = AuditService(factory)
    settings = SettingsService(factory)
    try:
        archive_roots = [config.archive_dir]
        try:
            archive_value = settings.get(SYSTEM_ACTOR, "archive_root")
        except FolioError:
            archive_value = ""
        if archive_value:
            archive_roots.append(Path(archive_value).expanduser())
        removed_orphans = cleanup_orphan_archive_files(factory, archive_roots)
        if removed_orphans:
            logging.getLogger("folio.main").info(
                "Removed %s archive files with no database row", removed_orphans
            )
    except Exception as exc:  # noqa: BLE001 - cleanup must never block startup
        logging.getLogger("folio.main").debug(
            "Archive cleanup skipped: %s", type(exc).__name__
        )
    users = UserService(factory, settings, audit)
    jobs = JobService(factory, audit)
    ingest = IngestService(factory, audit, jobs, config, settings=settings)
    reading = ReadingService(factory, config, settings, audit)
    archive = ArchiveService(factory, config, settings)
    review = ReviewService(factory, config, settings, audit, archive)
    retention = RetentionService(factory, config, settings, audit)
    backup = BackupService(factory, config, settings, audit)
    split = SplitService(factory, config, settings, audit)
    reorganise = ReorganiseService(config, settings, ingest, archive, audit)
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
    from app.ui.theme import ThemeManager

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
        retention=retention,
        backup=backup,
        split=split,
        reorganise=reorganise,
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
    # Log every service call slower than one second (method name only).
    install_slow_call_logging(
        [
            settings,
            users,
            jobs,
            audit,
            ingest,
            reading,
            archive,
            review,
            retention,
            backup,
            split,
            reorganise,
            search,
            letters,
            connectors,
            assistant,
            ai_settings,
            automations,
        ]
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


def _lock_minutes(context: AppContext, actor) -> int:
    try:
        return int(context.settings.get_int(actor, "lock_after_minutes"))
    except (FolioError, ValueError, TypeError):
        return 15


def _open_main_window(
    context: AppContext, actor, windows: list, idle: IdleLocker | None = None
) -> MainWindow:
    """Open the main window for the signed-in actor and start the folder watcher."""
    from app.ui.main_window import MainWindow

    incoming_value = context.settings.get(actor, "incoming_folder")
    incoming = Path(incoming_value) if incoming_value else context.config.incoming_dir
    incoming.mkdir(parents=True, exist_ok=True)
    context.ingest.resume_unfinished_jobs(SYSTEM_ACTOR)
    if context.watcher is not None:
        try:
            context.watcher.stop()
        except Exception as exc:  # noqa: BLE001 - a new session must still open
            logging.getLogger("folio.main").debug("Watcher stop failed: %s", type(exc).__name__)
        context.watcher = None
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
        split=context.split,
        search=context.search,
        letters=context.letters,
        connectors=context.connectors,
        automations=context.automations,
        email_assist=context.email_assist,
        assistant=context.assistant,
        ai_settings=context.ai_settings,
        settings=context.settings,
        retention=context.retention,
        backup=context.backup,
        reorganise=context.reorganise,
        users=context.users,
        theme=context.theme,
        config=context.config,
    )
    main_window.sign_out_requested.connect(
        lambda: _leave_session(
            context, actor, windows, main_window, idle, locked=False
        )
    )
    windows.append(main_window)
    main_window.show()
    context.scheduler.start()
    main_window._refresh_recent()
    if idle is not None:
        idle.start(_lock_minutes(context, actor))
    return main_window


def _leave_session(
    context: AppContext,
    actor,
    windows: list,
    main_window: MainWindow,
    idle: IdleLocker | None,
    *,
    locked: bool,
) -> bool:
    """Close the main window, stop the watcher and show the sign-in screen.

    Returns False without changing anything while a background task is still
    running. The caller asks the user to wait and tries again after it ends.
    """
    if main_window.is_busy():
        main_window.show_wait_message()
        return False
    if idle is not None:
        idle.stop()
    if not locked and actor is not None:
        try:
            context.users.sign_out(actor)
        except FolioError:
            pass
    if context.watcher is not None:
        try:
            context.watcher.stop()
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("folio.main").debug("Watcher stop failed: %s", type(exc).__name__)
        context.watcher = None
    signin = _show_sign_in(context, windows, idle, locked=locked)
    signin.show()
    if main_window in windows:
        windows.remove(main_window)
    main_window.close()
    return True


def _show_sign_in(
    context: AppContext,
    windows: list,
    idle: IdleLocker | None = None,
    *,
    locked: bool = False,
) -> SignInScreen:
    """Show the sign-in screen. A good sign-in opens the main window."""
    from app.ui.screens.signin import SignInScreen

    signin = SignInScreen(context.users, locked=locked)
    windows.append(signin)

    def _on_signed_in(actor) -> None:
        _open_main_window(context, actor, windows, idle)
        if signin in windows:
            windows.remove(signin)
        signin.close()

    signin.signed_in.connect(_on_signed_in)
    return signin


def install_excepthook(config: AppConfig | None = None) -> None:
    """Log unexpected errors and show one dialog with a Copy Diagnostics button."""

    def _hook(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logging.getLogger("folio.main").error(
            "Unhandled error: %s", exc_type.__name__, exc_info=(exc_type, exc, tb)
        )
        try:
            from PySide6.QtWidgets import QApplication

            if QApplication.instance() is not None:
                from app.ui.error_dialog import ErrorDialog

                dialog = ErrorDialog(strings.t("error_unexpected"), config)
                dialog.exec()
        except Exception as box_exc:  # noqa: BLE001 - never loop on a broken box
            logging.getLogger("folio.main").debug(
                "Could not show the error box: %s", type(box_exc).__name__
            )

    sys.excepthook = _hook


def main(argv: list[str] | None = None) -> int:
    """Start Folio. Shows first-run setup when no user exists yet."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("--version", "-V", "version"):
        print(f"Folio {__version__}")
        return 0
    if args and args[0] == "selftest":
        from app.selftest import run_selftest

        return run_selftest(args[1:])
    if args and args[0] in ("rebuild-index", "rebuild_index"):
        from app.cli import run_rebuild_index

        return run_rebuild_index(args[1:])
    if args and args[0] == "backup":
        from app.cli import run_backup

        return run_backup(args[1:])
    if args and args[0] in ("restore", "restore-backup"):
        from app.cli import run_restore

        return run_restore(args[1:])
    from PySide6.QtWidgets import QApplication

    from app.ui.idle import IdleLocker
    from app.ui.main_window import MainWindow
    from app.ui.screens.first_run import FirstRunWizard

    app = QApplication(list(sys.argv if argv is None else argv))
    app.setApplicationName("Folio")
    app.setOrganizationName("Folio")

    context = build_context()
    install_excepthook(context.config)
    context.theme.apply(app)

    windows: list = []
    idle = IdleLocker()

    from PySide6.QtCore import QTimer

    def _on_idle() -> None:
        for widget in tuple(windows):
            if isinstance(widget, MainWindow):
                if widget.is_busy():
                    widget.show_wait_message()
                    QTimer.singleShot(300, _on_idle)
                    return
                if not _leave_session(
                    context,
                    getattr(widget, "_actor", None),
                    windows,
                    widget,
                    idle,
                    locked=True,
                ):
                    QTimer.singleShot(300, _on_idle)
                break

    idle.locked.connect(_on_idle)
    if context.users.needs_setup():
        window = FirstRunWizard(
            context.config, context.users, context.settings, context.theme
        )

        def _on_setup_finished() -> None:
            signin = _show_sign_in(context, windows, idle)
            signin.show()
            window.close()

        window.finished.connect(_on_setup_finished)
        windows.append(window)
        window.show()
    else:
        signin = _show_sign_in(context, windows, idle)
        signin.show()

    try:
        return app.exec()
    finally:
        context.close()


def __getattr__(name: str):
    """Lazy UI names so importing app.main for the CLI never loads Qt."""
    if name in ("MainWindow", "ThemeManager", "IdleLocker", "SignInScreen", "FirstRunWizard"):
        if name == "MainWindow":
            from app.ui.main_window import MainWindow as value
        elif name == "ThemeManager":
            from app.ui.theme import ThemeManager as value
        elif name == "IdleLocker":
            from app.ui.idle import IdleLocker as value
        elif name == "SignInScreen":
            from app.ui.screens.signin import SignInScreen as value
        else:
            from app.ui.screens.first_run import FirstRunWizard as value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
