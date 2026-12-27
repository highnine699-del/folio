"""RetentionService tests: preview, recycle folder, redaction and audit."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from file_factory import make_pdf

from app import strings
from app.db.models import AuditLog, Document, ProvenanceLog
from app.errors import PermissionDenied, ValidationError
from app.security.permissions import SYSTEM_ACTOR


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _import(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "fees.pdf", pages=1, text="Fee Payment Receipt Accounts 12/03/2026")
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    return job


def test_preview_lists_files_and_needs_supervisor(context, boss, operator, tmp_path):
    job = _import(context, boss, tmp_path)
    archive = context.review.approve(boss, job.document_id)
    plan = context.retention.preview_removal(boss, job.document_id)
    roles = {item.role for item in plan.files}
    assert "archive" in roles
    assert "original" in roles
    assert "page_render" in roles
    assert plan.total_bytes > 0
    assert not plan.already_removed
    assert archive.archive_path
    with pytest.raises(PermissionDenied):
        context.retention.preview_removal(operator, job.document_id)
    with pytest.raises(PermissionDenied):
        context.retention.remove_document_files(operator, job.document_id, "lawful request")


def test_remove_moves_files_to_recycle_and_redacts(context, boss, tmp_path):
    job = _import(context, boss, tmp_path)
    archive = context.review.approve(boss, job.document_id)
    value = context.settings.get(SYSTEM_ACTOR, "archive_root")
    archive_root = Path(value) if value else context.config.archive_dir
    archive_file = archive_root / archive.archive_path
    assert archive_file.is_file()

    with pytest.raises(ValidationError) as exc:
        context.retention.remove_document_files(boss, job.document_id, "  ")
    assert exc.value.message == strings.t("error_retention_reason")

    plan = context.retention.remove_document_files(boss, job.document_id, "lawful request")
    assert plan.already_removed
    assert not archive_file.exists()

    # Moved to the recycle folder with a manifest.
    recycle = context.config.recycle_dir
    folders = [p for p in recycle.iterdir() if p.is_dir()]
    assert len(folders) == 1
    manifest = json.loads((folders[0] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == "lawful request"
    assert manifest["document_id"] == job.document_id
    assert manifest["files"]

    # Record is redacted; history and the audit row stay.
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.title is None
        assert document.department is None
        assert document.folder_path is None
        removed = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == job.document_id)
            .filter(ProvenanceLog.stage == "removed")
            .one()
        )
        detail = json.loads(removed.detail_json)
        assert detail["removed_by"] == "Ada Boss"
        audit = (
            session.query(AuditLog)
            .filter(AuditLog.action == "remove_document_files")
            .one()
        )
        assert audit.event_class == "admin"
        assert audit.target == f"document:{job.document_id}"

    # Search no longer finds the page and the viewer refuses it.
    assert context.search.search(boss, "receipt", None) == []
    with pytest.raises(ValidationError) as view_exc:
        context.search.get_document(boss, job.document_id)
    assert view_exc.value.message == strings.t("error_document_removed")

    # A second removal is refused with a plain message.
    with pytest.raises(ValidationError) as again:
        context.retention.remove_document_files(boss, job.document_id, "again")
    assert again.value.message == strings.t("retention_already_removed")


def test_shared_original_is_kept_for_another_document(context, boss, tmp_path):
    pdf = make_pdf(tmp_path / "pile.pdf", pages=2, text="Fee Payment Receipt Accounts 12/03/2026")
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    doc_id = job.document_id
    # Split into two documents sharing the same source file.
    results = context.split.apply_split(boss, doc_id, [(1, 1), (2, 2)])
    assert len(results) == 2
    other_id = results[1].document_id
    with context.db.session() as session:
        document = session.get(Document, doc_id)
        assert document.status in ("SUGGESTED", "AWAITING_REVIEW")

    plan = context.retention.preview_removal(boss, doc_id)
    assert "original" not in {item.role for item in plan.files}
    assert plan.shared_files_kept

    context.retention.remove_document_files(boss, doc_id, "duplicate")
    with context.db.session() as session:
        other = session.get(Document, other_id)
        assert other.title is not None
        from app.db.models import SourceFile

        source = session.query(SourceFile).first()
        assert source is not None
        assert (context.config.data_root / source.original_path).is_file()


def _page_cache_entries(context, document_id):
    from app.db.models import DocumentFile
    from app.pipeline import ocr

    with context.db.session() as session:
        rows = (
            session.query(DocumentFile.file_path)
            .filter(DocumentFile.document_id == document_id)
            .filter(DocumentFile.file_role.in_(("page_render", "page_enhanced")))
            .all()
        )
    cache_dir = ocr.page_cache_dir(context.config.data_root)
    entries = []
    for (file_path,) in rows:
        image_path = (context.config.data_root / file_path).resolve()
        entry = ocr.page_cache_entry(cache_dir, image_path, "eng")
        if entry.is_file():
            entries.append(entry)
    return entries


def test_remove_clears_the_cached_page_pdfs_of_that_document(context, boss, tmp_path):
    first_pdf = make_pdf(
        tmp_path / "fees.pdf", pages=1, text="Fee Payment Receipt Accounts 12/03/2026"
    )
    second_pdf = make_pdf(
        tmp_path / "memo.pdf", pages=1, text="Registrar Memorandum 2026"
    )
    first = context.ingest.import_file(boss, str(first_pdf))
    second = context.ingest.import_file(boss, str(second_pdf))
    assert first.status == "done" and second.status == "done"
    first_entries = _page_cache_entries(context, first.document_id)
    second_entries = _page_cache_entries(context, second.document_id)
    assert len(first_entries) == 1
    assert len(second_entries) == 1

    context.retention.remove_document_files(boss, first.document_id, "lawful request")

    assert not any(entry.exists() for entry in first_entries)
    assert second_entries[0].is_file()
