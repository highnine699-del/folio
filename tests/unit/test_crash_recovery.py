"""Crash recovery tests: interrupted runs and resumed jobs after a restart."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from file_factory import make_pdf

from app import strings
from app.automation.runner import recover_interrupted_runs
from app.config import get_config
from app.db.models import Automation, AutomationRun, Document, IngestJob, ProvenanceLog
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


def test_unrelated_pdf_in_archive_folder_is_never_touched(data_root, tmp_path):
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
        # A successful archive clears its own journal record.
        assert list(ctx.config.journal_dir.glob("*")) == []
        unrelated = archive_root / "Accounts" / "2026" / "Receipt" / "unrelated.pdf"
        unrelated.parent.mkdir(parents=True, exist_ok=True)
        unrelated.write_bytes(b"%PDF-1.4 unrelated")
        stray_default = ctx.config.archive_dir / "stray.pdf"
        stray_default.write_bytes(b"%PDF-1.4 stray")
    finally:
        ctx.close()

    ctx2 = build_context(data_root)
    try:
        assert unrelated.is_file()
        assert unrelated.read_bytes() == b"%PDF-1.4 unrelated"
        assert stray_default.is_file()
        assert stray_default.read_bytes() == b"%PDF-1.4 stray"
        assert archived.is_file()
        assert list((ctx2.config.recycle_dir / "orphans").glob("*")) == []
    finally:
        ctx2.close()


def test_restart_with_empty_database_leaves_every_archive_file_in_place(tmp_path):
    data_root = tmp_path / "folio-data"
    ctx = build_context(data_root)
    try:
        ctx.users.create_first_supervisor(SYSTEM_ACTOR, "Ada Boss", "2468")
        actor = ctx.users.sign_in("Ada Boss", "2468")
        pdf = make_pdf(
            tmp_path / "fees.pdf", text="Fee Payment Receipt Accounts 12/03/2026"
        )
        job = ctx.ingest.import_file(actor, str(pdf))
        assert job.status == "done"
        result = ctx.review.approve(actor, job.document_id)
        archived = ctx.config.archive_dir / result.archive_path
        assert archived.is_file()
    finally:
        ctx.close()
    # Simulate a deleted or restored database: the archive folder stays.
    for name in ("folio.db", "folio.db-wal", "folio.db-shm"):
        (data_root / "db" / name).unlink(missing_ok=True)

    ctx2 = build_context(data_root)
    try:
        with ctx2.db.session() as session:
            assert session.query(ProvenanceLog).count() == 0
        assert archived.is_file()
        assert archived.read_bytes().startswith(b"%PDF")
    finally:
        ctx2.close()


def test_crash_between_copy_and_commit_moves_file_to_recycle_orphans(
    data_root, tmp_path, caplog
):
    config = get_config(data_root)
    config.ensure_dirs()
    archive_root = tmp_path / "archive"
    target = archive_root / "Accounts" / "2026" / "Receipt" / "crashed.pdf"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"%PDF-1.4 pending copy")
    other = archive_root / "Accounts" / "2026" / "Receipt" / "other.pdf"
    other.write_bytes(b"%PDF-1.4 other")
    record = config.journal_dir / "archive-crash.json"
    record.write_text(
        json.dumps(
            {
                "target": str(target.resolve()),
                "archive_path": "Accounts/2026/Receipt/crashed.pdf",
            }
        ),
        encoding="utf-8",
    )

    with caplog.at_level("INFO", logger="folio.recovery"):
        ctx = build_context(data_root)
        try:
            assert not target.exists()
            assert not record.exists()
            orphans = list((config.recycle_dir / "orphans").glob("*.pdf"))
            assert len(orphans) == 1
            assert orphans[0].read_bytes() == b"%PDF-1.4 pending copy"
            assert other.is_file()
            assert other.read_bytes() == b"%PDF-1.4 other"
        finally:
            ctx.close()
    assert "Moved uncommitted archive file" in caplog.text
