"""Phase 10 splitting tests: proposal signals and the 16.7A transaction."""

from __future__ import annotations

import json

import pytest

from app import strings
from app.db.models import (
    Document,
    DocumentFile,
    DocumentSourceRange,
    JobDocument,
    Page,
    ProvenanceLog,
    SourceFile,
)
from app.errors import PermissionDenied, ValidationError


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _mixed_pdf(context, actor, tmp_path):
    """Three pages: a receipt, a blank separator page, and a letter."""
    import pymupdf

    doc = pymupdf.open()
    texts = [
        "Fee Payment Receipt Accounts 12/03/2026",
        "",
        "Letter to the Registrar 15/03/2026 Dear Sir",
    ]
    for text in texts:
        page = doc.new_page(width=300, height=200)
        if text:
            page.insert_text((20, 70), text, fontsize=12)
    path = tmp_path / "pile.pdf"
    doc.save(str(path))
    doc.close()
    job = context.ingest.import_file(actor, str(path))
    assert job.status == "done"
    return job


def test_propose_split_finds_blank_separator(context, boss, tmp_path):
    job = _mixed_pdf(context, boss, tmp_path)
    proposal = context.split.propose_split(boss, job.document_id)
    assert proposal.page_count == 3
    ranges = [(item.start_page, item.end_page) for item in proposal.ranges]
    assert ranges == [(1, 2), (3, 3)]
    assert proposal.ranges[1].signal == "blank"


def test_apply_split_rewrites_ranges_pages_files_and_jobs(context, boss, tmp_path):
    job = _mixed_pdf(context, boss, tmp_path)
    provisional_id = job.document_id
    with context.db.session() as session:
        source = session.query(SourceFile).one()
        original_path = context.config.data_root / source.original_path
        original_bytes = original_path.read_bytes()
        source_sha = source.sha256

    results = context.split.apply_split(boss, provisional_id, [(1, 2), (3, 3)])
    assert next(r.document_id for r in results) == provisional_id
    assert len(results) == 2
    new_id = results[1].document_id
    assert new_id != provisional_id

    with context.db.session() as session:
        first = session.get(Document, provisional_id)
        second = session.get(Document, new_id)
        assert first.status in ("SUGGESTED", "AWAITING_REVIEW")
        assert second.status == first.status
        assert second.title
        # Source file and hash untouched.
        source = session.query(SourceFile).one()
        assert source.sha256 == source_sha
        assert original_path.read_bytes() == original_bytes
        # Ranges rewritten.
        ranges = (
            session.query(DocumentSourceRange)
            .filter(DocumentSourceRange.document_id.in_([provisional_id, new_id]))
            .order_by(DocumentSourceRange.start_page)
            .all()
        )
        assert [(r.document_id, r.start_page, r.end_page) for r in ranges] == [
            (provisional_id, 1, 2),
            (new_id, 3, 3),
        ]
        # Pages re-pointed and renumbered.
        first_pages = (
            session.query(Page)
            .filter(Page.document_id == provisional_id)
            .order_by(Page.page_no)
            .all()
        )
        second_pages = (
            session.query(Page)
            .filter(Page.document_id == new_id)
            .order_by(Page.page_no)
            .all()
        )
        assert [(p.page_no, p.source_page_no) for p in first_pages] == [(1, 1), (2, 2)]
        assert [(p.page_no, p.source_page_no) for p in second_pages] == [(1, 3)]
        # Page-level files re-pointed.
        moved_files = (
            session.query(DocumentFile)
            .filter(DocumentFile.page_id == second_pages[0].id)
            .all()
        )
        assert moved_files
        assert all(row.document_id == new_id for row in moved_files)
        # Jobs linked to both documents.
        job_links = (
            session.query(JobDocument)
            .filter(JobDocument.document_id.in_([provisional_id, new_id]))
            .all()
        )
        assert {(row.job_id, row.document_id) for row in job_links} >= {
            (job.id, provisional_id),
            (job.id, new_id),
        }
        # Provenance row for every resulting document.
        for doc_id in (provisional_id, new_id):
            rows = (
                session.query(ProvenanceLog)
                .filter(ProvenanceLog.document_id == doc_id)
                .filter(ProvenanceLog.stage == "split")
                .all()
            )
            assert rows
            detail = json.loads(rows[-1].detail_json)
            assert detail["split_from"] == provisional_id

    # Audit row written.
    events = context.audit.list_events(boss)
    assert any(event.action == "split_document" for event in events)


def test_split_allowed_until_approved(context, boss, tmp_path):
    job = _mixed_pdf(context, boss, tmp_path)
    # Re-split is allowed before approval.
    first = context.split.apply_split(boss, job.document_id, [(1, 2), (3, 3)])
    new_id = first[1].document_id
    again = context.split.apply_split(boss, job.document_id, [(1, 1), (2, 2)])
    assert len(again) == 2
    # An approved document is refused.
    context.review.approve(boss, new_id)
    with pytest.raises(ValidationError) as exc:
        context.split.apply_split(boss, new_id, [(1, 1)])
    assert exc.value.message == strings.t("split_already_archived")


def test_split_validation_errors(context, boss, tmp_path):
    job = _mixed_pdf(context, boss, tmp_path)
    with pytest.raises(ValidationError) as exc:
        context.split.apply_split(boss, job.document_id, [(1, 5)])
    assert exc.value.message == strings.t("split_invalid_ranges")
    with pytest.raises(ValidationError) as gap:
        context.split.apply_split(boss, job.document_id, [(1, 1), (3, 3)])
    assert gap.value.message == strings.t("split_invalid_ranges")
    # One range covering all pages is a no-op.
    same = context.split.apply_split(boss, job.document_id, [(1, 3)])
    assert [item.document_id for item in same] == [job.document_id]


def test_operator_can_split_but_system_cannot(context, boss, operator, tmp_path):
    job = _mixed_pdf(context, operator, tmp_path)
    proposal = context.split.propose_split(operator, job.document_id)
    assert len(proposal.ranges) >= 1
    results = context.split.apply_split(operator, job.document_id, [(1, 2), (3, 3)])
    assert len(results) == 2
    from app.security.permissions import SYSTEM_ACTOR

    with pytest.raises(PermissionDenied):
        context.split.propose_split(SYSTEM_ACTOR, job.document_id)
