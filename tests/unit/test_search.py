"""Phase 4 search and viewing service tests: FTS index, filters, audit, rebuild."""

from __future__ import annotations

import time

import pytest
from sqlalchemy import text

from app import strings
from app.db.models import AuditLog, Document, Page
from app.errors import FolioError, NotFoundError, PermissionDenied, ValidationError
from app.security.permissions import SYSTEM_ACTOR
from app.services.search_index import (
    MARK_CLOSE,
    MARK_OPEN,
    match_expression,
    plain_snippet,
    snippet_html,
)
from app.services.search_service import SearchFilters


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _make_pages_pdf(path, page_texts):
    import pymupdf

    doc = pymupdf.open()
    for page_text in page_texts:
        page = doc.new_page(width=300, height=200)
        page.insert_text((24, 70), page_text, fontsize=14)
    doc.save(str(path))
    doc.close()
    return path


def _archive(context, actor, tmp_path, page_texts, *, name, fields):
    pdf = _make_pages_pdf(tmp_path / name, page_texts)
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    context.review.update_suggestions(actor, job.document_id, fields)
    result = context.review.approve(actor, job.document_id)
    return job.document_id, result


def _fts_rows(context) -> list[tuple[int, str]]:
    with context.db.session() as session:
        return [tuple(row) for row in session.execute(text("SELECT rowid, text FROM pages_fts ORDER BY rowid"))]


def _audit_actions(context) -> list[str]:
    with context.db.session() as session:
        return [row.action for row in session.query(AuditLog).all()]


# -- index written on archive --------------------------------------------
def test_archive_indexes_each_page_with_the_chosen_ocr_text(context, boss, tmp_path):
    document_id, _result = _archive(
        context,
        boss,
        tmp_path,
        ["Accounts invoice one", "Delivery note two", "Mango payment 12/03/2026"],
        name="three.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    rows = _fts_rows(context)
    with context.db.session() as session:
        page_ids = [
            row.id
            for row in session.query(Page)
            .filter(Page.document_id == document_id)
            .order_by(Page.page_no)
            .all()
        ]
    assert [row[0] for row in rows] == page_ids
    assert len(rows) == 3
    assert "Mango" in rows[2][1]


def test_search_finds_the_word_on_page_three(context, boss, operator, tmp_path):
    document_id, result = _archive(
        context,
        boss,
        tmp_path,
        ["Accounts invoice one", "Delivery note two", "Mango payment 12/03/2026"],
        name="three.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    hits = context.search.search(operator, "Mango")
    assert len(hits) == 1
    hit = hits[0]
    assert hit.document_id == document_id
    assert hit.page_no == 3
    assert hit.title == "Mango Payment"
    assert hit.department == "Accounts"
    assert hit.doc_type == "Receipt"
    assert hit.doc_date == "2026-03-12"
    assert "Mango" in hit.snippet
    assert MARK_OPEN not in hit.snippet and MARK_CLOSE not in hit.snippet
    assert "<b><u>Mango</u></b>" in hit.snippet_html
    assert result.archive_path.endswith(".pdf")
    # A word that is not there gives no hits.
    assert context.search.search(operator, "Zebra") == []


def test_search_only_returns_archived_documents(context, boss, tmp_path):
    pdf = _make_pages_pdf(tmp_path / "suggested.pdf", ["Mango waiting for review"])
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    assert context.search.search(boss, "Mango") == []
    context.review.approve(boss, job.document_id)
    assert len(context.search.search(boss, "Mango")) == 1


def test_search_does_not_write_audit_rows(context, boss, operator, tmp_path):
    _archive(
        context,
        boss,
        tmp_path,
        ["Mango payment 12/03/2026"],
        name="audit.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    before = len(_audit_actions(context))
    hits = context.search.search(operator, "Mango")
    assert hits
    assert len(_audit_actions(context)) == before
    assert "Mango" not in " ".join(_audit_actions(context))


# -- filters -------------------------------------------------------------
def test_search_filters_and_filter_options(context, boss, tmp_path):
    _archive(
        context,
        boss,
        tmp_path,
        ["Invoice Mango Accounts 2026"],
        name="one.pdf",
        fields={
            "title": "Accounts Invoice",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    _archive(
        context,
        boss,
        tmp_path,
        ["Invoice Mango Registrar 2025"],
        name="two.pdf",
        fields={
            "title": "Registrar Invoice",
            "doc_type": "Letter",
            "department": "Registrar",
            "doc_date": "2025-11-02",
        },
    )
    options = context.search.list_filters(boss)
    assert options.departments == ("Accounts", "Registrar")
    assert options.doc_types == ("Letter", "Receipt")
    assert options.years == ("2026", "2025")

    assert len(context.search.search(boss, "Invoice")) == 2
    assert len(context.search.search(boss, "Invoice", SearchFilters(department="Accounts"))) == 1
    assert len(context.search.search(boss, "Invoice", SearchFilters(year="2025"))) == 1
    assert len(context.search.search(boss, "Invoice", SearchFilters(doc_type="Letter"))) == 1
    assert (
        context.search.search(
            boss,
            "Invoice",
            SearchFilters(department="Accounts", year="2026", doc_type="Receipt"),
        )[0].department
        == "Accounts"
    )
    assert context.search.search(boss, "Invoice", SearchFilters(department="Registrar", year="2026")) == []
    # "All" and empty values count as no filter.
    assert len(context.search.search(boss, "Invoice", SearchFilters(department="All", year="", doc_type=None))) == 2
    # An unknown filter never breaks the query.
    assert context.search.search(boss, "Invoice", SearchFilters(department="' OR 1=1 --")) == []


# -- query safety --------------------------------------------------------
def test_punctuation_and_fts_syntax_never_raise(context, boss, tmp_path):
    _archive(
        context,
        boss,
        tmp_path,
        ["Mango payment 12/03/2026"],
        name="safe.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    odd_queries = [
        "",
        "   ",
        '"',
        '""',
        "***",
        "AND",
        "OR",
        "NOT",
        "NEAR(",
        "( )",
        "mango\" OR 1=1 --",
        "'; DROP TABLE pages_fts; --",
        "mango?",
        "MANGO!!!",
        "-mango +payment",
        "mango payment",
    ]
    for query in odd_queries:
        hits = context.search.search(boss, query)
        assert isinstance(hits, list)
    assert len(context.search.search(boss, "mango?")) == 1
    assert len(context.search.search(boss, "MANGO payment")) == 1
    # The index still works after every odd query.
    assert len(context.search.search(boss, "Mango")) == 1
    assert match_expression("") is None
    assert match_expression(' " OR x') == '"OR" "x"'
    assert match_expression("a" * 200) is not None
    assert len(match_expression(" ".join(f"w{i}" for i in range(100))).split()) == 24
    assert plain_snippet(f"a{MARK_OPEN}b{MARK_CLOSE}c") == "abc"
    assert snippet_html("<x>" + MARK_OPEN + "y" + MARK_CLOSE) == "&lt;x&gt;<b><u>y</u></b>"


# -- speed ---------------------------------------------------------------
def test_search_over_one_thousand_pages_is_fast(context, boss):
    with context.db.session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO source_files (id, sha256, original_path, page_count, imported_at) "
                "VALUES (1, 'sha-bulk', 'originals/bulk.pdf', 1000, '2026-12-20T00:00:00+00:00')"
            )
        )
        session.execute(
            text(
                "INSERT INTO documents (id, title, doc_type, department, doc_date, folder_path, status, created_at) "
                "VALUES (1, 'Bulk', 'Receipt', 'Accounts', '2026-03-12', 'Accounts/2026/Receipt', 'ARCHIVED', "
                "'2026-12-20T00:00:00+00:00')"
            )
        )
        page_rows = []
        fts_rows = []
        for number in range(1, 1001):
            page_rows.append(
                {
                    "id": number,
                    "document_id": 1,
                    "page_no": number,
                    "source_file_id": 1,
                    "source_page_no": number,
                }
            )
            body = "Accounts invoice regular text " + ("filler words " * 180)
            if number == 777:
                body += "needle"
            fts_rows.append({"rowid": number, "body": body})
        session.execute(
            text(
                "INSERT INTO pages (id, document_id, page_no, source_file_id, source_page_no, selected_ocr) "
                "VALUES (:id, :document_id, :page_no, :source_file_id, :source_page_no, 'original')"
            ),
            page_rows,
        )
        session.execute(
            text("INSERT INTO pages_fts (rowid, text) VALUES (:rowid, :body)"), fts_rows
        )
    started = time.perf_counter()
    hits = context.search.search(boss, "needle")
    elapsed = time.perf_counter() - started
    assert len(hits) == 1
    assert hits[0].page_no == 777
    assert elapsed < 1.0, f"search took {elapsed:.3f} s"


# -- rebuild index -------------------------------------------------------
def test_rebuild_index_restores_the_index_and_is_supervisor_only(context, boss, operator, tmp_path):
    _archive(
        context,
        boss,
        tmp_path,
        ["Accounts invoice one", "Delivery note two", "Mango payment 12/03/2026"],
        name="rebuild.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    with context.db.session_factory.begin() as session:
        session.execute(text("DELETE FROM pages_fts"))
        session.execute(
            text("INSERT INTO pages_fts (rowid, text) VALUES (999999, 'ghostword')")
        )
    assert context.search.search(boss, "Mango") == []

    with pytest.raises(PermissionDenied) as exc:
        context.search.rebuild_index(operator)
    assert exc.value.message == strings.t("error_supervisor_required")
    with pytest.raises(PermissionDenied):
        context.search.rebuild_index(SYSTEM_ACTOR)

    count = context.search.rebuild_index(boss)
    assert count == 3
    assert context.search.search(boss, "ghostword") == []
    hits = context.search.search(boss, "Mango")
    assert len(hits) == 1
    assert hits[0].page_no == 3
    with context.db.session() as session:
        row = (
            session.query(AuditLog)
            .filter(AuditLog.action == "rebuild_search_index")
            .one()
        )
        assert row.event_class == "change"
        assert row.target == "pages_fts"
        assert row.user_id == boss.user_id


# -- viewing -------------------------------------------------------------
def test_get_document_returns_pages_history_and_writes_read_audit(context, boss, operator, tmp_path):
    document_id, result = _archive(
        context,
        boss,
        tmp_path,
        ["Accounts invoice one", "Delivery note two", "Mango payment 12/03/2026"],
        name="view.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    view = context.search.get_document(operator, document_id)
    assert view.document_id == document_id
    assert view.title == "Mango Payment"
    assert view.department == "Accounts"
    assert view.doc_type == "Receipt"
    assert view.doc_date == "2026-03-12"
    assert view.archive_path == result.archive_path
    assert view.folder_full_path.endswith("Accounts/2026/Receipt")
    assert [page.page_no for page in view.pages] == [1, 2, 3]
    assert all(page.image_png.startswith(b"\x89PNG") for page in view.pages)
    assert "Mango" in view.pages[2].text
    stages = [entry.stage for entry in view.history]
    assert "received" in stages and "archived" in stages
    labels = [entry.label for entry in view.history]
    assert strings.t("history_stage_received") in labels
    assert strings.t("history_stage_archived") in labels
    assert all(entry.at for entry in view.history)
    with context.db.session() as session:
        rows = (
            session.query(AuditLog)
            .filter(AuditLog.action == "open_document")
            .all()
        )
        assert len(rows) == 1
        assert rows[0].event_class == "read"
        assert rows[0].target == f"document:{document_id}"
        assert rows[0].user_id == operator.user_id


def test_get_document_refuses_missing_and_unarchived_documents(context, boss, tmp_path):
    pdf = _make_pages_pdf(tmp_path / "draft.pdf", ["Draft invoice"])
    job = context.ingest.import_file(boss, str(pdf))
    with pytest.raises(ValidationError) as exc:
        context.search.get_document(boss, job.document_id)
    assert exc.value.message == strings.t("error_document_not_archived")
    with pytest.raises(NotFoundError):
        context.search.get_document(boss, 99999)


def test_search_permissions(context, boss, tmp_path):
    with pytest.raises(PermissionDenied):
        context.search.search(SYSTEM_ACTOR, "Mango")
    with pytest.raises(PermissionDenied):
        context.search.list_filters(SYSTEM_ACTOR)
    with pytest.raises(PermissionDenied):
        context.search.get_document(SYSTEM_ACTOR, 1)
    # A user without a session cannot search.
    with pytest.raises(PermissionDenied):
        context.search.search(None, "Mango")


def test_get_document_fails_plainly_when_the_archive_file_is_gone(context, boss, tmp_path):
    document_id, result = _archive(
        context,
        boss,
        tmp_path,
        ["Mango payment 12/03/2026"],
        name="gone.pdf",
        fields={
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    archive_file = context.config.archive_dir / result.archive_path
    archive_file.unlink()
    with context.db.session_factory.begin() as session:
        session.execute(text("DELETE FROM document_files WHERE file_role = 'searchable_pdf'"))
    with pytest.raises(FolioError) as exc:
        context.search.get_document(boss, document_id)
    assert exc.value.message == strings.t("error_document_preview_failed")
    with context.db.session() as session:
        assert session.get(Document, document_id).status == "ARCHIVED"
