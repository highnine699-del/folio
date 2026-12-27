"""Intake: import files, copy to originals, hash, detect duplicates, record.

Pipeline stages for one job, in order:
  copy   validate the file kind, copy to a temporary .part file, verify the
         copy's hash against the source
  hash   look for the SHA-256 in source_files; duplicates stop here
  probe  read the page count (PyMuPDF for PDF, Pillow for images)
  record one transaction: source_files, provisional document, range, pages,
         job_documents, provenance row; then move the verified copy into
         originals, make it read-only and finish the job

A failed or cancelled import records no source_files, documents, pages,
ranges or provenance rows. The source file is never changed or deleted.
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.ai.providers import create_provider, provider_from_settings
from app.config import AppConfig
from app.db.models import (
    Document,
    DocumentFile,
    DocumentSourceRange,
    IngestJob,
    JobDocument,
    JobEvent,
    Page,
    PageOcrResult,
    ProvenanceLog,
    SourceFile,
    utcnow,
)
from app.errors import FolioError, NotFoundError, ValidationError
from app.pipeline import enhance, ocr, probe, receive, render, suggest
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.audit_service import AuditService
from app.services.job_service import JobInfo, JobService
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.ingest")


class IngestService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        audit: AuditService,
        jobs: JobService,
        config: AppConfig,
        settings: SettingsService | None = None,
    ):
        self._session_factory = session_factory
        self._audit = audit
        self._jobs = jobs
        self._config = config
        self._settings = settings

    # -- public contract (specification 16.6) ----------------------------
    @authorize("import_documents")
    def import_file(
        self, actor: ActorContext, source_path: str, *, source: str = "import"
    ) -> JobInfo:
        """Import one file and return the job. Argument errors raise ValidationError."""
        path = Path(source_path)
        if not path.exists() or not path.is_file():
            raise ValidationError(strings.t("error_file_missing"))
        if not receive.is_supported(path):
            raise ValidationError(strings.t("error_unsupported_file"))
        job = self._jobs.create_job(actor, source, str(path))
        return self._process_job(job.id, path, actor)

    @authorize("import_documents")
    def import_folder(self, actor: ActorContext, folder_path: str) -> list[JobInfo]:
        """Import every supported file in a folder (not recursive)."""
        folder = Path(folder_path)
        if not folder.exists() or not folder.is_dir():
            raise ValidationError(strings.t("error_folder_missing"))
        results: list[JobInfo] = []
        for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file() or entry.name.startswith(".") or not receive.is_supported(entry):
                continue
            results.append(self.import_file(actor, str(entry), source="folder"))
        return results

    @authorize("view_jobs")
    def get_job(self, actor: ActorContext, job_id: int) -> JobInfo:
        return self._job_info(job_id)

    @authorize("view_jobs")
    def list_jobs(self, actor: ActorContext, limit: int = 50) -> list[JobInfo]:
        """Newest jobs first, with the duplicate or failure message for each."""
        with self._session_factory() as session:
            ids = [
                row.id
                for row in session.query(IngestJob.id)
                .order_by(IngestJob.id.desc())
                .limit(max(1, int(limit)))
                .all()
            ]
        return [self._job_info(job_id) for job_id in ids]

    @authorize("cancel_import_job")
    def cancel_job(self, actor: ActorContext, job_id: int) -> None:
        """Cancel a job. Nothing already stored is deleted."""
        self._jobs.cancel_job(actor, job_id)

    @authorize("resume_unfinished_jobs")
    def resume_unfinished_jobs(self, actor: ActorContext) -> list[JobInfo]:
        """Find jobs left unfinished and resume each from its last good stage."""
        results: list[JobInfo] = []
        for job in self._jobs.list_unfinished(actor):
            results.append(self._resume_job(job, actor))
        return results

    @authorize("verify_original")
    def verify_source_file(self, actor: ActorContext, source_file_id: int) -> bool:
        """Re-verify a stored original against its recorded SHA-256.

        Review (Phase 3) and export (Phase 4) call this again before they act.
        """
        with self._session_factory() as session:
            source = session.get(SourceFile, source_file_id)
            if source is None:
                raise NotFoundError(strings.t("error_not_found"))
            stored_path = self._config.data_root / source.original_path
            sha256 = source.sha256
        if not receive.verify_original(stored_path, sha256):
            return False
        with self._session_factory.begin() as session:
            source = session.get(SourceFile, source_file_id)
            if source is not None:
                source.last_verified_at = utcnow()
        return True

    # -- internal pipeline ------------------------------------------------
    def _is_cancelled(self, job_id: int) -> bool:
        with self._session_factory() as session:
            job = session.get(IngestJob, job_id)
            return job is None or job.status == "cancelled"

    def _fail(self, job_id: int, stage: str, message: str, *, retryable: bool) -> JobInfo:
        self._jobs.record_event(
            SYSTEM_ACTOR,
            job_id,
            stage,
            "failed",
            retryable=retryable,
            error_message=message,
            job_status="failed",
        )
        return self._job_info(job_id)

    def _process_job(self, job_id: int, path: Path, actor: ActorContext) -> JobInfo:
        if self._is_cancelled(job_id):
            return self._job_info(job_id)

        kind = receive.file_kind(path)
        if kind is None:
            return self._fail(job_id, "copy", strings.t("error_unsupported_file"), retryable=False)

        originals_dir = self._config.originals_dir
        originals_dir.mkdir(parents=True, exist_ok=True)
        temp_path = originals_dir / f".incoming-{job_id}-{uuid.uuid4().hex}.part"

        # Stage: copy and verify against the source.
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "copy")
        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        try:
            sha256 = receive.copy_and_hash(path, temp_path)
        except FolioError as exc:
            receive.safe_unlink(temp_path)
            return self._fail(job_id, "copy", exc.message, retryable=exc.retryable)
        except OSError as exc:
            logger.warning("Copy failed for job %s: %s", job_id, exc)
            receive.safe_unlink(temp_path)
            return self._fail(
                job_id, "copy", strings.t("error_copy_failed"), retryable=True
            )
        if self._is_cancelled(job_id):
            receive.safe_unlink(temp_path)
            return self._job_info(job_id)
        self._jobs.record_event(SYSTEM_ACTOR, job_id, "copy", "done")

        # Stage: hash lookup and duplicate detection.
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "hash")
        if self._is_cancelled(job_id):
            receive.safe_unlink(temp_path)
            return self._job_info(job_id)
        with self._session_factory() as session:
            existing = session.query(SourceFile).filter(SourceFile.sha256 == sha256).first()
            existing_id = existing.id if existing is not None else None
            existing_page_count = existing.page_count if existing is not None else 0
            existing_path = existing.original_path if existing is not None else ""

        if existing_id is not None and self._job_has_document(job_id):
            # Resuming an import that was already recorded before a crash.
            receive.safe_unlink(temp_path)
            if not receive.verify_original(self._config.data_root / existing_path, sha256):
                return self._fail(
                    job_id, "hash", strings.t("error_copy_mismatch"), retryable=True
                )
            self._jobs.record_event(SYSTEM_ACTOR, job_id, "hash", "done")
            self._jobs.record_event(SYSTEM_ACTOR, job_id, "record", "done", job_status="done")
            return self._job_info(job_id)

        if existing_id is not None:
            receive.safe_unlink(temp_path)
            return self._record_duplicate(
                job_id,
                path,
                actor,
                existing_id,
                existing_page_count,
                sha256,
            )

        final_path = originals_dir / f"{sha256}{path.suffix.lower()}"
        try:
            receive.finalize_copy(temp_path, final_path)
        except OSError as exc:
            logger.warning("Could not store original for job %s: %s", job_id, exc)
            receive.safe_unlink(temp_path)
            return self._fail(
                job_id, "hash", strings.t("error_copy_failed"), retryable=True
            )
        self._jobs.record_event(SYSTEM_ACTOR, job_id, "hash", "done")

        # Stage: probe page count.
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "probe")
        if self._is_cancelled(job_id):
            receive.safe_unlink(final_path)
            return self._job_info(job_id)
        try:
            page_count = probe.probe_page_count(final_path, kind)
        except FolioError as exc:
            receive.safe_unlink(final_path)
            return self._fail(job_id, "probe", exc.message, retryable=exc.retryable)
        self._jobs.record_event(SYSTEM_ACTOR, job_id, "probe", "done")

        # Stage: record everything in one transaction.
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "record")
        if self._is_cancelled(job_id):
            receive.safe_unlink(final_path)
            return self._job_info(job_id)

        now = utcnow()
        relative_path = final_path.relative_to(self._config.data_root).as_posix()
        detail = {
            "job_id": job_id,
            "sha256": sha256,
            "page_count": page_count,
            "source_name": path.name,
            "kind": kind,
            "copy_verified": True,
        }
        try:
            with self._session_factory.begin() as session:
                source = SourceFile(
                    sha256=sha256,
                    original_path=relative_path,
                    page_count=page_count,
                    imported_at=now,
                    last_verified_at=now,
                )
                session.add(source)
                session.flush()
                document = Document(status="RECEIVED", created_at=now)
                session.add(document)
                session.flush()
                session.add(
                    DocumentSourceRange(
                        document_id=document.id,
                        source_file_id=source.id,
                        start_page=1,
                        end_page=page_count,
                    )
                )
                for page_no in range(1, page_count + 1):
                    session.add(
                        Page(
                            document_id=document.id,
                            page_no=page_no,
                            source_file_id=source.id,
                            source_page_no=page_no,
                        )
                    )
                session.add(JobDocument(job_id=job_id, document_id=document.id))
                session.add(
                    ProvenanceLog(
                        document_id=document.id,
                        stage="received",
                        detail_json=json.dumps(detail, sort_keys=True),
                        at=now,
                    )
                )
                job = session.get(IngestJob, job_id)
                if job is not None:
                    job.source_file_id = source.id
        except SQLAlchemyError as exc:
            logger.warning("Could not record import for job %s: %s", job_id, exc)
            receive.safe_unlink(final_path)
            return self._fail(
                job_id, "record", strings.t("error_job_failed"), retryable=True
            )

        self._jobs.record_event(SYSTEM_ACTOR, job_id, "record", "done")
        self._audit.record(actor, "change", "import_document", path.name)
        return self._run_clean_and_read(job_id, document.id, actor)

    def _record_duplicate(
        self,
        job_id: int,
        path: Path,
        actor: ActorContext,
        existing_source_id: int,
        page_count: int,
        sha256: str,
    ) -> JobInfo:
        now = utcnow()
        existing_document_id = self._first_document_for_source(existing_source_id)
        detail = {
            "job_id": job_id,
            "sha256": sha256,
            "existing_document_id": existing_document_id,
            "existing_source_file_id": existing_source_id,
            "source_name": path.name,
        }
        with self._session_factory.begin() as session:
            document = Document(status="DUPLICATE", created_at=now)
            session.add(document)
            session.flush()
            document_id = document.id
            session.add(
                DocumentSourceRange(
                    document_id=document_id,
                    source_file_id=existing_source_id,
                    start_page=1,
                    end_page=page_count,
                )
            )
            for page_no in range(1, page_count + 1):
                session.add(
                    Page(
                        document_id=document_id,
                        page_no=page_no,
                        source_file_id=existing_source_id,
                        source_page_no=page_no,
                    )
                )
            session.add(JobDocument(job_id=job_id, document_id=document_id))
            session.add(
                ProvenanceLog(
                    document_id=document_id,
                    stage="duplicate",
                    detail_json=json.dumps(detail, sort_keys=True),
                    at=now,
                )
            )
            job = session.get(IngestJob, job_id)
            if job is not None:
                job.source_file_id = existing_source_id
        self._jobs.record_event(SYSTEM_ACTOR, job_id, "hash", "duplicate")
        self._jobs.record_event(SYSTEM_ACTOR, job_id, "record", "done", job_status="done")
        self._audit.record(actor, "change", "import_document", path.name)
        return self._job_info(job_id)

    def _resume_job(self, job: JobInfo, actor: ActorContext) -> JobInfo:
        if job.status == "cancelled":
            return self._job_info(job.id)
        ref = job.source_ref or ""
        path = Path(ref)
        if not ref or not path.exists() or not path.is_file():
            return self._fail(
                job.id, "resume", strings.t("error_source_missing"), retryable=False
            )
        document_id: int | None = None
        doc_status: str | None = None
        source_id = 0
        sha256 = ""
        stored_path = self._config.data_root / "missing"
        with self._session_factory() as session:
            link = (
                session.query(JobDocument)
                .filter(JobDocument.job_id == job.id)
                .order_by(JobDocument.document_id)
                .first()
            )
            if link is not None:
                document_id = link.document_id
                document = session.get(Document, document_id)
                doc_status = document.status if document is not None else None
                source = None
                if job.source_file_id is not None:
                    source = session.get(SourceFile, job.source_file_id)
                if source is None:
                    doc_range = (
                        session.query(DocumentSourceRange)
                        .filter(DocumentSourceRange.document_id == document_id)
                        .first()
                    )
                    if doc_range is not None:
                        source = session.get(SourceFile, doc_range.source_file_id)
                if source is not None:
                    sha256 = source.sha256
                    stored_path = self._config.data_root / source.original_path
                    source_id = source.id
        if document_id is not None:
            if source_id == 0 or not receive.verify_original(stored_path, sha256):
                return self._fail(
                    job.id, "resume", strings.t("error_copy_mismatch"), retryable=True
                )
            with self._session_factory.begin() as session:
                source = session.get(SourceFile, source_id)
                if source is not None:
                    source.last_verified_at = utcnow()
                db_job = session.get(IngestJob, job.id)
                if db_job is not None:
                    db_job.source_file_id = source_id
            if doc_status in ("RECEIVED", "HASHED", "ENHANCED"):
                return self._run_clean_and_read(job.id, document_id, actor)
            if doc_status == "READ" and (
                not self._reading_complete(document_id)
                or not self._suggestions_complete(document_id)
            ):
                return self._run_clean_and_read(job.id, document_id, actor)
            self._jobs.record_event(SYSTEM_ACTOR, job.id, "resume", "done", job_status="done")
            return self._job_info(job.id)
        return self._process_job(job.id, path, actor)

    # -- clean and read stages (Phase 2) ---------------------------------
    def _run_clean_and_read(
        self, job_id: int, document_id: int, actor: ActorContext
    ) -> JobInfo:
        result = self._run_enhance(job_id, document_id)
        if result is not None:
            return result
        result = self._run_read(job_id, document_id)
        if result is not None:
            return result
        result = self._run_suggest(job_id, document_id)
        if result is not None:
            return result
        return self._job_info(job_id)

    def _run_enhance(self, job_id: int, document_id: int) -> JobInfo | None:
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "enhance")
        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        try:
            return self._enhance_work(job_id, document_id)
        except FolioError as exc:
            return self._fail(job_id, "enhance", exc.message, retryable=exc.retryable)
        except (OSError, SQLAlchemyError) as exc:
            logger.warning("Enhance failed for job %s: %s", job_id, exc)
            return self._fail(
                job_id, "enhance", strings.t("error_job_failed"), retryable=True
            )

    def _enhance_work(self, job_id: int, document_id: int) -> JobInfo | None:
        with self._session_factory() as session:
            doc_range = (
                session.query(DocumentSourceRange)
                .filter(DocumentSourceRange.document_id == document_id)
                .order_by(DocumentSourceRange.id)
                .first()
            )
            if doc_range is None:
                raise FolioError(strings.t("error_job_failed"), retryable=True)
            source = session.get(SourceFile, doc_range.source_file_id)
            if source is None:
                raise FolioError(strings.t("error_job_failed"), retryable=True)
            pages = [
                (page.id, page.page_no, page.source_page_no)
                for page in session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            ]
            source_sha = source.sha256
            original_rel = source.original_path
            source_id = source.id

        stored_path = self._config.data_root / original_rel
        kind = receive.file_kind(original_rel)
        if kind is None or not receive.verify_original(stored_path, source_sha):
            return self._fail(
                job_id, "enhance", strings.t("error_copy_mismatch"), retryable=True
            )

        derivative_dir = self._config.derivatives_dir / source_sha
        derivative_dir.mkdir(parents=True, exist_ok=True)
        rendered: list[dict[str, object]] = []
        for page_id, page_no, source_page_no in pages:
            if self._is_cancelled(job_id):
                return self._job_info(job_id)
            render_target = derivative_dir / render.page_image_name(page_no, "original")
            render_file = self._verified_document_file(document_id, page_id, "page_render")
            if render_file is None:
                render.render_page(stored_path, kind, source_page_no, render_target)
                render_sha = receive.sha256_file(render_target)
                render_file_id = self._upsert_document_file(
                    document_id,
                    page_id,
                    "page_render",
                    render_target,
                    render_sha,
                    parent_source_file_id=source_id,
                )
            else:
                render_file_id, render_sha, _path = render_file

            enhanced_target = derivative_dir / render.page_image_name(page_no, "enhanced")
            enhanced_file = self._verified_document_file(
                document_id, page_id, "page_enhanced"
            )
            if enhanced_file is None:
                enhance.enhance_page(render_target, enhanced_target)
                enhanced_sha = receive.sha256_file(enhanced_target)
                self._upsert_document_file(
                    document_id,
                    page_id,
                    "page_enhanced",
                    enhanced_target,
                    enhanced_sha,
                    parent_document_file_id=render_file_id,
                )
            else:
                enhanced_sha = enhanced_file[1]
            rendered.append(
                {
                    "page_no": page_no,
                    "render": render_target.relative_to(self._config.data_root).as_posix(),
                    "render_sha256": render_sha,
                    "enhanced": enhanced_target.relative_to(self._config.data_root).as_posix(),
                    "enhanced_sha256": enhanced_sha,
                }
            )

        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        now = utcnow()
        with self._session_factory.begin() as session:
            document = session.get(Document, document_id)
            if document is not None and document.status in ("RECEIVED", "HASHED"):
                document.status = "ENHANCED"
            self._add_provenance(
                session,
                document_id,
                "enhanced",
                {
                    "source_sha256": source_sha,
                    "page_count": len(rendered),
                    "method": "deskew, denoise, lighting correction, contrast boost",
                    "derivatives": rendered,
                },
                now,
            )
        if not self._stage_done(job_id, "enhance"):
            self._jobs.record_event(SYSTEM_ACTOR, job_id, "enhance", "done")
        return None

    def _run_read(self, job_id: int, document_id: int) -> JobInfo | None:
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "read")
        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        try:
            return self._read_work(job_id, document_id)
        except FolioError as exc:
            return self._fail(job_id, "read", exc.message, retryable=exc.retryable)
        except (OSError, SQLAlchemyError) as exc:
            logger.warning("Read failed for job %s: %s", job_id, exc)
            return self._fail(job_id, "read", strings.t("error_job_failed"), retryable=True)

    def _read_work(self, job_id: int, document_id: int) -> JobInfo | None:
        with self._session_factory() as session:
            doc_range = (
                session.query(DocumentSourceRange)
                .filter(DocumentSourceRange.document_id == document_id)
                .order_by(DocumentSourceRange.id)
                .first()
            )
            if doc_range is None:
                raise FolioError(strings.t("error_job_failed"), retryable=True)
            source = session.get(SourceFile, doc_range.source_file_id)
            if source is None:
                raise FolioError(strings.t("error_job_failed"), retryable=True)
            pages = [
                (page.id, page.page_no)
                for page in session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            ]
            source_sha = source.sha256
            source_id = source.id

        language = "eng"
        tesseract_path = ""
        threshold = 70
        if self._settings is not None:
            try:
                language = self._settings.get(SYSTEM_ACTOR, "ocr_language") or "eng"
            except FolioError:
                language = "eng"
            try:
                tesseract_path = self._settings.get(SYSTEM_ACTOR, "tesseract_path") or ""
            except FolioError:
                tesseract_path = ""
            try:
                threshold = int(
                    self._settings.get_int(SYSTEM_ACTOR, "ocr_confidence_threshold")
                )
            except (FolioError, ValueError, TypeError):
                threshold = 70
        ocr.configure_tesseract(tesseract_path)

        page_inputs: list[dict[str, object]] = []
        for page_id, page_no in pages:
            if self._is_cancelled(job_id):
                return self._job_info(job_id)
            render_file = self._verified_document_file(document_id, page_id, "page_render")
            enhanced_file = self._verified_document_file(
                document_id, page_id, "page_enhanced"
            )
            if render_file is None or enhanced_file is None:
                return self._fail(
                    job_id, "read", strings.t("error_render_failed"), retryable=True
                )
            page_inputs.append(
                {
                    "page_id": page_id,
                    "page_no": page_no,
                    "render_file": render_file,
                    "enhanced_file": enhanced_file,
                    "results": self._ocr_results(page_id),
                }
            )

        # OCR the enhanced page first, in a small process pool.
        enhanced_todo = [
            item for item in page_inputs if "enhanced" not in item["results"]
        ]
        if enhanced_todo:
            outputs = ocr.ocr_images(
                [
                    self._config.data_root / item["enhanced_file"][2]
                    for item in enhanced_todo
                ],
                language,
                tesseract_path=tesseract_path,
            )
            for item, (text, confidence) in zip(enhanced_todo, outputs):
                self._save_ocr_result(item["page_id"], "enhanced", text, confidence)
                item["results"]["enhanced"] = (text, confidence)
            if self._is_cancelled(job_id):
                return self._job_info(job_id)

        # OCR the original only when the enhanced confidence is below the setting.
        original_todo: list[dict[str, object]] = []
        for item in page_inputs:
            if "original" in item["results"]:
                continue
            enhanced_conf = item["results"]["enhanced"][1]
            if enhanced_conf is not None and enhanced_conf >= threshold:
                continue
            original_todo.append(item)
        if original_todo:
            outputs = ocr.ocr_images(
                [
                    self._config.data_root / item["render_file"][2]
                    for item in original_todo
                ],
                language,
                tesseract_path=tesseract_path,
            )
            for item, (text, confidence) in zip(original_todo, outputs):
                self._save_ocr_result(item["page_id"], "original", text, confidence)
                item["results"]["original"] = (text, confidence)
            if self._is_cancelled(job_id):
                return self._job_info(job_id)

        selections: list[dict[str, object]] = []
        selected_images: list[Path] = []
        for item in page_inputs:
            page_id = item["page_id"]
            page_no = item["page_no"]
            render_file = item["render_file"]
            enhanced_file = item["enhanced_file"]
            results = item["results"]
            enhanced_conf = results["enhanced"][1]
            if "original" in results:
                original_conf = results["original"][1]
                chosen = ocr.choose_variant(original_conf, enhanced_conf)
            else:
                original_conf = None
                chosen = "enhanced"
            with self._session_factory.begin() as session:
                page = session.get(Page, page_id)
                if page is not None and page.selected_ocr != chosen:
                    page.selected_ocr = chosen
            chosen_path = self._config.data_root / (
                render_file[2] if chosen == "original" else enhanced_file[2]
            )
            selected_images.append(chosen_path)
            selections.append(
                {
                    "page_no": page_no,
                    "selected_ocr": chosen,
                    "original_confidence": original_conf,
                    "enhanced_confidence": enhanced_conf,
                    "selected_file": chosen_path.relative_to(
                        self._config.data_root
                    ).as_posix(),
                }
            )

        if self._is_cancelled(job_id):
            return self._job_info(job_id)

        if not selected_images:
            return self._fail(
                job_id, "read", strings.t("error_job_failed"), retryable=True
            )
        searchable_rel = (
            self._config.derivatives_dir / source_sha / "searchable.pdf"
        )
        searchable_file = self._verified_document_file(
            document_id, None, "searchable_pdf"
        )
        if searchable_file is None:
            ocr.make_searchable_pdf(selected_images, language, searchable_rel)
            searchable_sha = receive.sha256_file(searchable_rel)
            searchable_file_id = self._upsert_document_file(
                document_id,
                None,
                "searchable_pdf",
                searchable_rel,
                searchable_sha,
                parent_source_file_id=source_id,
            )
        else:
            searchable_file_id, searchable_sha, _path = searchable_file
        searchable_rel_path = searchable_rel.relative_to(
            self._config.data_root
        ).as_posix()

        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        now = utcnow()
        with self._session_factory.begin() as session:
            document = session.get(Document, document_id)
            if document is not None:
                document.status = "READ"
            self._add_provenance(
                session,
                document_id,
                "read",
                {
                    "source_sha256": source_sha,
                    "ocr_language": language,
                    "selection": "enhanced first; original only below confidence threshold",
                    "pages": selections,
                    "searchable_pdf": searchable_rel_path,
                    "searchable_pdf_sha256": searchable_sha,
                    "searchable_pdf_document_file_id": searchable_file_id,
                    "page_inputs": [
                        {
                            "page_no": item["page_no"],
                            "selected_ocr": item["selected_ocr"],
                            "file": item["selected_file"],
                        }
                        for item in selections
                    ],
                },
                now,
            )
        if not self._stage_done(job_id, "read"):
            self._jobs.record_event(SYSTEM_ACTOR, job_id, "read", "done")
        return None

    # -- suggest stage (Phase 3) ------------------------------------------
    def _run_suggest(self, job_id: int, document_id: int) -> JobInfo | None:
        self._jobs.set_stage(SYSTEM_ACTOR, job_id, "suggest")
        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        try:
            return self._suggest_work(job_id, document_id)
        except FolioError as exc:
            return self._fail(job_id, "suggest", exc.message, retryable=exc.retryable)
        except (OSError, SQLAlchemyError) as exc:
            logger.warning("Suggest failed for job %s: %s", job_id, exc)
            return self._fail(
                job_id, "suggest", strings.t("error_job_failed"), retryable=True
            )

    def _suggest_work(self, job_id: int, document_id: int) -> JobInfo | None:
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise FolioError(strings.t("error_job_failed"), retryable=True)
            status = document.status
            has_suggestion = (
                session.query(ProvenanceLog.id)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "suggested")
                .first()
                is not None
            )
        if status == "READ" and has_suggestion:
            # Restore the status and fields saved with the earlier suggestion.
            with self._session_factory.begin() as session:
                document = session.get(Document, document_id)
                if document is not None and document.status == "READ":
                    document.status = "SUGGESTED"
                    prov = (
                        session.query(ProvenanceLog)
                        .filter(ProvenanceLog.document_id == document_id)
                        .filter(ProvenanceLog.stage == "suggested")
                        .order_by(ProvenanceLog.id)
                        .first()
                    )
                    if prov is not None and prov.detail_json:
                        try:
                            detail = json.loads(prov.detail_json)
                        except (ValueError, TypeError):
                            detail = {}
                        document.title = detail.get("title") or document.title
                        document.doc_type = detail.get("doc_type") or document.doc_type
                        document.department = detail.get("department") or document.department
                        document.doc_date = detail.get("doc_date") or document.doc_date
                        document.folder_path = detail.get("folder_path") or document.folder_path
            self._finish_stage(job_id, "suggest")
            return None
        if status != "READ":
            # The document already moved past suggestion (for example into review).
            self._finish_stage(job_id, "suggest")
            return None

        with self._session_factory() as session:
            pages = [
                (page.id, page.selected_ocr)
                for page in session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            ]
            parts: list[str] = []
            for page_id, selected in pages:
                variant = selected if selected in ("original", "enhanced") else "original"
                row = (
                    session.query(PageOcrResult)
                    .filter(PageOcrResult.page_id == page_id)
                    .filter(PageOcrResult.variant == variant)
                    .first()
                )
                if row is not None and row.text:
                    parts.append(row.text)
        text = "\n".join(parts)

        provider_name = "none"
        allow_documents_ai = False
        if self._settings is not None:
            try:
                allow_documents_ai = self._settings.get_bool(
                    SYSTEM_ACTOR, "allow_ai_read_documents"
                )
            except FolioError:
                allow_documents_ai = False
        if allow_documents_ai and self._settings is not None:
            try:
                provider_name = self._settings.get(SYSTEM_ACTOR, "ai_provider")
            except FolioError:
                provider_name = "none"
        if allow_documents_ai and self._settings is not None:
            provider = provider_from_settings(
                self._settings, session_factory=self._session_factory
            )
        else:
            provider = create_provider(provider_name)
        suggestion = suggest.suggest_document(text, self._config, provider=provider)

        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        now = utcnow()
        with self._session_factory.begin() as session:
            document = session.get(Document, document_id)
            if document is not None and document.status == "READ":
                document.title = suggestion.title
                document.doc_type = suggestion.doc_type
                document.department = suggestion.department
                document.doc_date = suggestion.doc_date
                document.folder_path = suggestion.folder_path
                document.status = "SUGGESTED"
            self._add_provenance(
                session,
                document_id,
                "suggested",
                {
                    "title": suggestion.title,
                    "doc_type": suggestion.doc_type,
                    "department": suggestion.department,
                    "doc_date": suggestion.doc_date,
                    "folder_path": suggestion.folder_path,
                    "file_name": suggestion.file_name,
                    "confidence": suggestion.confidence,
                    "source": suggestion.source,
                },
                now,
            )
        if self._is_cancelled(job_id):
            return self._job_info(job_id)
        self._finish_stage(job_id, "suggest")
        return None

    def _finish_stage(self, job_id: int, stage: str) -> None:
        if not self._stage_done(job_id, stage):
            self._jobs.record_event(
                SYSTEM_ACTOR, job_id, stage, "done", job_status="done"
            )
            return
        with self._session_factory.begin() as session:
            job = session.get(IngestJob, job_id)
            if job is not None and job.status not in ("cancelled", "done"):
                job.status = "done"

    def _stage_done(self, job_id: int, stage: str) -> bool:
        with self._session_factory() as session:
            return (
                session.query(JobEvent.id)
                .filter(JobEvent.job_id == job_id)
                .filter(JobEvent.stage == stage)
                .filter(JobEvent.outcome == "done")
                .first()
                is not None
            )

    def _add_provenance(
        self, session: Session, document_id: int, stage: str, detail: dict, when: str
    ) -> None:
        exists = (
            session.query(ProvenanceLog.id)
            .filter(ProvenanceLog.document_id == document_id)
            .filter(ProvenanceLog.stage == stage)
            .first()
        )
        if exists is not None:
            return
        session.add(
            ProvenanceLog(
                document_id=document_id,
                stage=stage,
                detail_json=json.dumps(detail, sort_keys=True),
                at=when,
            )
        )

    def _verified_document_file(
        self, document_id: int, page_id: int | None, role: str
    ) -> tuple[int, str, str] | None:
        with self._session_factory() as session:
            query = session.query(DocumentFile).filter(
                DocumentFile.document_id == document_id,
                DocumentFile.file_role == role,
            )
            if page_id is None:
                query = query.filter(DocumentFile.page_id.is_(None))
            else:
                query = query.filter(DocumentFile.page_id == page_id)
            row = query.order_by(DocumentFile.id).first()
            if row is None:
                return None
            info = (row.id, row.sha256, row.file_path)
        if not receive.verify_original(self._config.data_root / info[2], info[1]):
            return None
        return info

    def _upsert_document_file(
        self,
        document_id: int,
        page_id: int | None,
        role: str,
        path: Path,
        sha256: str,
        *,
        parent_source_file_id: int | None = None,
        parent_document_file_id: int | None = None,
    ) -> int:
        relative = path.relative_to(self._config.data_root).as_posix()
        with self._session_factory.begin() as session:
            query = session.query(DocumentFile).filter(
                DocumentFile.document_id == document_id,
                DocumentFile.file_role == role,
            )
            if page_id is None:
                query = query.filter(DocumentFile.page_id.is_(None))
            else:
                query = query.filter(DocumentFile.page_id == page_id)
            row = query.order_by(DocumentFile.id).first()
            if row is not None:
                row.file_path = relative
                row.sha256 = sha256
                if parent_source_file_id is not None:
                    row.parent_source_file_id = parent_source_file_id
                if parent_document_file_id is not None:
                    row.parent_document_file_id = parent_document_file_id
                return row.id
            row = DocumentFile(
                document_id=document_id,
                page_id=page_id,
                file_role=role,
                file_path=relative,
                sha256=sha256,
                parent_source_file_id=parent_source_file_id,
                parent_document_file_id=parent_document_file_id,
                created_at=utcnow(),
            )
            session.add(row)
            session.flush()
            return row.id

    def _ocr_results(self, page_id: int) -> dict[str, tuple[str, float | None]]:
        with self._session_factory() as session:
            rows = (
                session.query(PageOcrResult)
                .filter(PageOcrResult.page_id == page_id)
                .all()
            )
            return {row.variant: (row.text, row.confidence) for row in rows}

    def _save_ocr_result(
        self, page_id: int, variant: str, text: str, confidence: float | None
    ) -> None:
        with self._session_factory.begin() as session:
            row = (
                session.query(PageOcrResult)
                .filter(PageOcrResult.page_id == page_id)
                .filter(PageOcrResult.variant == variant)
                .first()
            )
            if row is None:
                session.add(
                    PageOcrResult(
                        page_id=page_id,
                        variant=variant,
                        text=text,
                        confidence=confidence,
                    )
                )
            else:
                row.text = text
                row.confidence = confidence

    def _reading_complete(self, document_id: int) -> bool:
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None or document.status != "READ":
                return False
            pages = (
                session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            )
            page_ids = [page.id for page in pages]
            page_info = [(page.id, page.selected_ocr) for page in pages]
            results = (
                session.query(PageOcrResult)
                .filter(PageOcrResult.page_id.in_(page_ids))
                .all()
                if page_ids
                else []
            )
            seen: dict[int, set[str]] = {}
            for row in results:
                seen.setdefault(row.page_id, set()).add(row.variant)
        if not page_info:
            return False
        for page_id, selected in page_info:
            if selected not in ("original", "enhanced"):
                return False
            if seen.get(page_id, set()) != {"original", "enhanced"}:
                return False
            if self._verified_document_file(document_id, page_id, "page_render") is None:
                return False
            if self._verified_document_file(document_id, page_id, "page_enhanced") is None:
                return False
        return self._verified_document_file(document_id, None, "searchable_pdf") is not None

    def _suggestions_complete(self, document_id: int) -> bool:
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                return False
            if document.status not in (
                "SUGGESTED",
                "AWAITING_REVIEW",
                "APPROVED",
                "ARCHIVED",
                "REJECTED",
            ):
                return False
            return (
                session.query(ProvenanceLog.id)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "suggested")
                .first()
                is not None
            )

    # -- read helpers -----------------------------------------------------
    def _job_has_document(self, job_id: int) -> bool:
        with self._session_factory() as session:
            return (
                session.query(JobDocument)
                .filter(JobDocument.job_id == job_id)
                .first()
                is not None
            )

    def _first_document_for_source(self, source_file_id: int) -> int | None:
        with self._session_factory() as session:
            row = (
                session.query(DocumentSourceRange.document_id)
                .filter(DocumentSourceRange.source_file_id == source_file_id)
                .order_by(DocumentSourceRange.document_id)
                .first()
            )
            return row.document_id if row is not None else None

    def _job_info(self, job_id: int) -> JobInfo:
        with self._session_factory() as session:
            job = session.get(IngestJob, job_id)
            if job is None:
                raise NotFoundError(strings.t("error_not_found"))
            document_id = None
            duplicate_of = None
            message = None
            link = (
                session.query(JobDocument)
                .filter(JobDocument.job_id == job_id)
                .order_by(JobDocument.document_id)
                .first()
            )
            if link is not None:
                document_id = link.document_id
                document = session.get(Document, document_id)
                if document is not None and document.status == "DUPLICATE":
                    prov = (
                        session.query(ProvenanceLog)
                        .filter(ProvenanceLog.document_id == document_id)
                        .filter(ProvenanceLog.stage == "duplicate")
                        .order_by(ProvenanceLog.id)
                        .first()
                    )
                    if prov is not None and prov.detail_json:
                        try:
                            detail = json.loads(prov.detail_json)
                            duplicate_of = detail.get("existing_document_id")
                        except (ValueError, TypeError):
                            duplicate_of = None
                    if duplicate_of is None:
                        duplicate_of = self._first_duplicate_source_document(session, document_id)
                    if duplicate_of is not None:
                        message = strings.t("duplicate_message", document_id=duplicate_of)
            if message is None and job.status == "done" and document_id is not None:
                document = session.get(Document, document_id)
                if document is not None:
                    if document.status in ("SUGGESTED", "AWAITING_REVIEW"):
                        message = strings.t("suggest_done_message")
                    elif document.status == "READ":
                        message = strings.t("read_done_message")
            if message is None and job.status == "failed":
                failed = (
                    session.query(JobEvent)
                    .filter(JobEvent.job_id == job_id)
                    .filter(JobEvent.outcome == "failed")
                    .order_by(JobEvent.id.desc())
                    .first()
                )
                if failed is not None and failed.error_message:
                    message = failed.error_message
            return JobInfo(
                id=job.id,
                source=job.source,
                source_ref=job.source_ref,
                status=job.status,
                current_stage=job.current_stage,
                source_file_id=job.source_file_id,
                created_at=job.created_at,
                document_id=document_id,
                duplicate_of_document_id=duplicate_of,
                message=message,
            )

    def _first_duplicate_source_document(self, session: Session, document_id: int) -> int | None:
        doc_range = (
            session.query(DocumentSourceRange)
            .filter(DocumentSourceRange.document_id == document_id)
            .first()
        )
        if doc_range is None:
            return None
        row = (
            session.query(DocumentSourceRange.document_id)
            .filter(DocumentSourceRange.source_file_id == doc_range.source_file_id)
            .filter(DocumentSourceRange.document_id != document_id)
            .order_by(DocumentSourceRange.document_id)
            .first()
        )
        return row.document_id if row is not None else None
