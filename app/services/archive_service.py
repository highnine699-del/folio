"""ArchiveService: copy the searchable PDF into the folder tree (spec section 7).

Department / Year / Document Type / Department_DocType_YYYYMMDD_ShortDescription.pdf

Never overwrites: name clashes get _2, _3, and so on. The stored original is
re-verified first, the searchable PDF is rebuilt from the chosen page texts,
and the archive record, provenance row and audit row are written in one
transaction. A pending-intent journal record is written before the archive
copy and cleared after the commit. A failure halfway leaves no archive row;
the copy is moved to the recycle folder, never deleted.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import (
    AuditLog,
    Document,
    DocumentFile,
    DocumentSourceRange,
    Page,
    PageOcrResult,
    ProvenanceLog,
    SourceFile,
    utcnow,
)
from app.errors import FolioError, NotFoundError, ValidationError
from app.pipeline import ocr, receive, suggest
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.search_index import set_page_text
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.archive")

REVIEW_STATUSES = ("SUGGESTED", "AWAITING_REVIEW")


@dataclass(frozen=True)
class ArchiveResult:
    document_id: int
    folder_path: str  # relative to the archive root, e.g. Accounts/2026/Receipt
    file_name: str
    archive_path: str  # relative to the archive root, posix
    sha256: str


class ArchiveService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: AppConfig,
        settings: SettingsService,
    ):
        self._session_factory = session_factory
        self._config = config
        self._settings = settings

    def _archive_root(self) -> Path:
        try:
            value = self._settings.get(SYSTEM_ACTOR, "archive_root")
        except FolioError:
            value = ""
        return Path(value).expanduser() if value else self._config.archive_dir

    @authorize("approve_document")
    def archive(
        self,
        actor: ActorContext,
        document_id: int,
        *,
        progress: Callable[[int, int], None] | None = None,
    ) -> ArchiveResult:
        """Approve and copy one document into the archive folder tree."""
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            status = document.status
            title = document.title or ""
            doc_type = document.doc_type or ""
            department = document.department or ""
            doc_date = document.doc_date or ""
            doc_range = (
                session.query(DocumentSourceRange)
                .filter(DocumentSourceRange.document_id == document_id)
                .order_by(DocumentSourceRange.id)
                .first()
            )
            source = (
                session.get(SourceFile, doc_range.source_file_id)
                if doc_range is not None
                else None
            )
            if source is None:
                raise ValidationError(strings.t("error_not_reviewable"))
            source_id = source.id
            source_sha = source.sha256
            original_rel = source.original_path
            pages = [
                (page.id, page.page_no, page.selected_ocr)
                for page in session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            ]
            page_files = (
                session.query(DocumentFile)
                .filter(DocumentFile.document_id == document_id)
                .filter(DocumentFile.page_id.is_not(None))
                .all()
            )
            # Variants and hash recorded when the searchable PDF was built.
            read_row = (
                session.query(ProvenanceLog)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "read")
                .order_by(ProvenanceLog.id.desc())
                .first()
            )
            recorded_variants: list[tuple[int, str]] = []
            recorded_sha = ""
            recorded_rel = ""
            if read_row is not None and read_row.detail_json:
                try:
                    read_detail = json.loads(read_row.detail_json)
                except (ValueError, TypeError):
                    read_detail = {}
                if isinstance(read_detail, dict):
                    for item in read_detail.get("page_inputs") or []:
                        if not isinstance(item, dict):
                            continue
                        try:
                            page_no = int(item.get("page_no") or 0)
                        except (TypeError, ValueError):
                            page_no = 0
                        recorded_variants.append(
                            (page_no, str(item.get("selected_ocr") or ""))
                        )
                    recorded_sha = str(
                        read_detail.get("searchable_pdf_sha256") or ""
                    )
                    recorded_rel = str(read_detail.get("searchable_pdf") or "")
        if status in ("APPROVED", "ARCHIVED"):
            raise ValidationError(strings.t("error_review_finished"))
        if status not in REVIEW_STATUSES:
            raise ValidationError(strings.t("error_not_reviewable"))

        # 1. Re-verify the stored original before anything is archived.
        stored_original = self._config.data_root / original_rel
        if not receive.verify_original(stored_original, source_sha):
            raise ValidationError(strings.t("error_original_changed"))

        normalized = suggest.build_suggestion(
            title=title,
            doc_type=doc_type,
            department=department,
            doc_date=doc_date,
            confidence=0,
            source="review",
        )

        # 2. Rebuild the searchable PDF from the chosen OCR variant of each page.
        file_paths = {
            (row.page_id, row.file_role): row.file_path
            for row in page_files
            if row.page_id is not None
        }
        selected_images: list[Path] = []
        page_inputs: list[dict[str, object]] = []
        for page_id, page_no, selected in pages:
            variant = selected if selected in ("original", "enhanced") else "original"
            role = "page_render" if variant == "original" else "page_enhanced"
            rel = file_paths.get((page_id, role))
            if not rel:
                raise ValidationError(strings.t("error_not_reviewable"))
            image_path = self._config.data_root / rel
            if not image_path.is_file():
                raise ValidationError(strings.t("error_review_not_ready"))
            # A page whose selected variant was never read has no text: refuse.
            with self._session_factory() as session:
                ocr_row = (
                    session.query(PageOcrResult)
                    .filter(PageOcrResult.page_id == page_id)
                    .filter(PageOcrResult.variant == variant)
                    .first()
                )
            if ocr_row is None or not (ocr_row.text or "").strip():
                raise ValidationError(strings.t("reading_no_text"))
            selected_images.append(image_path)
            page_inputs.append(
                {"page_no": page_no, "selected_ocr": variant, "file": rel}
            )
        if not selected_images:
            raise ValidationError(strings.t("error_not_reviewable"))
        language = "eng"
        try:
            language = self._settings.get(SYSTEM_ACTOR, "ocr_language") or "eng"
        except FolioError:
            language = "eng"
        total_pages = len(selected_images)
        searchable_rel_path = (
            self._config.derivatives_dir / source_sha / "searchable.pdf"
        )
        candidate = self._config.data_root / recorded_rel if recorded_rel else None
        if candidate is not None and candidate.is_file():
            searchable_rel_path = candidate
        current_variants = [
            (int(item["page_no"]), str(item["selected_ocr"])) for item in page_inputs
        ]
        searchable_sha = ""
        reused = False
        if (
            recorded_variants == current_variants
            and recorded_sha
            and searchable_rel_path.is_file()
        ):
            try:
                if receive.sha256_file(searchable_rel_path) == recorded_sha:
                    reused = True
                    searchable_sha = recorded_sha
            except OSError:
                reused = False
        if reused:
            if progress is not None:
                progress(1, total_pages)
                progress(total_pages, total_pages)
        else:
            if progress is None:
                ocr.make_searchable_pdf(
                    selected_images, language, searchable_rel_path
                )
            else:
                ocr.make_searchable_pdf(
                    selected_images,
                    language,
                    searchable_rel_path,
                    progress=progress,
                )
            searchable_sha = receive.sha256_file(searchable_rel_path)
        searchable_rel = searchable_rel_path.relative_to(self._config.data_root).as_posix()

        # 3. Copy the PDF into Department/Year/Document Type, never overwriting.
        archive_root = self._archive_root()
        folder_path = normalized.folder_path
        target_dir = archive_root / folder_path
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("Could not create archive folder: %s", exc)
            raise FolioError(
                strings.t("error_archive_failed"), retryable=True, detail=str(exc)
            ) from exc
        stem = normalized.file_name.removesuffix(".pdf")
        archive_file, file_name, journal_record = self._copy_exclusive(
            searchable_rel_path.read_bytes(), target_dir, stem, folder_path
        )
        archive_path_rel = f"{folder_path}/{file_name}"
        result = ArchiveResult(
            document_id=document_id,
            folder_path=folder_path,
            file_name=file_name,
            archive_path=archive_path_rel,
            sha256=searchable_sha,
        )

        # 4. One transaction: archive record, searchable PDF row, provenance, audit.
        try:
            self._write_records(
                document_id=document_id,
                actor=actor,
                result=result,
                normalized=normalized,
                source_id=source_id,
                source_sha=source_sha,
                searchable_rel=searchable_rel,
                searchable_sha=searchable_sha,
                language=language,
                page_inputs=page_inputs,
            )
        except (SQLAlchemyError, OSError, FolioError, ValidationError) as exc:
            self._quarantine_archive_copy(archive_file)
            self._clear_journal(journal_record)
            logger.warning(
                "Archive record failed; moved archive copy to recycle: %s",
                type(exc).__name__,
            )
            if isinstance(exc, FolioError) and not isinstance(exc, ValidationError):
                raise
            raise FolioError(strings.t("error_archive_failed"), retryable=True) from exc
        # The database commit succeeded: the pending-intent record is no longer needed.
        self._clear_journal(journal_record)
        return result

    def _journal_path(self) -> Path:
        return self._config.journal_dir / f"archive-{uuid.uuid4().hex}.json"

    def _write_journal(
        self, record: Path, target: Path, archive_path: str
    ) -> None:
        """Write a pending-intent record that names one exact target file."""
        record.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(
            {
                "target": str(target.resolve()),
                "archive_path": archive_path,
            },
            sort_keys=True,
        ).encode("utf-8")
        temp = record.with_name(record.name + ".part")
        with open(temp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, record)

    def _clear_journal(self, record: Path) -> None:
        try:
            record.unlink(missing_ok=True)
        except OSError as exc:  # pragma: no cover - best effort
            logger.debug("Could not clear archive journal record: %s", exc)

    def _quarantine_archive_copy(self, path: Path) -> None:
        """Move a just-copied archive file to recycle; never delete it."""
        try:
            if not path.is_file():
                return
            orphans = self._config.recycle_dir / "orphans"
            orphans.mkdir(parents=True, exist_ok=True)
            target = orphans / f"{path.stem}-{uuid.uuid4().hex[:8]}{path.suffix}"
            shutil.move(str(path), str(target))
        except OSError as exc:  # pragma: no cover - best effort
            logger.warning("Could not move archive copy to recycle: %s", exc)

    def _copy_exclusive(
        self,
        data: bytes,
        directory: Path,
        stem: str,
        folder_path: str,
    ) -> tuple[Path, str, Path]:
        """Write data to a new file, adding _2, _3 on clashes. Never overwrites.

        A journal record holding the exact target path is written before the
        copy so a crash between copy and commit can be resolved at startup.
        """
        record = self._journal_path()
        for index in range(1, 10000):
            name = f"{stem}.pdf" if index == 1 else f"{stem}_{index}.pdf"
            candidate = directory / name
            if candidate.exists():
                continue
            try:
                self._write_journal(record, candidate, f"{folder_path}/{name}")
                with open(candidate, "xb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                return candidate, name, record
            except FileExistsError:
                continue
            except OSError as exc:
                self._quarantine_archive_copy(candidate)
                self._clear_journal(record)
                logger.warning("Could not write archive file: %s", type(exc).__name__)
                raise FolioError(
                    strings.t("error_archive_failed"), retryable=True, detail=str(exc)
                ) from exc
        self._clear_journal(record)
        raise FolioError(strings.t("error_archive_failed"), retryable=True)

    def _write_records(
        self,
        *,
        document_id: int,
        actor: ActorContext,
        result: ArchiveResult,
        normalized: suggest.Suggestion,
        source_id: int,
        source_sha: str,
        searchable_rel: str,
        searchable_sha: str,
        language: str,
        page_inputs: list[dict[str, object]],
    ) -> None:
        now = utcnow()
        with self._session_factory.begin() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            if document.status not in REVIEW_STATUSES:
                raise ValidationError(strings.t("error_not_reviewable"))
            row = (
                session.query(DocumentFile)
                .filter(DocumentFile.document_id == document_id)
                .filter(DocumentFile.file_role == "searchable_pdf")
                .filter(DocumentFile.page_id.is_(None))
                .first()
            )
            if row is not None:
                row.file_path = searchable_rel
                row.sha256 = searchable_sha
                row.parent_source_file_id = source_id
            else:
                session.add(
                    DocumentFile(
                        document_id=document_id,
                        page_id=None,
                        file_role="searchable_pdf",
                        file_path=searchable_rel,
                        sha256=searchable_sha,
                        parent_source_file_id=source_id,
                        created_at=now,
                    )
                )
            document.title = normalized.title
            document.doc_type = normalized.doc_type
            document.department = normalized.department
            document.doc_date = normalized.doc_date
            document.folder_path = result.folder_path
            document.status = "ARCHIVED"
            document.confirmed_by = actor.user_id
            document.confirmed_at = now
            detail = {
                "archive_path": result.archive_path,
                "file_name": result.file_name,
                "folder_path": result.folder_path,
                "sha256": result.sha256,
                "approved_by": actor.name,
                "source_sha256": source_sha,
                "ocr_language": language,
                "searchable_pdf": searchable_rel,
                "page_inputs": page_inputs,
            }
            session.add(
                ProvenanceLog(
                    document_id=document_id,
                    stage="archived",
                    detail_json=json.dumps(detail, sort_keys=True),
                    at=now,
                )
            )
            session.add(
                AuditLog(
                    user_id=actor.user_id if actor.role != "system" else None,
                    event_class="change",
                    action="approve_document",
                    target=result.archive_path,
                    at=now,
                )
            )
            # Index the chosen OCR text of each page for search (same transaction).
            page_rows = (
                session.query(Page.id, Page.selected_ocr)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            )
            for page_id, selected in page_rows:
                variant = selected if selected in ("original", "enhanced") else "original"
                ocr_row = (
                    session.query(PageOcrResult.text)
                    .filter(PageOcrResult.page_id == page_id)
                    .filter(PageOcrResult.variant == variant)
                    .first()
                )
                set_page_text(
                    session, page_id, ocr_row[0] if ocr_row is not None else ""
                )
