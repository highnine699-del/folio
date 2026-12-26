"""Scan or Add Papers: drop files in, see live jobs, cancel a job.

The screen calls services only. Background runs go through the ``tasks``
callable passed in by the composition root, so the window stays usable.
"""

from __future__ import annotations

import logging
import queue
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app import tesseract as tesseract_lookup
from app.errors import FolioError
from app.ui.strings import t

logger = logging.getLogger("folio.ui")


class ReorganiseDialog(QDialog):
    """Show the proposed filing tree for a folder before importing it."""

    def __init__(self, plan: Any, *, can_file: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("reorganiseDialog")
        self.setWindowTitle(t("reorganise_title"))
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        hint = QLabel(t("reorganise_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        heading = QLabel(t("reorganise_preview_heading"))
        heading.setObjectName("subheading")
        layout.addWidget(heading)
        self.items_list = QListWidget()
        self.items_list.setObjectName("reorganisePreviewList")
        items = tuple(getattr(plan, "items", ()) or ())
        if not items:
            self.items_list.addItem(t("reorganise_empty"))
        for item in items:
            target = f"{item.target_folder}/{item.target_file_name}"
            self.items_list.addItem(t("reorganise_line", name=item.name, target=target))
        layout.addWidget(self.items_list, 1)
        self.permission_label = QLabel(t("reorganise_not_supervisor"))
        self.permission_label.setObjectName("errorText")
        self.permission_label.setWordWrap(True)
        self.permission_label.setVisible(not can_file)
        layout.addWidget(self.permission_label)
        buttons = QDialogButtonBox()
        self.file_button = buttons.addButton(
            t("reorganise_apply"), QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.file_button.setObjectName("reorganiseFileButton")
        self.file_button.setEnabled(can_file and bool(items))
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            t("reorganise_cancel")
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class ScanScreen(QWidget):
    back_requested = Signal()
    open_reading = Signal(int)
    open_review = Signal(int)

    def __init__(
        self,
        ingest: Any = None,
        tasks: Callable[..., Any] | None = None,
        actor: Any = None,
        scan_folder: str | None = None,
        watching: bool = False,
        settings: Any = None,
        parent: QWidget | None = None,
        *,
        reorganise: Any = None,
    ):
        super().__init__(parent)
        self.setObjectName("scanScreen")
        self.setAcceptDrops(True)
        self.ingest = ingest
        self.tasks = tasks
        self.actor = actor
        self.scan_folder = scan_folder
        self.watching = watching
        self.settings = settings
        self.reorganise = reorganise
        self._results: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._last_message_job_id: int | None = None
        self._jobs: list[Any] = []
        self._job_signature: list[tuple[Any, Any, Any]] = []
        self._reorganise_busy = False
        self.ready = ingest is not None and tasks is not None and actor is not None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(14)

        heading = QLabel(t("scan_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        self.hint_label = QLabel(t("scan_hint"))
        self.hint_label.setObjectName("mutedText")
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        folder_text = self.scan_folder or ""
        self.folder_label = QLabel(t("scan_folder_label", path=folder_text))
        self.folder_label.setWordWrap(True)
        layout.addWidget(self.folder_label)

        self.watch_label = QLabel(
            t("scan_watching") if watching else t("scan_not_watching")
        )
        self.watch_label.setObjectName("mutedText")
        self.watch_label.setWordWrap(True)
        layout.addWidget(self.watch_label)

        self.tesseract_label = QLabel("")
        self.tesseract_label.setObjectName("tesseractMissingLabel")
        self.tesseract_label.setWordWrap(True)
        layout.addWidget(self.tesseract_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.add_button = QPushButton(t("scan_add_files"))
        self.add_button.clicked.connect(self.choose_files)
        self.folder_button = QPushButton(t("scan_import_folder"))
        self.folder_button.clicked.connect(self.choose_folder)
        self.reorganise_button = QPushButton(t("reorganise_button"))
        self.reorganise_button.setObjectName("scanReorganiseButton")
        self.reorganise_button.clicked.connect(self.choose_reorganise_folder)
        self.cancel_button = QPushButton(t("scan_cancel_job"))
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_selected)
        self.see_pages_button = QPushButton(t("scan_see_pages"))
        self.see_pages_button.setObjectName("seePagesButton")
        self.see_pages_button.setEnabled(False)
        self.see_pages_button.clicked.connect(self.open_selected_pages)
        self.review_button = QPushButton(t("scan_review_document"))
        self.review_button.setObjectName("reviewButton")
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self.review_selected)
        self.back_button = QPushButton(t("scan_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        for button in (
            self.add_button,
            self.folder_button,
            self.reorganise_button,
            self.cancel_button,
            self.see_pages_button,
            self.review_button,
        ):
            buttons.addWidget(button)
        buttons.addStretch(1)
        buttons.addWidget(self.back_button)
        layout.addLayout(buttons)

        self.message_label = QLabel("")
        self.message_label.setObjectName("messageText")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        jobs_heading = QLabel(t("scan_jobs_heading"))
        jobs_heading.setObjectName("subheading")
        layout.addWidget(jobs_heading)

        self.jobs_list = QListWidget()
        self.jobs_list.setObjectName("jobList")
        self.jobs_list.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.jobs_list, 1)

        self.empty_label = QLabel(t("scan_jobs_empty"))
        self.empty_label.setObjectName("mutedText")
        layout.addWidget(self.empty_label)

        self.add_button.setEnabled(self.ready)
        self.folder_button.setEnabled(self.ready)
        self.reorganise_button.setEnabled(self.ready and self.reorganise is not None)
        self._selection_changed()

        self.refresh_tesseract_notice()

        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def refresh_tesseract_notice(self) -> None:
        """Show the download steps when Tesseract cannot be found."""
        configured = tesseract_lookup.configured_path(self.settings, self.actor)
        found = tesseract_lookup.find_tesseract(configured)
        self.tesseract_label.setText("" if found is not None else t("tesseract_missing_steps"))
        self.tesseract_label.setVisible(found is None)

    # -- drag and drop ---------------------------------------------------
    def dragEnterEvent(self, event) -> None:
        if self.ready and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self.ready and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        if not self.ready:
            event.ignore()
            return
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile()
        ]
        if paths:
            self.add_files(paths)
            event.acceptProposedAction()
        else:
            event.ignore()

    # -- actions ---------------------------------------------------------
    def choose_files(self) -> None:
        if not self.ready:
            return
        paths, _selected = QFileDialog.getOpenFileNames(
            self, t("scan_file_dialog_title"), "", t("scan_file_filter")
        )
        if paths:
            self.add_files(paths)

    def choose_folder(self) -> None:
        if not self.ready:
            return
        folder = QFileDialog.getExistingDirectory(self, t("scan_folder_dialog_title"))
        if folder:
            self.import_folder(folder)

    def add_files(self, paths: list[str]) -> None:
        if not self.ready:
            return
        self.message_label.setText(t("scan_importing"))
        for path in paths:
            self.tasks(self._import_one, path)

    def import_folder(self, folder: str) -> None:
        if not self.ready:
            return
        self.message_label.setText(t("scan_importing"))
        self.tasks(self._import_folder_worker, folder)

    def choose_reorganise_folder(self) -> None:
        if not self.ready or self.reorganise is None:
            return
        folder = QFileDialog.getExistingDirectory(self, t("reorganise_choose_title"))
        if folder:
            self.start_reorganise(folder)

    def _set_reorganise_busy(self, busy: bool) -> None:
        self._reorganise_busy = busy
        self.reorganise_button.setEnabled(
            not busy and self.ready and self.reorganise is not None
        )

    def start_reorganise(self, folder: str) -> bool:
        """Check the folder in the background, then show the proposed filing."""
        if not self.ready or self.reorganise is None or self._reorganise_busy:
            return False
        self._set_reorganise_busy(True)
        self.message_label.setText(t("scan_reorganise_previewing"))
        self.tasks(self._reorganise_preview_worker, folder)
        self.process_results()
        return True

    def _reorganise_preview_worker(self, folder: str) -> None:
        try:
            plan = self.reorganise.preview_folder(self.actor, folder)
        except FolioError as exc:
            self._results.put(("reorganise_error", exc.message))
        except Exception:  # pragma: no cover - defensive
            logger.exception("Folder reorganise preview task failed")
            self._results.put(("reorganise_error", t("error_job_failed")))
        else:
            self._results.put(("reorganise_plan", (folder, plan)))

    def _show_reorganise_dialog(self, folder: str, plan: Any) -> None:
        can_file = getattr(self.actor, "role", "") == "supervisor"
        dialog = ReorganiseDialog(plan, can_file=can_file, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self._set_reorganise_busy(False)
            return
        self.message_label.setText(t("scan_reorganise_filing"))
        self.tasks(self._reorganise_worker, folder)
        self.process_results()

    def _reorganise_worker(self, folder: str) -> None:
        try:
            results = self.reorganise.file_folder(self.actor, folder)
            filed = sum(1 for item in results if item.archive_path)
            first_message = next(
                (item.message for item in results if item.message and not item.archive_path),
                None,
            )
            self._results.put(("reorganise", (filed, first_message)))
        except FolioError as exc:
            self._results.put(("error", exc.message))
        except Exception:  # pragma: no cover - defensive
            logger.exception("Folder reorganise task failed")
            self._results.put(("error", t("error_job_failed")))

    def _import_one(self, path: str) -> None:
        try:
            job = self.ingest.import_file(self.actor, str(path))
            self._results.put(("job", job))
        except FolioError as exc:
            self._results.put(("error", exc.message))
        except Exception:  # pragma: no cover - defensive
            logger.exception("Import task failed")
            self._results.put(("error", t("error_job_failed")))

    def _import_folder_worker(self, folder: str) -> None:
        try:
            jobs = self.ingest.import_folder(self.actor, str(folder))
            self._results.put(("jobs", jobs))
        except FolioError as exc:
            self._results.put(("error", exc.message))
        except Exception:  # pragma: no cover - defensive
            logger.exception("Folder import task failed")
            self._results.put(("error", t("error_job_failed")))

    def cancel_selected(self) -> None:
        if not self.ready:
            return
        item = self.jobs_list.currentItem()
        if item is None:
            return
        job_id = item.data(Qt.ItemDataRole.UserRole)
        if job_id is None:
            return
        try:
            self.ingest.cancel_job(self.actor, int(job_id))
        except FolioError as exc:
            self.message_label.setText(exc.message)
        self.refresh_jobs()

    # -- refresh and polling ---------------------------------------------
    def _tick(self) -> None:
        self.process_results()
        self.refresh_jobs()

    def process_results(self) -> None:
        while True:
            try:
                kind, payload = self._results.get_nowait()
            except queue.Empty:
                break
            if kind == "error":
                self.message_label.setText(str(payload))
                self._set_reorganise_busy(False)
            elif kind == "reorganise_plan":
                folder, plan = payload
                self._show_reorganise_dialog(folder, plan)
            elif kind == "reorganise_error":
                self.message_label.setText(str(payload))
                self._set_reorganise_busy(False)
            elif kind == "job":
                if payload.message:
                    self.message_label.setText(payload.message)
                    self._last_message_job_id = payload.id
                self.refresh_jobs()
            elif kind == "jobs":
                self.refresh_jobs()
            elif kind == "reorganise":
                filed, first_message = payload
                self._set_reorganise_busy(False)
                message = t("reorganise_done", count=filed)
                if first_message:
                    message = f"{message} {first_message}"
                self.message_label.setText(message)
                self.refresh_jobs()

    def refresh_jobs(self) -> list[Any]:
        if not (self.ingest is not None and self.actor is not None):
            return []
        try:
            jobs = self.ingest.list_jobs(self.actor, limit=50)
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return []
        selected_id = self._selected_job_id()
        signature = [(job.id, job.status, job.message) for job in jobs]
        if signature != self._job_signature:
            self._job_signature = signature
            self.jobs_list.blockSignals(True)
            try:
                self.jobs_list.clear()
                for job in jobs:
                    name = Path(job.source_ref).name if job.source_ref else ""
                    status = t(f"job_status_{job.status}")
                    line = f"{name} \u2014 {status}"
                    if job.message:
                        line += f"\n{job.message}"
                    item = QListWidgetItem(line)
                    item.setData(Qt.ItemDataRole.UserRole, job.id)
                    self.jobs_list.addItem(item)
                if selected_id is not None:
                    self._select_job_id(selected_id)
            finally:
                self.jobs_list.blockSignals(False)
        self._jobs = jobs
        self.empty_label.setVisible(not jobs)
        if jobs and jobs[0].id != self._last_message_job_id:
            self._last_message_job_id = jobs[0].id
            self.message_label.setText(jobs[0].message or "")
        self._selection_changed()
        return jobs

    def _selected_job_id(self) -> Any:
        item = self.jobs_list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _select_job_id(self, job_id: Any) -> bool:
        for row in range(self.jobs_list.count()):
            item = self.jobs_list.item(row)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == job_id:
                self.jobs_list.setCurrentRow(row)
                return True
        return False

    def _selected_job(self) -> Any:
        item = self.jobs_list.currentItem()
        if item is None:
            return None
        job_id = item.data(Qt.ItemDataRole.UserRole)
        for job in self._jobs:
            if job.id == job_id:
                return job
        return None

    def _can_open_document(self) -> bool:
        job = self._selected_job()
        return bool(
            self.ready
            and job is not None
            and job.document_id is not None
            and job.duplicate_of_document_id is None
            and job.status == "done"
        )

    def open_selected_pages(self) -> None:
        job = self._selected_job()
        if job is None or not self._can_open_document():
            return
        self.open_reading.emit(int(job.document_id))

    def review_selected(self) -> None:
        job = self._selected_job()
        if job is None or not self._can_open_document():
            return
        self.open_review.emit(int(job.document_id))

    def _selection_changed(self) -> None:
        job = self._selected_job()
        if job is None or not self.ready:
            tip = t("scan_tip_select_job") if self.ready else t("scan_not_ready")
            cancel_enabled = False
            cancel_tip = tip
            open_enabled = False
            open_tip = tip
        else:
            status = str(getattr(job, "status", "") or "")
            if status in ("pending", "running"):
                cancel_enabled = True
                cancel_tip = t("scan_tip_cancel_ok")
            elif status == "done":
                cancel_enabled = False
                cancel_tip = t("scan_tip_cancel_finished")
            else:
                cancel_enabled = False
                cancel_tip = t("scan_tip_cancel_ended")
            open_enabled = self._can_open_document()
            if open_enabled:
                open_tip = t("scan_tip_pages_ok")
            elif job.duplicate_of_document_id is not None:
                open_tip = t("scan_tip_duplicate")
            elif status in ("pending", "running"):
                open_tip = t("scan_tip_wait")
            elif status == "failed":
                open_tip = t("scan_tip_job_failed")
            elif status == "cancelled":
                open_tip = t("scan_tip_job_cancelled")
            else:
                open_tip = t("scan_tip_no_document")
        self.cancel_button.setEnabled(cancel_enabled)
        self.cancel_button.setToolTip(cancel_tip)
        self.see_pages_button.setEnabled(open_enabled)
        self.review_button.setEnabled(open_enabled)
        if open_enabled:
            self.see_pages_button.setToolTip(t("scan_tip_pages_ok"))
            self.review_button.setToolTip(t("scan_tip_review_ok"))
        else:
            self.see_pages_button.setToolTip(open_tip)
            self.review_button.setToolTip(open_tip)
