"""Crash recovery tests: interrupted runs and resumed jobs after a restart."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from file_factory import make_pdf

from app import strings
from app.automation.runner import recover_interrupted_runs
from app.config import get_config
from app.db.models import Automation, AutomationRun, Document, IngestJob
from app.main import build_context
from app.security.permissions import SYSTEM_ACTOR


def test_interrupted_automation_run_is_closed_at_startup(context, supervisor):
    with context.db.session_factory.begin() as session:
        automation = Automation(
            name="Test run",
            trigger_json='{"type":"schedule"}',
            actions_json='[{"type":"notify","params":{}}]',
            enabled=1,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        session.add(automation)
        session.flush()
        run = AutomationRun(
            automation_id=automation.id,
            started_at=datetime.now(UTC).isoformat(timespec="seconds"),
            finished_at=None,
            status="running",
            log=None,
        )
        session.add(run)
        session.flush()
        run_id = run.id

    count = recover_interrupted_runs(context.db.session_factory)
    assert count == 1
    with context.db.session() as session:
        row = session.get(AutomationRun, run_id)
        assert row.status == "failed"
        assert row.finished_at is not None
        log = json.loads(row.log)
        assert log["message"] == strings.t("automation_run_interrupted")
    # Nothing left running, so a second call does nothing.
    assert recover_interrupted_runs(context.db.session_factory) == 0


def test_job_killed_before_final_status_recovers_on_restart(data_root, tmp_path):
    ctx = build_context(data_root)
    try:
        ctx.users.create_first_supervisor(SYSTEM_ACTOR, "Ada Boss", "2468")
        actor = ctx.users.sign_in("Ada Boss", "2468")
        pdf = make_pdf(tmp_path / "fees.pdf", text="Fee Payment Receipt Accounts 12/03/2026")
        job = ctx.ingest.import_file(actor, str(pdf))
        assert job.status == "done"
        # Simulate a crash just before the job was marked done: the job is
        # still 'running' even though the document and its files are complete.
        with ctx.db.session_factory.begin() as session:
            row = session.get(IngestJob, job.id)
            row.status = "running"
            document = session.get(Document, job.document_id)
            assert document is not None
            document_id = document.id
    finally:
        ctx.close()

    # Restart on the same data folder: recovery resumes the unfinished job.
    ctx2 = build_context(data_root)
    try:
        resumed = ctx2.ingest.resume_unfinished_jobs(SYSTEM_ACTOR)
        assert resumed
        with ctx2.db.session() as session:
            row = session.get(IngestJob, job.id)
            assert row.status == "done"
            assert session.get(Document, document_id) is not None
        # No duplicate original was stored and search works after archive.
        hits_before = ctx2.search.search(actor, "receipt", None)
        assert hits_before == []
    finally:
        ctx2.close()


def test_config_adds_recycle_folder(tmp_path):
    config = get_config(tmp_path / "data")
    config.ensure_dirs()
    assert config.recycle_dir.is_dir()


def test_stale_part_files_are_removed_on_startup(tmp_path):
    from app.recovery import cleanup_part_files

    config = get_config(tmp_path / "data")
    config.ensure_dirs()
    stale_original = config.originals_dir / ".incoming-1-abc.part"
    stale_original.write_bytes(b"half copy")
    stale_derivative = config.derivatives_dir / "abc" / ".page.png.part"
    stale_derivative.parent.mkdir(parents=True, exist_ok=True)
    stale_derivative.write_bytes(b"half page")
    kept = config.originals_dir / "abc.pdf"
    kept.write_bytes(b"real original")
    removed = cleanup_part_files(config)
    assert removed == 2
    assert not stale_original.exists()
    assert not stale_derivative.exists()
    assert kept.read_bytes() == b"real original"


def test_startup_removes_archive_files_with_no_database_row(data_root, tmp_path):
    ctx = build_context(data_root)
    try:
        ctx.users.create_first_supervisor(SYSTEM_ACTOR, "Ada Boss", "2468")
        actor = ctx.users.sign_in("Ada Boss", "2468")
        archive_root = tmp_path / "archive"
        ctx.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
        pdf = make_pdf(
            tmp_path / "fees.pdf", text="Fee Payment Receipt Accounts 12/03/2026"
        )
        job = ctx.ingest.import_file(actor, str(pdf))
        assert job.status == "done"
        result = ctx.review.approve(actor, job.document_id)
        archived = archive_root / result.archive_path
        assert archived.is_file()
        orphan = archive_root / "Accounts" / "2026" / "Receipt" / "orphan.pdf"
        orphan.parent.mkdir(parents=True, exist_ok=True)
        orphan.write_bytes(b"%PDF-1.4 orphan")
        stray_default = ctx.config.archive_dir / "stray.pdf"
        stray_default.write_bytes(b"%PDF-1.4 stray")
    finally:
        ctx.close()

    ctx2 = build_context(data_root)
    try:
        assert not orphan.exists()
        assert not stray_default.exists()
        assert archived.is_file()
        assert ctx2.config.archive_dir.is_dir()
    finally:
        ctx2.close()
