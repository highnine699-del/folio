"""Thread-pool job runner backed by ingest_jobs.

A stage runs in a worker thread and reports back with a ``StageResult``.
Failures come back with a plain-language message and a retryable flag.
Technical detail goes to the log file only. A cancelled job is not run and
cancelling never deletes anything.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from app import strings
from app.errors import FolioError, JobCancelled
from app.security.permissions import SYSTEM_ACTOR
from app.services.job_service import JobService

logger = logging.getLogger("folio.workers")


@dataclass(frozen=True)
class StageResult:
    job_id: int
    stage: str
    ok: bool
    value: Any = None
    error: str | None = None
    retryable: bool = False
    cancelled: bool = False


class JobRunner:
    def __init__(self, job_service: JobService, max_workers: int = 2):
        self._jobs = job_service
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="folio-worker"
        )
        self._closed = False

    def submit_stage(
        self,
        job_id: int,
        stage: str,
        fn: Callable[..., Any],
        *args: Any,
        final: bool = False,
        **kwargs: Any,
    ) -> Future[StageResult]:
        """Run ``fn(*args, **kwargs)`` as ``stage`` of job ``job_id``."""
        if self._closed:
            raise FolioError(strings.t("error_job_failed"))
        return self._executor.submit(self._run_stage, job_id, stage, fn, final, args, kwargs)

    def _run_stage(
        self,
        job_id: int,
        stage: str,
        fn: Callable[..., Any],
        final: bool,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> StageResult:
        try:
            job = self._jobs.get_job(SYSTEM_ACTOR, job_id)
        except FolioError:
            return StageResult(
                job_id=job_id,
                stage=stage,
                ok=False,
                error=strings.t("error_job_failed"),
            )
        if job.status == "cancelled":
            return StageResult(job_id=job_id, stage=stage, ok=False, cancelled=True)

        self._jobs.set_stage(SYSTEM_ACTOR, job_id, stage)
        try:
            value = fn(*args, **kwargs)
        except JobCancelled as exc:
            self._jobs.record_event(
                SYSTEM_ACTOR,
                job_id,
                stage,
                "cancelled",
                error_message=exc.message,
                job_status="cancelled",
            )
            return StageResult(job_id=job_id, stage=stage, ok=False, cancelled=True)
        except FolioError as exc:
            logger.warning("Job %s stage %s failed: %s", job_id, stage, exc.detail or exc.message)
            self._jobs.record_event(
                SYSTEM_ACTOR,
                job_id,
                stage,
                "failed",
                retryable=exc.retryable,
                error_message=exc.message,
                job_status="failed",
            )
            return StageResult(
                job_id=job_id,
                stage=stage,
                ok=False,
                error=exc.message,
                retryable=exc.retryable,
            )
        except Exception:
            logger.exception("Job %s stage %s failed unexpectedly", job_id, stage)
            message = strings.t("error_job_failed")
            self._jobs.record_event(
                SYSTEM_ACTOR,
                job_id,
                stage,
                "failed",
                retryable=False,
                error_message=message,
                job_status="failed",
            )
            return StageResult(job_id=job_id, stage=stage, ok=False, error=message)

        try:
            job = self._jobs.get_job(SYSTEM_ACTOR, job_id)
            if job.status != "cancelled":
                self._jobs.record_event(
                    SYSTEM_ACTOR,
                    job_id,
                    stage,
                    "done",
                    job_status="done" if final else "running",
                )
        except FolioError:
            logger.warning("Job %s could not record stage %s result", job_id, stage)
        return StageResult(job_id=job_id, stage=stage, ok=True, value=value)

    def shutdown(self, wait: bool = True) -> None:
        self._closed = True
        self._executor.shutdown(wait=wait, cancel_futures=False)


def default_runner(job_service: JobService) -> JobRunner:
    return JobRunner(job_service)
