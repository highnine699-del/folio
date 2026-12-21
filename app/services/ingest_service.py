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
from app.config import AppConfig
from app.db.models import (
    Document,
    DocumentSourceRange,
    IngestJob,
    JobDocument,
    JobEvent,
    Page,
    ProvenanceLog,
    SourceFile,
    utcnow,
)
from app.errors import FolioError, NotFoundError, ValidationError
from app.pipeline import probe, receive
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.audit_service import AuditService
from app.services.job_service import JobInfo, JobService

logger = logging.getLogger("folio.ingest")


class IngestService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        audit: AuditService,
        jobs: JobService,
        config: AppConfig,
    ):
        self._session_factory = session_factory
        self._audit = audit
        self._jobs = jobs
        self._config = config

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

        self._jobs.record_event(SYSTEM_ACTOR, job_id, "record", "done", job_status="done")
        self._audit.record(actor, "change", "import_document", path.name)
        return self._job_info(job_id)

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
        if self._job_has_document(job.id):
            with self._session_factory() as session:
                source = None
                if job.source_file_id is not None:
                    source = session.get(SourceFile, job.source_file_id)
                if source is None:
                    link = (
                        session.query(JobDocument)
                        .filter(JobDocument.job_id == job.id)
                        .first()
                    )
                    if link is not None:
                        doc_range = (
                            session.query(DocumentSourceRange)
                            .filter(DocumentSourceRange.document_id == link.document_id)
                            .first()
                        )
                        if doc_range is not None:
                            source = session.get(SourceFile, doc_range.source_file_id)
                if source is not None:
                    sha256 = source.sha256
                    stored_path = self._config.data_root / source.original_path
                    source_id = source.id
                else:
                    sha256 = ""
                    stored_path = self._config.data_root / "missing"
                    source_id = 0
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
            self._jobs.record_event(SYSTEM_ACTOR, job.id, "resume", "done", job_status="done")
            return self._job_info(job.id)
        return self._process_job(job.id, path, actor)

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
