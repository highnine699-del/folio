"""Phase 3 review and archive tests: suggestions, permissions, folder tree."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from file_factory import make_pdf
from sqlalchemy.exc import SQLAlchemyError

from app import strings
from app.db.models import (
    AuditLog,
    Document,
    DocumentFile,
    ProvenanceLog,
)
from app.errors import FolioError, NotFoundError, PermissionDenied, ValidationError
from app.security.permissions import SYSTEM_ACTOR


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _import(context, actor, tmp_path, name="fees.pdf", text="Fee Payment Receipt 12/03/2026 Accounts"):
    pdf = make_pdf(tmp_path / name, pages=1, text=text)
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    assert job.document_id is not None
    return job


def _archive_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file())


def _provenance(context, document_id, stage):
    with context.db.session() as session:
        return (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == document_id)
            .filter(ProvenanceLog.stage == stage)
            .order_by(ProvenanceLog.id)
            .all()
        )


# -- suggestions on import ----------------------------------------------
def test_import_suggests_name_folder_and_date(context, boss, tmp_path):
    job = _import(context, boss, tmp_path)

    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "SUGGESTED"
        assert document.doc_type == "Receipt"
        assert document.department == "Accounts"
        assert document.doc_date == "2026-03-12"
        assert document.folder_path == "Accounts/2026/Receipt"
        assert document.title is not None and document.title != ""

    rows = _provenance(context, job.document_id, "suggested")
    assert len(rows) == 1
    detail = json.loads(rows[0].detail_json)
    assert detail["source"] == "rules"
    assert detail["folder_path"] == "Accounts/2026/Receipt"
    assert detail["file_name"].startswith("Accounts_Receipt_20260312_")
    assert 0.0 < detail["confidence"] <= 1.0
    assert job.message == strings.t("suggest_done_message")


def test_ai_provider_setting_none_keeps_rules_and_other_names_keep_rules(
    context, boss, tmp_path
):
    from app.ai.providers import UnavailableProvider, create_provider

    assert create_provider("none").name == "none"
    assert create_provider("ollama").name == "ollama"
    assert isinstance(create_provider("unknown-provider"), UnavailableProvider)


# -- review item ---------------------------------------------------------
def test_open_review_moves_document_to_awaiting_review_and_audits(
    context, boss, operator, tmp_path
):
    job = _import(context, boss, tmp_path)

    item = context.review.get_review_item(operator, job.document_id)
    assert item.document_id == job.document_id
    assert item.status == "AWAITING_REVIEW"
    assert item.department == "Accounts"
    assert item.doc_type == "Receipt"
    assert item.folder_path == "Accounts/2026/Receipt"
    assert item.file_name.startswith("Accounts_Receipt_20260312_")
    assert len(item.pages) == 1
    assert item.pages[0].render_path and Path(item.pages[0].render_path).is_file()
    assert item.pages[0].selected_ocr in ("original", "enhanced")
    assert item.archive_path is None

    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "AWAITING_REVIEW"
        audits = (
            session.query(AuditLog)
            .filter(AuditLog.action == "open_review")
            .all()
        )
        assert len(audits) == 1
        assert audits[0].event_class == "read"
        assert audits[0].user_id == operator.user_id
    assert len(_provenance(context, job.document_id, "awaiting_review")) == 1

    # Opening again does not add a second awaiting_review row.
    context.review.get_review_item(operator, job.document_id)
    assert len(_provenance(context, job.document_id, "awaiting_review")) == 1


def test_review_item_refuses_documents_not_ready(context, boss, tmp_path):
    job = _import(context, boss, tmp_path)
    with context.db.session_factory.begin() as session:
        document = session.get(Document, job.document_id)
        document.status = "RECEIVED"
    with pytest.raises(ValidationError) as exc:
        context.review.get_review_item(boss, job.document_id)
    assert exc.value.message == strings.t("error_review_not_ready")
    with pytest.raises(NotFoundError):
        context.review.get_review_item(boss, 99999)


# -- editing suggestions -------------------------------------------------
def test_update_suggestions_changes_folder_and_file_name(
    context, boss, operator, tmp_path
):
    job = _import(context, boss, tmp_path)
    context.review.update_suggestions(
        operator,
        job.document_id,
        {
            "title": "School Fees Receipt",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-04-12",
        },
    )
    item = context.review.get_review_item(operator, job.document_id)
    assert item.title == "School Fees Receipt"
    assert item.folder_path == "Accounts/2026/Receipt"
    assert item.file_name == "Accounts_Receipt_20260412_School_Fees_Receipt.pdf"
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.title == "School Fees Receipt"
        assert document.doc_date == "2026-04-12"
        assert document.folder_path == "Accounts/2026/Receipt"
        assert document.status == "AWAITING_REVIEW"
        actions = [row.action for row in session.query(AuditLog).all()]
        assert "update_suggestions" in actions
    edited = _provenance(context, job.document_id, "review_edited")
    assert len(edited) == 1
    detail = json.loads(edited[-1].detail_json)
    assert detail["edited_by"] == "Olu Operator"
    assert detail["file_name"] == "Accounts_Receipt_20260412_School_Fees_Receipt.pdf"


def test_update_suggestions_checks_fields_with_plain_messages(
    context, boss, tmp_path
):
    job = _import(context, boss, tmp_path)
    with pytest.raises(ValidationError) as exc:
        context.review.update_suggestions(
            boss, job.document_id, {"doc_date": "12/03/2026"}
        )
    assert exc.value.message == strings.t("error_date_format")
    with pytest.raises(ValidationError) as exc:
        context.review.update_suggestions(boss, job.document_id, {"title": "   "})
    assert exc.value.message == strings.t("error_field_required", field=t("review_title"))
    with pytest.raises(ValidationError) as exc:
        context.review.update_suggestions(boss, job.document_id, {})
    assert "fill in" in exc.value.message
    # Partial edits keep the other fields.
    context.review.update_suggestions(boss, job.document_id, {"department": "Registrar"})
    item = context.review.get_review_item(boss, job.document_id)
    assert item.department == "Registrar"
    assert item.doc_type == "Receipt"
    assert item.folder_path == "Registrar/2026/Receipt"


# -- choosing OCR text ---------------------------------------------------
def test_select_ocr_variant_switches_and_records_provenance(context, boss, operator, tmp_path):
    job = _import(context, boss, tmp_path)
    item = context.review.get_review_item(operator, job.document_id)
    page = item.pages[0]
    other = "original" if page.selected_ocr == "enhanced" else "enhanced"
    context.review.select_ocr_variant(operator, page.page_id, other)
    item = context.review.get_review_item(operator, job.document_id)
    assert item.pages[0].selected_ocr == other
    rows = _provenance(context, job.document_id, "ocr_selected")
    assert len(rows) == 1
    detail = json.loads(rows[0].detail_json)
    assert detail["variant"] == other
    assert detail["chosen_by"] == "Olu Operator"

    with pytest.raises(ValidationError):
        context.review.select_ocr_variant(operator, page.page_id, "other")
    with pytest.raises(NotFoundError):
        context.review.select_ocr_variant(operator, 99999, "original")


# -- approval and archive ------------------------------------------------
def test_operator_cannot_approve(context, boss, operator, tmp_path):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    job = _import(context, boss, tmp_path)
    context.review.get_review_item(operator, job.document_id)

    with pytest.raises(PermissionDenied) as exc:
        context.review.approve(operator, job.document_id)
    assert exc.value.message == strings.t("error_supervisor_required")
    with pytest.raises(PermissionDenied):
        context.archive.archive(operator, job.document_id)
    assert _archive_files(archive_root) == []
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "AWAITING_REVIEW"
        assert document.confirmed_by is None
    assert _provenance(context, job.document_id, "archived") == []


def test_supervisor_approval_writes_archive_file_and_records_in_one_transaction(
    context, boss, operator, tmp_path
):
    archive_root = tmp_path / "chosen archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    job = _import(context, boss, tmp_path)
    context.review.update_suggestions(
        boss,
        job.document_id,
        {
            "title": "School Fees Receipt",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-04-12",
        },
    )
    context.review.get_review_item(operator, job.document_id)

    result = context.review.approve(boss, job.document_id)

    assert result.document_id == job.document_id
    assert result.folder_path == "Accounts/2026/Receipt"
    assert result.file_name == "Accounts_Receipt_20260412_School_Fees_Receipt.pdf"
    assert result.archive_path == (
        "Accounts/2026/Receipt/Accounts_Receipt_20260412_School_Fees_Receipt.pdf"
    )
    archived_file = archive_root / result.archive_path
    assert archived_file.is_file()
    assert _archive_files(archive_root) == [archived_file]

    # The archived PDF opens and is searchable.
    import pymupdf

    doc = pymupdf.open(str(archived_file))
    try:
        assert doc.page_count == 1
        assert "Receipt" in doc[0].get_text() or "Accounts" in doc[0].get_text()
    finally:
        doc.close()

    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "ARCHIVED"
        assert document.folder_path == "Accounts/2026/Receipt"
        assert document.confirmed_by == boss.user_id
        assert document.confirmed_at is not None
        searchable = (
            session.query(DocumentFile)
            .filter(DocumentFile.file_role == "searchable_pdf")
            .one()
        )
        assert searchable.sha256 == result.sha256
        audits = (
            session.query(AuditLog)
            .filter(AuditLog.action == "approve_document")
            .all()
        )
        assert len(audits) == 1
        assert audits[0].event_class == "change"
        assert audits[0].target == result.archive_path
        assert audits[0].user_id == boss.user_id

    archived_rows = _provenance(context, job.document_id, "archived")
    assert len(archived_rows) == 1
    detail = json.loads(archived_rows[0].detail_json)
    assert detail["archive_path"] == result.archive_path
    assert detail["approved_by"] == "Ada Boss"
    assert detail["page_inputs"][0]["selected_ocr"] in ("original", "enhanced")
    assert detail["sha256"] == result.sha256

    item = context.review.get_review_item(boss, job.document_id)
    assert item.status == "ARCHIVED"
    assert item.archive_path == result.archive_path
    # An archived document cannot be changed or archived again.
    with pytest.raises(ValidationError) as exc:
        context.review.approve(boss, job.document_id)
    assert exc.value.message == strings.t("error_review_finished")
    with pytest.raises(ValidationError) as exc:
        context.review.update_suggestions(boss, job.document_id, {"title": "Changed"})
    assert exc.value.message == strings.t("error_review_finished")
    with pytest.raises(ValidationError) as exc:
        context.review.reject(boss, job.document_id, "late")
    assert exc.value.message == strings.t("error_review_finished")
    with pytest.raises(ValidationError):
        context.review.select_ocr_variant(boss, item.pages[0].page_id, "original")


def test_two_documents_with_the_same_name_both_archive_safely(context, boss, tmp_path):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    fields = {
        "title": "School Fees Receipt",
        "doc_type": "Receipt",
        "department": "Accounts",
        "doc_date": "2026-04-12",
    }
    first = _import(context, boss, tmp_path, "one.pdf", text="Fee Receipt first 12/03/2026 Accounts")
    context.review.update_suggestions(boss, first.document_id, fields)
    result_one = context.review.approve(boss, first.document_id)

    second = _import(context, boss, tmp_path, "two.pdf", text="Fee Receipt second 12/03/2026 Accounts")
    context.review.update_suggestions(boss, second.document_id, fields)
    result_two = context.review.approve(boss, second.document_id)

    assert result_one.file_name == "Accounts_Receipt_20260412_School_Fees_Receipt.pdf"
    assert result_two.file_name == "Accounts_Receipt_20260412_School_Fees_Receipt_2.pdf"
    first_file = archive_root / result_one.archive_path
    second_file = archive_root / result_two.archive_path
    assert first_file.is_file() and second_file.is_file()
    assert first_file.read_bytes() != second_file.read_bytes()
    assert result_one.sha256 != result_two.sha256

    # A third copy gets _3, and an existing file at the next name is never overwritten.
    third = _import(context, boss, tmp_path, "three.pdf", text="Fee Receipt third 12/03/2026 Accounts")
    context.review.update_suggestions(boss, third.document_id, fields)
    result_three = context.review.approve(boss, third.document_id)
    assert result_three.file_name == "Accounts_Receipt_20260412_School_Fees_Receipt_3.pdf"

    # Pre-existing files are left untouched.
    clash_dir = archive_root / "Accounts/2026/Receipt"
    keep = clash_dir / "Accounts_Receipt_20260412_School_Fees_Receipt_4.pdf"
    keep.write_bytes(b"keep me")
    fourth = _import(context, boss, tmp_path, "four.pdf", text="Fee Receipt fourth 12/03/2026 Accounts")
    context.review.update_suggestions(boss, fourth.document_id, fields)
    result_four = context.review.approve(boss, fourth.document_id)
    assert result_four.file_name == "Accounts_Receipt_20260412_School_Fees_Receipt_5.pdf"
    assert keep.read_bytes() == b"keep me"
    assert len(_archive_files(archive_root)) == 5


def test_approval_failure_halfway_leaves_no_archive_row_and_no_stray_file(
    context, boss, tmp_path, monkeypatch
):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    job = _import(context, boss, tmp_path)
    context.review.get_review_item(boss, job.document_id)

    def boom(**_kwargs):
        raise SQLAlchemyError("simulated failure after the file copy")

    monkeypatch.setattr(context.archive, "_write_records", boom)
    with pytest.raises(FolioError) as exc:
        context.review.approve(boss, job.document_id)
    assert exc.value.message == strings.t("error_archive_failed")
    assert exc.value.retryable is True

    assert _archive_files(archive_root) == []
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "AWAITING_REVIEW"
        assert document.confirmed_by is None
        assert document.folder_path == "Accounts/2026/Receipt"
        approve_rows = (
            session.query(AuditLog)
            .filter(AuditLog.action == "approve_document")
            .all()
        )
        assert approve_rows == []
    assert _provenance(context, job.document_id, "archived") == []

    # After the fault is gone the same approval works.
    monkeypatch.undo()
    result = context.review.approve(boss, job.document_id)
    assert (archive_root / result.archive_path).is_file()
    with context.db.session() as session:
        assert session.get(Document, job.document_id).status == "ARCHIVED"


def test_archive_refuses_when_the_stored_original_changed(context, boss, tmp_path):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    job = _import(context, boss, tmp_path)
    context.review.get_review_item(boss, job.document_id)
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        from app.db.models import SourceFile

        original_rel = session.query(SourceFile).one().original_path
    stored = context.config.data_root / original_rel
    stored.chmod(0o644)
    stored.write_bytes(b"changed bytes")

    with pytest.raises(ValidationError) as exc:
        context.review.approve(boss, job.document_id)
    assert exc.value.message == strings.t("error_original_changed")
    assert _archive_files(archive_root) == []
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "AWAITING_REVIEW"


# -- reject path ---------------------------------------------------------
def test_reject_records_reason_and_blocks_archive(context, boss, operator, tmp_path):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    job = _import(context, boss, tmp_path)
    context.review.get_review_item(operator, job.document_id)

    with pytest.raises(ValidationError) as exc:
        context.review.reject(operator, job.document_id, "   ")
    assert exc.value.message == strings.t("error_reason_required")

    context.review.reject(operator, job.document_id, "Wrong person on this receipt")
    item = context.review.get_review_item(operator, job.document_id)
    assert item.status == "REJECTED"
    rows = _provenance(context, job.document_id, "rejected")
    assert len(rows) == 1
    detail = json.loads(rows[0].detail_json)
    assert detail["reason"] == "Wrong person on this receipt"
    assert detail["rejected_by"] == "Olu Operator"
    with context.db.session() as session:
        audits = (
            session.query(AuditLog)
            .filter(AuditLog.action == "reject_document")
            .all()
        )
        assert len(audits) == 1
        # Nothing is deleted: the original record stays.
        assert session.query(DocumentFile).count() == 3
    with pytest.raises(ValidationError):
        context.review.approve(boss, job.document_id)
    assert _archive_files(archive_root) == []


# -- permissions ---------------------------------------------------------
def test_review_permissions_for_system_actor(context, boss, tmp_path):
    job = _import(context, boss, tmp_path)
    with pytest.raises(PermissionDenied):
        context.review.get_review_item(SYSTEM_ACTOR, job.document_id)
    with pytest.raises(PermissionDenied):
        context.review.update_suggestions(SYSTEM_ACTOR, job.document_id, {"title": "X"})
    with pytest.raises(PermissionDenied):
        context.review.reject(SYSTEM_ACTOR, job.document_id, "no")
    with pytest.raises(PermissionDenied):
        context.review.approve(SYSTEM_ACTOR, job.document_id)
    assert context.archive is not None


def t(key: str, **kwargs: object) -> str:
    return strings.t(key, **kwargs)
