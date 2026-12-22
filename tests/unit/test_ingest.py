"""Phase 1 intake tests: copy, verify, hash, duplicates, pages, provenance."""

from __future__ import annotations

import hashlib
import json
import stat
import threading
from pathlib import Path

import pytest
from file_factory import (
    make_corrupt_pdf,
    make_corrupt_png,
    make_encrypted_pdf,
    make_jpeg,
    make_pdf,
    make_png,
    make_tiff,
)
from sqlalchemy import func

from app import strings
from app.db.models import (
    Document,
    DocumentFile,
    DocumentSourceRange,
    IngestJob,
    JobDocument,
    Page,
    ProvenanceLog,
    SourceFile,
)
from app.errors import FolioError, PermissionDenied, ValidationError
from app.pipeline import receive
from app.security.permissions import SYSTEM_ACTOR


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, actor):
    context.users.create_user(actor, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _counts(context) -> dict[str, int]:
    with context.db.session() as session:
        return {
            "source_files": session.query(func.count(SourceFile.id)).scalar(),
            "documents": session.query(func.count(Document.id)).scalar(),
            "ranges": session.query(func.count(DocumentSourceRange.id)).scalar(),
            "pages": session.query(func.count(Page.id)).scalar(),
            "document_files": session.query(func.count(DocumentFile.id)).scalar(),
            "provenance": session.query(func.count(ProvenanceLog.id)).scalar(),
            "job_documents": session.query(func.count(JobDocument.job_id)).scalar(),
        }


def _original_files(context) -> list[Path]:
    return sorted(p for p in context.config.originals_dir.iterdir() if p.is_file())


# -- happy path ----------------------------------------------------------
def test_import_pdf_records_everything(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=3)
    before = pdf.read_bytes()
    expected_sha = hashlib.sha256(before).hexdigest()

    job = context.ingest.import_file(actor, str(pdf))

    assert job.status == "done"
    assert job.document_id is not None
    assert job.message == strings.t("suggest_done_message")
    assert job.source == "import"

    with context.db.session() as session:
        source = session.query(SourceFile).one()
        assert source.sha256 == expected_sha
        assert source.page_count == 3
        assert source.original_path == f"originals/{expected_sha}.pdf"
        assert source.last_verified_at is not None

        stored = context.config.data_root / source.original_path
        assert stored.read_bytes() == before
        assert pdf.read_bytes() == before
        assert stat.S_IMODE(stored.stat().st_mode) & 0o222 == 0

        document = session.get(Document, job.document_id)
        assert document.status == "SUGGESTED"
        assert document.title is not None and document.title != ""

        ranges = session.query(DocumentSourceRange).all()
        assert len(ranges) == 1
        assert (ranges[0].document_id, ranges[0].source_file_id) == (document.id, source.id)
        assert (ranges[0].start_page, ranges[0].end_page) == (1, 3)

        pages = session.query(Page).order_by(Page.page_no).all()
        assert [(p.page_no, p.source_page_no) for p in pages] == [(1, 1), (2, 2), (3, 3)]
        assert all(p.source_file_id == source.id for p in pages)
        assert all(p.selected_ocr in ("original", "enhanced") for p in pages)

        link = session.query(JobDocument).one()
        assert (link.job_id, link.document_id) == (job.id, document.id)

        provenance = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == document.id)
            .all()
        )
        assert {row.stage for row in provenance} == {
            "received",
            "enhanced",
            "read",
            "suggested",
        }
        received = next(row for row in provenance if row.stage == "received")
        detail = json.loads(received.detail_json)
        assert detail["sha256"] == expected_sha
        assert detail["page_count"] == 3
        assert detail["copy_verified"] is True

        db_job = session.get(IngestJob, job.id)
        assert db_job.source_file_id == source.id

    events = context.jobs.list_events(actor, job.id)
    assert [(e.stage, e.outcome) for e in events] == [
        ("copy", "done"),
        ("hash", "done"),
        ("probe", "done"),
        ("record", "done"),
        ("enhance", "done"),
        ("read", "done"),
        ("suggest", "done"),
    ]
    audit_actions = [e.action for e in context.audit.list_events(actor)]
    assert "import_document" in audit_actions


def test_same_file_twice_gives_duplicate_pointing_to_first(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=2)
    before = pdf.read_bytes()

    first = context.ingest.import_file(actor, str(pdf))
    second = context.ingest.import_file(actor, str(pdf))

    assert first.status == "done"
    assert second.status == "done"
    assert second.document_id != first.document_id
    assert second.duplicate_of_document_id == first.document_id
    assert second.message == strings.t("duplicate_message", document_id=first.document_id)

    counts = _counts(context)
    assert counts["source_files"] == 1
    assert counts["documents"] == 2
    assert counts["pages"] == 4  # two pages for each document row
    assert counts["ranges"] == 2
    assert len(_original_files(context)) == 1
    assert pdf.read_bytes() == before

    with context.db.session() as session:
        first_doc = session.get(Document, first.document_id)
        second_doc = session.get(Document, second.document_id)
        assert first_doc.status == "SUGGESTED"
        assert second_doc.status == "DUPLICATE"
        source = session.query(SourceFile).one()
        prov = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == second.document_id)
            .one()
        )
        assert prov.stage == "duplicate"
        detail = json.loads(prov.detail_json)
        assert detail["sha256"] == source.sha256
        assert detail["existing_document_id"] == first.document_id

    events = context.jobs.list_events(actor, second.id)
    assert [(e.stage, e.outcome) for e in events] == [
        ("copy", "done"),
        ("hash", "duplicate"),
        ("record", "done"),
    ]
    stored = context.ingest.get_job(actor, second.id)
    assert stored.message == second.message
    assert stored.duplicate_of_document_id == first.document_id
    newest = context.ingest.list_jobs(actor)
    assert newest[0].id == second.id
    assert newest[0].message == second.message


def test_same_content_under_another_name_is_duplicate(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "first.pdf", pages=1)
    first = context.ingest.import_file(actor, str(pdf))
    copy = tmp_path / "renamed.pdf"
    copy.write_bytes(pdf.read_bytes())

    second = context.ingest.import_file(actor, str(copy))

    assert second.duplicate_of_document_id == first.document_id
    assert _counts(context)["source_files"] == 1
    assert len(_original_files(context)) == 1


@pytest.mark.parametrize(
    "maker,filename,expected_pages",
    [
        (lambda p: make_pdf(p, pages=2), "two.pdf", 2),
        (make_jpeg, "scan.jpg", 1),
        (make_png, "scan.png", 1),
        (lambda p: make_tiff(p, pages=3), "pile.tiff", 3),
    ],
)
def test_supported_file_types(context, actor, tmp_path, maker, filename, expected_pages):
    path = maker(tmp_path / filename)
    job = context.ingest.import_file(actor, str(path))
    assert job.status == "done"
    with context.db.session() as session:
        source = session.query(SourceFile).one()
        assert source.page_count == expected_pages
        pages = session.query(Page).all()
        assert len(pages) == expected_pages
        assert source.original_path.endswith(Path(filename).suffix)


def test_unsupported_and_missing_files_raise_plain_errors(context, actor, tmp_path):
    text_file = tmp_path / "notes.txt"
    text_file.write_text("hello", encoding="utf-8")
    with pytest.raises(ValidationError) as exc:
        context.ingest.import_file(actor, str(text_file))
    assert exc.value.message == strings.t("error_unsupported_file")

    with pytest.raises(ValidationError) as exc:
        context.ingest.import_file(actor, str(tmp_path / "missing.pdf"))
    assert exc.value.message == strings.t("error_file_missing")

    assert context.ingest.list_jobs(actor) == []


# -- failures leave no partial rows --------------------------------------
@pytest.mark.parametrize(
    "maker,filename,message_key",
    [
        (make_corrupt_pdf, "broken.pdf", "error_pdf_unreadable"),
        (make_encrypted_pdf, "locked.pdf", "error_pdf_unreadable"),
        (make_corrupt_png, "broken.png", "error_image_unreadable"),
    ],
)
def test_bad_file_fails_with_plain_message_and_no_partial_rows(
    context, actor, tmp_path, maker, filename, message_key
):
    bad = maker(tmp_path / filename)
    before = bad.read_bytes()

    job = context.ingest.import_file(actor, str(bad))

    assert job.status == "failed"
    assert job.message == strings.t(message_key)
    assert job.source_file_id is None
    assert job.document_id is None
    assert bad.read_bytes() == before
    assert _counts(context) == {
        "source_files": 0,
        "documents": 0,
        "ranges": 0,
        "pages": 0,
        "document_files": 0,
        "provenance": 0,
        "job_documents": 0,
    }
    assert _original_files(context) == []
    events = context.jobs.list_events(actor, job.id)
    assert events[-1].outcome == "failed"
    assert events[-1].error_message == job.message
    assert events[-1].stage == "probe"


def test_copy_verification_failure_stops_before_processing(
    context, actor, tmp_path, monkeypatch
):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=1)
    before = pdf.read_bytes()

    def broken_copy(source, temp_dest):
        raise FolioError(strings.t("error_copy_mismatch"), retryable=True)

    monkeypatch.setattr(receive, "copy_and_hash", broken_copy)
    job = context.ingest.import_file(actor, str(pdf))

    assert job.status == "failed"
    assert job.message == strings.t("error_copy_mismatch")
    assert pdf.read_bytes() == before
    assert _counts(context)["source_files"] == 0
    assert _counts(context)["documents"] == 0
    assert _original_files(context) == []
    events = context.jobs.list_events(actor, job.id)
    assert events[-1].stage == "copy"
    assert events[-1].outcome == "failed"


def test_copy_and_hash_detects_a_mismatched_copy(tmp_path, monkeypatch):
    source = make_pdf(tmp_path / "letter.pdf", pages=1)
    real_sha = receive.sha256_file
    calls = {"count": 0}

    def fake_sha(path):
        calls["count"] += 1
        if calls["count"] == 2:
            return "0" * 64
        return real_sha(path)

    monkeypatch.setattr(receive, "sha256_file", fake_sha)
    temp = tmp_path / "copy.part"
    with pytest.raises(FolioError) as exc:
        receive.copy_and_hash(source, temp)
    assert exc.value.message == strings.t("error_copy_mismatch")
    assert not temp.exists()


def test_stored_original_is_read_only_and_source_file_is_unchanged(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=1)
    before = pdf.read_bytes()
    before_mode = stat.S_IMODE(pdf.stat().st_mode)

    job = context.ingest.import_file(actor, str(pdf))

    assert job.status == "done"
    with context.db.session() as session:
        source = session.get(SourceFile, job.source_file_id)
        stored = context.config.data_root / source.original_path
    assert stat.S_IMODE(stored.stat().st_mode) & 0o222 == 0
    assert stored.read_bytes() == before
    assert pdf.read_bytes() == before
    assert stat.S_IMODE(pdf.stat().st_mode) == before_mode


def test_verify_source_file_detects_a_changed_original(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=1)
    job = context.ingest.import_file(actor, str(pdf))
    source_id = job.source_file_id
    assert source_id is not None
    assert context.ingest.verify_source_file(actor, source_id) is True

    with context.db.session() as session:
        source = session.get(SourceFile, source_id)
        stored = context.config.data_root / source.original_path
    stored.chmod(0o644)
    stored.write_bytes(b"changed bytes")

    assert context.ingest.verify_source_file(actor, source_id) is False
    # The user's source file is still the original.
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() != hashlib.sha256(b"changed bytes").hexdigest()


# -- cancellation --------------------------------------------------------
def test_cancelling_a_running_job_leaves_the_original_intact(
    context, actor, tmp_path, monkeypatch
):
    first_pdf = make_pdf(tmp_path / "first.pdf", pages=1)
    first_job = context.ingest.import_file(actor, str(first_pdf))
    with context.db.session() as session:
        first_source = session.get(SourceFile, first_job.source_file_id)
        first_stored = context.config.data_root / first_source.original_path
    first_bytes = first_stored.read_bytes()

    second_pdf = make_pdf(tmp_path / "second.pdf", pages=2)
    second_before = second_pdf.read_bytes()
    started = threading.Event()
    release = threading.Event()
    real_copy = receive.copy_and_hash

    def slow_copy(source, temp_dest):
        started.set()
        assert release.wait(timeout=5)
        return real_copy(source, temp_dest)

    monkeypatch.setattr(receive, "copy_and_hash", slow_copy)

    result: dict[str, object] = {}

    def run_import():
        result["job"] = context.ingest.import_file(actor, str(second_pdf))

    thread = threading.Thread(target=run_import)
    thread.start()
    assert started.wait(timeout=5)
    running = context.ingest.list_jobs(actor)[0]
    assert running.status == "running"
    context.ingest.cancel_job(actor, running.id)
    release.set()
    thread.join(timeout=5)

    job = result["job"]
    assert job.status == "cancelled"
    assert second_pdf.read_bytes() == second_before
    assert first_stored.read_bytes() == first_bytes
    assert _counts(context)["source_files"] == 1
    assert _counts(context)["documents"] == 1
    assert _original_files(context) == [first_stored]
    events = context.jobs.list_events(actor, running.id)
    assert events[-1].outcome == "cancelled"


# -- folders and resume --------------------------------------------------
def test_import_folder_imports_supported_files(context, actor, tmp_path):
    folder = tmp_path / "pile"
    folder.mkdir()
    make_pdf(folder / "a.pdf", pages=1)
    make_png(folder / "b.png", color="green")
    (folder / "notes.txt").write_text("skip me", encoding="utf-8")
    sub = folder / "sub"
    sub.mkdir()
    make_pdf(sub / "c.pdf", pages=1)

    jobs = context.ingest.import_folder(actor, str(folder))

    assert len(jobs) == 2
    assert all(job.status == "done" for job in jobs)
    assert all(job.source == "folder" for job in jobs)
    assert _counts(context)["source_files"] == 2

    with pytest.raises(ValidationError) as exc:
        context.ingest.import_folder(actor, str(tmp_path / "missing"))
    assert exc.value.message == strings.t("error_folder_missing")


def test_resume_unfinished_jobs(context, actor, operator, tmp_path):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=2)
    pending = context.jobs.create_job(SYSTEM_ACTOR, "import", str(pdf))

    with pytest.raises(PermissionDenied):
        context.ingest.resume_unfinished_jobs(operator)

    resumed = context.ingest.resume_unfinished_jobs(actor)
    assert [job.id for job in resumed] == [pending.id]
    assert resumed[0].status == "done"
    assert resumed[0].document_id is not None
    assert context.jobs.list_unfinished(actor) == []
    assert _counts(context)["source_files"] == 1

    # A job whose source file is gone fails with a plain message.
    missing = context.jobs.create_job(SYSTEM_ACTOR, "import", str(tmp_path / "gone.pdf"))
    failed = context.ingest.resume_unfinished_jobs(SYSTEM_ACTOR)
    assert [job.id for job in failed] == [missing.id]
    assert failed[0].status == "failed"
    assert failed[0].message == strings.t("error_source_missing")

    # Resuming a job that was already recorded does not duplicate rows.
    with context.db.session_factory.begin() as session:
        db_job = session.get(IngestJob, pending.id)
        db_job.status = "running"
    before = _counts(context)
    again = context.ingest.resume_unfinished_jobs(actor)
    assert again[0].status == "done"
    assert _counts(context)["source_files"] == 1
    assert _counts(context)["documents"] == 1
    assert _counts(context)["document_files"] == before["document_files"]
    assert _counts(context)["pages"] == before["pages"]


# -- permissions ---------------------------------------------------------
def test_permissions_for_ingest(context, actor, operator, tmp_path):
    pdf = make_pdf(tmp_path / "letter.pdf", pages=1)
    job = context.ingest.import_file(operator, str(pdf))
    assert job.status == "done"
    assert context.ingest.get_job(operator, job.id).id == job.id
    assert context.ingest.list_jobs(operator)[0].id == job.id
    assert context.ingest.verify_source_file(operator, job.source_file_id) is True

    # The system actor may import from the watched folder but may not cancel.
    watched = make_pdf(tmp_path / "watched.pdf", pages=1)
    system_job = context.ingest.import_file(SYSTEM_ACTOR, str(watched), source="folder")
    assert system_job.status == "done"
    with pytest.raises(PermissionDenied):
        context.ingest.cancel_job(SYSTEM_ACTOR, system_job.id)

    # An operator may cancel an import job.
    pending = context.jobs.create_job(operator, "import", "incoming/x.pdf")
    context.ingest.cancel_job(operator, pending.id)
    assert context.ingest.get_job(operator, pending.id).status == "cancelled"

