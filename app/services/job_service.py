"""Background job records backed by ingest_jobs and job_events.

Every import creates an ingest_jobs row. Each pipeline stage writes a
job_events row when it finishes. Cancelling a job only changes its status;
it never deletes anything.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.db.models import IngestJob, JobEvent, utcnow
from app.errors import NotFoundError, ValidationError
from app.security.permissions import ActorContext, authorize
from app.services.audit_service import AuditService

JOB_STATUSES = ("pending", "running", "done", "failed", "cancelled")
UNFINISHED_STATUSES = ("pending", "running")


@dataclass(frozen=True)
class JobInfo:
    id: int
    source: str
    source_ref: str | None
    status: str
    current_stage: str | None
    source_file_id: int | None
    created_at: str
    document_id: int | None = None
    duplicate_of_document_id: int | None = None
    message: str | None = None


@dataclass(frozen=True)
class JobEventInfo:
    id: int
    job_id: int
    stage: str
    outcome: str
    retryable: bool
    error_message: str | None
    at: str


def _to_info(job: IngestJob) -> JobInfo:
    return JobInfo(
        id=job.id,
        source=job.source,
        source_ref=job.source_ref,
        status=job.status,
        current_stage=job.current_stage,
        source_file_id=job.source_file_id,
        created_at=job.created_at,
    )


class JobService:
    def __init__(self, session_factory: sessionmaker[Session], audit: AuditService):
        self._session_factory = session_factory
        self._audit = audit

    @authorize("import_documents")
    def create_job(
        self, actor: ActorContext, source: str, source_ref: str | None = None
    ) -> JobInfo:
        source = (source or "").strip()
        if not source:
            raise ValidationError(strings.t("error_not_found"))
        with self._session_factory.begin() as session:
            job = IngestJob(
                source=source,
                source_ref=source_ref,
                status="pending",
                current_stage=None,
                source_file_id=None,
                created_at=utcnow(),
            )
            session.add(job)
            session.flush()
            return _to_info(job)

    @authorize("view_jobs")
    def get_job(self, actor: ActorContext, job_id: int) -> JobInfo:
        with self._session_factory() as session:
            job = session.get(IngestJob, job_id)
            if job is None:
                raise NotFoundError(strings.t("error_not_found"))
            return _to_info(job)

    @authorize("view_jobs")
    def list_unfinished(self, actor: ActorContext) -> list[JobInfo]:
        with self._session_factory() as session:
            rows = (
                session.query(IngestJob)
                .filter(IngestJob.status.in_(UNFINISHED_STATUSES))
                .order_by(IngestJob.id)
                .all()
            )
            return [_to_info(row) for row in rows]

    @authorize("view_jobs")
    def list_events(self, actor: ActorContext, job_id: int) -> list[JobEventInfo]:
        with self._session_factory() as session:
            rows = (
                session.query(JobEvent)
                .filter(JobEvent.job_id == job_id)
                .order_by(JobEvent.id)
                .all()
            )
            return [
                JobEventInfo(
                    id=row.id,
                    job_id=row.job_id,
                    stage=row.stage,
                    outcome=row.outcome,
                    retryable=bool(row.retryable),
                    error_message=row.error_message,
                    at=row.at,
                )
                for row in rows
            ]

    @authorize("cancel_import_job")
    def cancel_job(self, actor: ActorContext, job_id: int) -> None:
        """Mark a job cancelled. Nothing is deleted."""
        with self._session_factory.begin() as session:
            job = session.get(IngestJob, job_id)
            if job is None:
                raise NotFoundError(strings.t("error_not_found"))
            if job.status == "cancelled":
                return
            if job.status in ("done", "failed"):
                raise ValidationError(strings.t("error_job_already_finished"))
            job.status = "cancelled"
            session.add(
                JobEvent(
                    job_id=job.id,
                    stage=job.current_stage or "cancel",
                    outcome="cancelled",
                    retryable=0,
                    error_message=None,
                    at=utcnow(),
                )
            )
            target = f"job:{job.id}"
        self._audit.record(actor, "change", "cancel_job", target)

    @authorize("import_documents")
    def set_stage(self, actor: ActorContext, job_id: int, stage: str) -> JobInfo:
        """Record that a stage is about to run. A cancelled job stays cancelled."""
        with self._session_factory.begin() as session:
            job = session.get(IngestJob, job_id)
            if job is None:
                raise NotFoundError(strings.t("error_not_found"))
            if job.status == "cancelled":
                return _to_info(job)
            job.current_stage = stage
            if job.status == "pending":
                job.status = "running"
            return _to_info(job)

    @authorize("import_documents")
    def record_event(
        self,
        actor: ActorContext,
        job_id: int,
        stage: str,
        outcome: str,
        retryable: bool = False,
        error_message: str | None = None,
        job_status: str | None = None,
    ) -> None:
        """Append one job_events row and optionally update the job status."""
        if job_status is not None and job_status not in JOB_STATUSES:
            raise ValueError(f"Unknown job status: {job_status!r}")
        with self._session_factory.begin() as session:
            job = session.get(IngestJob, job_id)
            if job is None:
                raise NotFoundError(strings.t("error_not_found"))
            session.add(
                JobEvent(
                    job_id=job_id,
                    stage=stage,
                    outcome=outcome,
                    retryable=1 if retryable else 0,
                    error_message=error_message,
                    at=utcnow(),
                )
            )
            if job_status is not None:
                job.status = job_status
            if outcome in ("done", "failed", "cancelled") and job.current_stage != stage:
                job.current_stage = stage
