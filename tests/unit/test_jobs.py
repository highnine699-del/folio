"""Phase 0 job runner tests: stage events, errors, cancel, no deletion."""

from __future__ import annotations

import pytest

from app.db.models import IngestJob, JobEvent
from app.errors import FolioError, JobCancelled, PermissionDenied
from app.security.permissions import SYSTEM_ACTOR


def _operator(context):
    context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada Boss", "2468")
    boss = context.users.sign_in("Ada Boss", "2468")
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def test_create_job_starts_pending_and_visible_as_unfinished(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/a.pdf")
    assert job.status == "pending"
    assert job.source_file_id is None
    assert [j.id for j in context.jobs.list_unfinished(actor)] == [job.id]


def test_runner_runs_stage_and_records_event(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/a.pdf")
    future = context.runner.submit_stage(job.id, "hash", lambda: 42)
    result = future.result(timeout=5)
    assert result.ok is True
    assert result.value == 42
    assert result.error is None
    stored = context.jobs.get_job(actor, job.id)
    assert stored.current_stage == "hash"
    assert stored.status == "running"
    events = context.jobs.list_events(actor, job.id)
    assert [(e.stage, e.outcome) for e in events] == [("hash", "done")]


def test_final_stage_marks_job_done(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/a.pdf")
    result = context.runner.submit_stage(job.id, "done", lambda: None, final=True).result(timeout=5)
    assert result.ok is True
    assert context.jobs.get_job(actor, job.id).status == "done"
    assert context.jobs.list_unfinished(actor) == []


def test_folio_error_keeps_plain_message_and_retryable_flag(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/bad.pdf")

    def boom():
        raise FolioError("We could not read this PDF. Try scanning it again.", retryable=True)

    result = context.runner.submit_stage(job.id, "ocr", boom).result(timeout=5)
    assert result.ok is False
    assert result.retryable is True
    assert result.error == "We could not read this PDF. Try scanning it again."
    stored = context.jobs.get_job(actor, job.id)
    assert stored.status == "failed"
    assert stored.current_stage == "ocr"
    events = context.jobs.list_events(actor, job.id)
    assert events[-1].outcome == "failed"
    assert events[-1].retryable is True
    assert events[-1].error_message == result.error


def test_unexpected_error_never_leaks_technical_detail(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/x.pdf")

    def boom():
        raise RuntimeError("secret internal detail at line 99")

    result = context.runner.submit_stage(job.id, "ocr", boom).result(timeout=5)
    assert result.ok is False
    assert result.error is not None
    assert "secret internal detail" not in result.error
    assert "Traceback" not in result.error
    assert context.jobs.get_job(actor, job.id).status == "failed"


def test_job_cancelled_exception_marks_job_cancelled(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/c.pdf")

    def boom():
        raise JobCancelled("Cancelled by the user.")

    result = context.runner.submit_stage(job.id, "ocr", boom).result(timeout=5)
    assert result.cancelled is True
    assert result.ok is False
    assert context.jobs.get_job(actor, job.id).status == "cancelled"


def test_cancelled_job_is_not_run(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/d.pdf")
    context.jobs.cancel_job(actor, job.id)
    called = []
    result = context.runner.submit_stage(job.id, "ocr", lambda: called.append(1)).result(timeout=5)
    assert result.cancelled is True
    assert called == []
    assert context.jobs.get_job(actor, job.id).status == "cancelled"


def test_cancel_never_deletes_anything(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/e.pdf")
    context.runner.submit_stage(job.id, "hash", lambda: 1).result(timeout=5)
    context.jobs.cancel_job(actor, job.id)
    with context.db.session() as session:
        assert session.get(IngestJob, job.id) is not None
        events = session.query(JobEvent).filter(JobEvent.job_id == job.id).all()
        assert len(events) == 2
        assert events[-1].outcome == "cancelled"


def test_cannot_cancel_a_finished_job(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/f.pdf")
    context.runner.submit_stage(job.id, "done", lambda: None, final=True).result(timeout=5)
    with pytest.raises(FolioError) as exc:
        context.jobs.cancel_job(actor, job.id)
    assert "already finished" in exc.value.message


def test_permissions_on_jobs(context):
    operator_actor = _operator(context)
    # An operator may import, view and cancel.
    job = context.jobs.create_job(operator_actor, "import", "incoming/g.pdf")
    context.jobs.cancel_job(operator_actor, job.id)
    # The system actor may not cancel an import job.
    job2 = context.jobs.create_job(SYSTEM_ACTOR, "folder", "incoming/h.pdf")
    with pytest.raises(PermissionDenied):
        context.jobs.cancel_job(SYSTEM_ACTOR, job2.id)
    # An operator may not manage users or read the audit log.
    with pytest.raises(PermissionDenied):
        context.users.create_user(operator_actor, "Bob", "operator", "1111")
    with pytest.raises(PermissionDenied):
        context.audit.list_events(operator_actor)


def test_runner_shutdown_refuses_new_work(context):
    actor = _operator(context)
    job = context.jobs.create_job(actor, "import", "incoming/i.pdf")
    context.runner.shutdown(wait=True)
    with pytest.raises(FolioError):
        context.runner.submit_stage(job.id, "hash", lambda: 1)
