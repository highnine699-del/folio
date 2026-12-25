"""Reorganise a messy folder (Phase 10).

The chosen folder is only read, never changed. Folio proposes where each
supported file will be filed using the rule suggestions, shows the preview,
and then imports each file (one job per file) and files it into the archive.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from app import strings
from app.config import AppConfig
from app.errors import FolioError, PermissionDenied, ValidationError
from app.pipeline import receive, suggest
from app.security.permissions import ActorContext, authorize
from app.services.archive_service import ArchiveService
from app.services.audit_service import AuditService
from app.services.ingest_service import IngestService
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.reorganise")


@dataclass(frozen=True)
class ReorganiseItem:
    name: str
    path: str
    target_folder: str
    target_file_name: str
    title: str
    doc_type: str
    department: str
    doc_date: str


@dataclass(frozen=True)
class ReorganisePlan:
    folder: str
    items: tuple[ReorganiseItem, ...]


@dataclass(frozen=True)
class ReorganiseResult:
    name: str
    job_id: int | None
    document_id: int | None
    archive_path: str | None
    message: str | None = None


class ReorganiseService:
    def __init__(
        self,
        config: AppConfig,
        settings: SettingsService,
        ingest: IngestService,
        archive: ArchiveService,
        audit: AuditService | None = None,
    ) -> None:
        self._config = config
        self._settings = settings
        self._ingest = ingest
        self._archive = archive
        self._audit = audit

    def _supported_files(self, folder: Path) -> list[Path]:
        if not folder.exists() or not folder.is_dir():
            raise ValidationError(strings.t("error_folder_missing"))
        files: list[Path] = []
        for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            if entry.name.startswith((".", "~$")):
                continue
            if not receive.is_supported(entry):
                continue
            files.append(entry)
        return files

    @authorize("reorganise_folder")
    def preview_folder(self, actor: ActorContext, folder_path: str) -> ReorganisePlan:
        """Read a folder without changing it and propose a target for each file."""
        folder = Path(folder_path)
        items: list[ReorganiseItem] = []
        for entry in self._supported_files(folder):
            stem_text = entry.stem.replace("_", " ").replace("-", " ")
            suggestion = suggest.suggest_from_text(stem_text, self._config)
            items.append(
                ReorganiseItem(
                    name=entry.name,
                    path=str(entry),
                    target_folder=suggestion.folder_path,
                    target_file_name=suggestion.file_name,
                    title=suggestion.title,
                    doc_type=suggestion.doc_type,
                    department=suggestion.department,
                    doc_date=suggestion.doc_date,
                )
            )
        return ReorganisePlan(folder=str(folder), items=tuple(items))

    @authorize("approve_document")
    def file_folder(self, actor: ActorContext, folder_path: str) -> list[ReorganiseResult]:
        """Import each supported file (one job per file) and file it in the archive."""
        if getattr(actor, "role", "") != "supervisor":
            raise PermissionDenied(strings.t("reorganise_not_supervisor"))
        folder = Path(folder_path)
        files = self._supported_files(folder)
        results: list[ReorganiseResult] = []
        for entry in files:
            job = None
            try:
                job = self._ingest.import_file(actor, str(entry), source="reorganise")
            except FolioError as exc:
                results.append(
                    ReorganiseResult(
                        name=entry.name,
                        job_id=None,
                        document_id=None,
                        archive_path=None,
                        message=exc.message,
                    )
                )
                continue
            document_id = getattr(job, "document_id", None)
            if job.status != "done" or document_id is None:
                results.append(
                    ReorganiseResult(
                        name=entry.name,
                        job_id=job.id,
                        document_id=document_id,
                        archive_path=None,
                        message=job.message or strings.t("error_job_failed"),
                    )
                )
                continue
            if job.duplicate_of_document_id is not None:
                results.append(
                    ReorganiseResult(
                        name=entry.name,
                        job_id=job.id,
                        document_id=document_id,
                        archive_path=None,
                        message=job.message,
                    )
                )
                continue
            try:
                archive_result = self._archive.archive(actor, int(document_id))
            except FolioError as exc:
                results.append(
                    ReorganiseResult(
                        name=entry.name,
                        job_id=job.id,
                        document_id=document_id,
                        archive_path=None,
                        message=exc.message,
                    )
                )
                continue
            results.append(
                ReorganiseResult(
                    name=entry.name,
                    job_id=job.id,
                    document_id=int(document_id),
                    archive_path=archive_result.archive_path,
                    message=job.message,
                )
            )
        return results

