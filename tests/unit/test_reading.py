"""Phase 2 clean and read tests: render, enhance, OCR, selection, crash resume."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from file_factory import make_blank_pdf, make_pdf, make_png
from sqlalchemy import func

from app import strings
from app.db.models import (
    Document,
    DocumentFile,
    IngestJob,
    Page,
    PageOcrResult,
    ProvenanceLog,
    SourceFile,
)
from app.errors import FolioError, NotFoundError, PermissionDenied
from app.pipeline import enhance, ocr, render
from app.security.permissions import SYSTEM_ACTOR


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, actor):
    context.users.create_user(actor, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _derivative_files(context) -> list[str]:
    root = context.config.derivatives_dir
    if not root.exists():
        return []
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _counts(context) -> dict[str, int]:
    with context.db.session() as session:
        return {
            "document_files": session.query(func.count(DocumentFile.id)).scalar(),
            "ocr": session.query(func.count(PageOcrResult.id)).scalar(),
            "provenance": session.query(func.count(ProvenanceLog.id)).scalar(),
        }


def _fake_searchable_pdf(page_images, language, out_path):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=200, height=100)
    page.insert_text((20, 50), "Searchable text 4721", fontsize=12)
    doc.save(str(out_path))
    doc.close()
    return Path(out_path)


# -- happy path ----------------------------------------------------------
def test_import_renders_cleans_reads_and_builds_searchable_pdf(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "text.pdf", pages=2, text="Invoice 4721")
    job = context.ingest.import_file(actor, str(pdf))

    assert job.status == "done"
    assert job.message == strings.t("suggest_done_message")
    stages = [(e.stage, e.outcome) for e in context.jobs.list_events(actor, job.id)]
    assert stages == [
        ("copy", "done"),
        ("hash", "done"),
        ("probe", "done"),
        ("record", "done"),
        ("enhance", "done"),
        ("read", "done"),
        ("suggest", "done"),
    ]

    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "SUGGESTED"
        source = session.query(SourceFile).one()
        pages = session.query(Page).order_by(Page.page_no).all()
        assert len(pages) == 2
        for page in pages:
            results = (
                session.query(PageOcrResult)
                .filter(PageOcrResult.page_id == page.id)
                .all()
            )
            by_variant = {row.variant: row for row in results}
            assert "enhanced" in by_variant
            assert set(by_variant) in ({"enhanced"}, {"original", "enhanced"})
            assert page.selected_ocr in by_variant
            chosen = by_variant[page.selected_ocr]
            assert "Invoice" in chosen.text
            assert chosen.confidence is not None and chosen.confidence > 0
            if "original" in by_variant:
                original = by_variant["original"]
                enhanced = by_variant["enhanced"]
                if original.confidence is not None and enhanced.confidence is not None:
                    expected = (
                        "enhanced" if enhanced.confidence > original.confidence else "original"
                    )
                    assert page.selected_ocr == expected

            files = (
                session.query(DocumentFile)
                .filter(DocumentFile.page_id == page.id)
                .order_by(DocumentFile.id)
                .all()
            )
            by_role = {row.file_role: row for row in files}
            assert set(by_role) == {"page_render", "page_enhanced"}
            render_row = by_role["page_render"]
            enhanced_row = by_role["page_enhanced"]
            assert render_row.parent_source_file_id == source.id
            assert enhanced_row.parent_document_file_id == render_row.id
            assert (context.config.data_root / render_row.file_path).is_file()
            assert (context.config.data_root / enhanced_row.file_path).is_file()
            assert render_row.file_path.endswith(f"p{page.page_no:04d}-original.png")
            assert enhanced_row.file_path.endswith(f"p{page.page_no:04d}-enhanced.png")

        searchable = (
            session.query(DocumentFile)
            .filter(DocumentFile.file_role == "searchable_pdf")
            .one()
        )
        assert searchable.page_id is None
        assert searchable.parent_source_file_id == source.id
        searchable_path = context.config.data_root / searchable.file_path
        assert searchable_path.is_file()
        assert hashlib.sha256(searchable_path.read_bytes()).hexdigest() == searchable.sha256

        provenance = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == document.id)
            .all()
        )
        by_stage = {row.stage: row for row in provenance}
        assert set(by_stage) == {"received", "enhanced", "read", "suggested"}
        enhanced_detail = json.loads(by_stage["enhanced"].detail_json)
        assert enhanced_detail["page_count"] == 2
        assert len(enhanced_detail["derivatives"]) == 2
        read_detail = json.loads(by_stage["read"].detail_json)
        assert read_detail["searchable_pdf"] == searchable.file_path
        assert len(read_detail["page_inputs"]) == 2
        assert read_detail["page_inputs"][0]["file"].endswith("-original.png") or (
            read_detail["page_inputs"][0]["file"].endswith("-enhanced.png")
        )

    # The searchable PDF opens and a word on the page can be found.
    import pymupdf

    doc = pymupdf.open(str(searchable_path))
    try:
        assert doc.page_count == 2
        assert "Invoice" in doc[0].get_text()
        assert doc[0].search_for("4721")
    finally:
        doc.close()


def test_image_source_is_cleaned_and_read(context, actor, tmp_path):
    png = make_png(tmp_path / "blank.png", color="white")
    job = context.ingest.import_file(actor, str(png))
    assert job.status == "done"
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "SUGGESTED"
        roles = sorted(
            row.file_role
            for row in session.query(DocumentFile)
            .filter(DocumentFile.document_id == document.id)
            .all()
        )
        assert roles == ["page_enhanced", "page_render", "searchable_pdf"]
    files = _derivative_files(context)
    assert any(name.endswith("p0001-original.png") for name in files)
    assert any(name.endswith("p0001-enhanced.png") for name in files)
    assert any(name.endswith("searchable.pdf") for name in files)


def test_selected_variant_reads_enhanced_first_and_original_only_below_threshold(
    context, actor, tmp_path, monkeypatch
):
    pdf = make_pdf(tmp_path / "choose.pdf", pages=1)
    monkeypatch.setattr(ocr, "make_searchable_pdf", _fake_searchable_pdf)
    monkeypatch.setattr(ocr, "default_workers", lambda: 1)
    calls: list[str] = []

    def fake_ocr(path, language="eng"):
        calls.append(Path(path).name)
        if "original" in Path(path).name:
            return "original words", 40.0
        return "cleaned words", 80.0

    monkeypatch.setattr(ocr, "ocr_image", fake_ocr)
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    # Enhanced confidence 80 is at or above the threshold 70: the original is skipped.
    assert len(calls) == 1 and "enhanced" in calls[0]
    with context.db.session() as session:
        page = session.query(Page).one()
        assert page.selected_ocr == "enhanced"
        results = {
            row.variant: row.text
            for row in session.query(PageOcrResult)
            .filter(PageOcrResult.page_id == page.id)
            .all()
        }
        assert results == {"enhanced": "cleaned words"}

    # Enhanced confidence 60 is below the threshold: the original is read too.
    second_pdf = make_pdf(tmp_path / "choose2.pdf", pages=1, text="Other text")
    calls.clear()

    def fake_ocr_reverse(path, language="eng"):
        calls.append(Path(path).name)
        if "original" in Path(path).name:
            return "original words", 90.0
        return "cleaned words", 60.0

    monkeypatch.setattr(ocr, "ocr_image", fake_ocr_reverse)
    job2 = context.ingest.import_file(actor, str(second_pdf))
    assert job2.status == "done"
    assert len(calls) == 2 and "enhanced" in calls[0] and "original" in calls[1]
    with context.db.session() as session:
        page2 = session.query(Page).filter(Page.document_id == job2.document_id).one()
        assert page2.selected_ocr == "original"


def test_page_confidence_is_mean_of_word_confidences_above_zero():
    data = {
        "text": ["Rent", "receipt", "", "42", "only"],
        "conf": ["90", "60", "-1", "0", "30"],
        "block_num": [1, 1, 1, 1, 1],
        "par_num": [1, 1, 1, 1, 1],
        "line_num": [1, 1, 1, 2, 2],
    }
    text, confidence = ocr.text_and_confidence(data)
    assert text == "Rent receipt\n42 only"
    assert confidence == 60.0  # mean of 90, 60 and 30

    assert ocr.text_and_confidence({"text": [], "conf": []}) == ("", None)
    assert ocr.text_and_confidence(
        {"text": ["x"], "conf": ["-1"], "block_num": [1], "par_num": [1], "line_num": [1]}
    ) == ("x", None)
    assert ocr.choose_variant(None, None) == "original"
    assert ocr.choose_variant(80.0, 80.0) == "original"
    assert ocr.choose_variant(70.0, 71.0) == "enhanced"


# -- idempotency, blank pages and crash resume ---------------------------
def test_running_the_stage_twice_gives_the_same_result_and_no_duplicate_files(
    context, actor, tmp_path
):
    pdf = make_pdf(tmp_path / "twice.pdf", pages=1, text="Repeat 9021")
    first = context.ingest.import_file(actor, str(pdf))
    assert first.status == "done"
    files_before = _derivative_files(context)
    counts_before = _counts(context)
    with context.db.session() as session:
        searchable = (
            session.query(DocumentFile)
            .filter(DocumentFile.file_role == "searchable_pdf")
            .one()
        )
        searchable_sha = searchable.sha256
        page = session.query(Page).one()
        selected = page.selected_ocr
        results_before = {
            row.variant: (row.text, row.confidence)
            for row in session.query(PageOcrResult)
            .filter(PageOcrResult.page_id == page.id)
            .all()
        }

    # Run the stages again for the same job as if it was interrupted before done.
    with context.db.session_factory.begin() as session:
        document = session.get(Document, first.document_id)
        document.status = "RECEIVED"
        job = session.get(IngestJob, first.id)
        job.status = "running"
    resumed = context.ingest.resume_unfinished_jobs(actor)
    assert resumed[0].status == "done"

    assert _derivative_files(context) == files_before
    assert _counts(context) == counts_before
    with context.db.session() as session:
        document = session.get(Document, first.document_id)
        assert document.status == "SUGGESTED"
        searchable = (
            session.query(DocumentFile)
            .filter(DocumentFile.file_role == "searchable_pdf")
            .one()
        )
        assert searchable.sha256 == searchable_sha
        page = session.query(Page).one()
        assert page.selected_ocr == selected
        results_after = {
            row.variant: (row.text, row.confidence)
            for row in session.query(PageOcrResult)
            .filter(PageOcrResult.page_id == page.id)
            .all()
        }
        assert results_after == results_before
    assert len(files_before) == 3


def test_blank_page_returns_empty_text_without_crashing(context, actor, tmp_path):
    pdf = make_blank_pdf(tmp_path / "blank.pdf", pages=1)
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    reading = context.reading.open_document(actor, job.document_id)
    assert reading.status == "SUGGESTED"
    page = reading.pages[0]
    assert page.original_text == ""
    assert page.enhanced_text == ""
    assert page.original_confidence is None
    assert page.enhanced_confidence is None
    assert page.selected_ocr == "original"
    assert page.low_confidence is False
    assert page.render_path and Path(page.render_path).is_file()
    assert page.enhanced_path and Path(page.enhanced_path).is_file()
    with context.db.session() as session:
        searchable = (
            session.query(DocumentFile)
            .filter(DocumentFile.file_role == "searchable_pdf")
            .one()
        )
        assert (context.config.data_root / searchable.file_path).is_file()


def test_job_killed_mid_enhance_resumes_from_last_verified_stage(
    context, actor, tmp_path, monkeypatch
):
    pdf = make_pdf(tmp_path / "killed.pdf", pages=2, text="Resume test")
    real_enhance = enhance.enhance_page
    calls = {"n": 0}

    def crash_on_second(render_path, enhanced_path):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt("simulated kill during enhance")
        return real_enhance(render_path, enhanced_path)

    monkeypatch.setattr(enhance, "enhance_page", crash_on_second)
    with pytest.raises(KeyboardInterrupt):
        context.ingest.import_file(actor, str(pdf))

    job = context.ingest.list_jobs(actor)[0]
    assert job.status == "running"
    assert job.current_stage == "enhance"
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "RECEIVED"
        verified_render = (
            session.query(DocumentFile)
            .filter(DocumentFile.document_id == document.id)
            .filter(DocumentFile.file_role == "page_render")
            .all()
        )
        assert len(verified_render) == 2
    sha_before = {
        row.file_path: row.sha256
        for row in verified_render
    }

    def counting_enhance(render_path, enhanced_path):
        calls["n"] += 1
        return real_enhance(render_path, enhanced_path)

    monkeypatch.setattr(enhance, "enhance_page", counting_enhance)
    calls["n"] = 0
    resumed = context.ingest.resume_unfinished_jobs(actor)
    assert resumed[0].status == "done"
    # Only the page that had no verified enhanced file was enhanced again.
    assert calls["n"] == 1
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "SUGGESTED"
        rows = session.query(DocumentFile).all()
        assert len(rows) == 5  # 2 renders + 2 enhanced + 1 searchable PDF
        for row in rows:
            if row.file_path in sha_before:
                assert row.sha256 == sha_before[row.file_path]
            assert (context.config.data_root / row.file_path).is_file()
        pages = session.query(Page).order_by(Page.page_no).all()
        assert [p.selected_ocr in ("original", "enhanced") for p in pages] == [True, True]
        assert session.query(PageOcrResult).count() == 2
    assert len(_derivative_files(context)) == 5


def test_job_killed_mid_read_resumes_without_duplicate_ocr(
    context, actor, tmp_path, monkeypatch
):
    pdf = make_pdf(tmp_path / "killed_read.pdf", pages=2, text="Read resume")
    # Force the original OCR pass so the kill lands after the enhanced batch.
    context.settings.set(SYSTEM_ACTOR, "ocr_confidence_threshold", "101")
    monkeypatch.setattr(ocr, "default_workers", lambda: 1)
    real_ocr = ocr.ocr_image
    calls = {"n": 0}

    def crash_on_third(path, language="eng"):
        calls["n"] += 1
        if calls["n"] == 3:
            raise KeyboardInterrupt("simulated kill during read")
        return real_ocr(path, language)

    monkeypatch.setattr(ocr, "ocr_image", crash_on_third)
    with pytest.raises(KeyboardInterrupt):
        context.ingest.import_file(actor, str(pdf))

    job = context.ingest.list_jobs(actor)[0]
    assert job.status == "running"
    assert job.current_stage == "read"
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "ENHANCED"
        assert session.query(PageOcrResult).count() == 2  # enhanced pages stored

    def counting_ocr(path, language="eng"):
        calls["n"] += 1
        return real_ocr(path, language)

    monkeypatch.setattr(ocr, "ocr_image", counting_ocr)
    calls["n"] = 2
    resumed = context.ingest.resume_unfinished_jobs(actor)
    assert resumed[0].status == "done"
    assert calls["n"] == 4  # only the two missing page results were read
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "SUGGESTED"
        assert session.query(PageOcrResult).count() == 4
        pages = session.query(Page).order_by(Page.page_no).all()
        assert all(page.selected_ocr in ("original", "enhanced") for page in pages)
        assert session.query(DocumentFile).count() == 5
    assert len(_derivative_files(context)) == 5


def test_missing_tesseract_fails_with_plain_message_and_keeps_clean_work(
    context, actor, tmp_path, monkeypatch
):
    pdf = make_pdf(tmp_path / "no_tess.pdf", pages=1)

    def no_tesseract(path, language="eng"):
        raise FolioError(strings.t("error_ocr_unavailable"), retryable=True)

    monkeypatch.setattr(ocr, "ocr_image", no_tesseract)
    job = context.ingest.import_file(actor, str(pdf))

    assert job.status == "failed"
    assert job.message == strings.t("error_ocr_unavailable")
    events = context.jobs.list_events(actor, job.id)
    assert (events[-1].stage, events[-1].outcome) == ("read", "failed")
    assert events[-1].retryable is True
    with context.db.session() as session:
        document = session.get(Document, job.document_id)
        assert document.status == "ENHANCED"
        assert session.query(PageOcrResult).count() == 0
        roles = sorted(
            row.file_role
            for row in session.query(DocumentFile)
            .filter(DocumentFile.document_id == document.id)
            .all()
        )
        assert roles == ["page_enhanced", "page_render"]


# -- reading service -----------------------------------------------------
def test_reading_service_returns_pages_and_writes_read_audit(
    context, actor, operator, tmp_path
):
    pdf = make_pdf(tmp_path / "read.pdf", pages=1, text="Invoice 4721")
    job = context.ingest.import_file(actor, str(pdf))

    reading = context.reading.open_document(operator, job.document_id)
    assert reading.document_id == job.document_id
    assert reading.status == "SUGGESTED"
    assert len(reading.pages) == 1
    page = reading.pages[0]
    assert page.page_no == 1
    assert page.render_path and Path(page.render_path).is_file()
    assert page.enhanced_path and Path(page.enhanced_path).is_file()
    assert "Invoice" in (page.enhanced_text or "")
    assert page.enhanced_confidence is not None
    # Crisp text: the enhanced confidence passes the threshold, so the original is skipped.
    assert page.original_text is None
    assert page.original_confidence is None
    assert page.selected_ocr == "enhanced"
    from app.db.models import AuditLog

    with context.db.session() as session:
        rows = (
            session.query(AuditLog)
            .filter(AuditLog.action == "open_document")
            .all()
        )
        assert len(rows) == 1
        assert rows[0].event_class == "read"
        assert rows[0].target == f"document:{job.document_id}"

    with pytest.raises(PermissionDenied):
        context.reading.open_document(SYSTEM_ACTOR, job.document_id)
    with pytest.raises(NotFoundError):
        context.reading.open_document(operator, 99999)


def test_reading_service_flags_low_confidence_pages(context, actor, tmp_path):
    pdf = make_pdf(tmp_path / "low.pdf", pages=1, text="Faint")
    job = context.ingest.import_file(actor, str(pdf))
    page = context.reading.open_document(actor, job.document_id).pages[0]
    selected_conf = (
        page.original_confidence
        if page.selected_ocr == "original"
        else page.enhanced_confidence
    )
    assert selected_conf is not None
    assert page.low_confidence is (selected_conf < 70)
    context.settings.set(
        SYSTEM_ACTOR, "ocr_confidence_threshold", str(int(selected_conf) + 1)
    )
    flagged = context.reading.open_document(actor, job.document_id).pages[0]
    assert flagged.low_confidence is True
    context.settings.set(SYSTEM_ACTOR, "ocr_confidence_threshold", "0")
    assert context.reading.open_document(actor, job.document_id).pages[0].low_confidence is False


# -- scan screen to pages and text screen --------------------------------
def test_scan_screen_see_pages_opens_the_reading_screen(
    qtbot, context, supervisor, qapp, tmp_path
):
    from PySide6.QtCore import Qt

    from app.ui.main_window import MainWindow

    context.theme.apply(qapp)
    actor = context.users.sign_in("Ada Boss", "2468")

    def inline_tasks(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    window = MainWindow(
        ingest=context.ingest,
        tasks=inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["scan"], Qt.MouseButton.LeftButton)
    screen = window.scan

    pdf = make_pdf(tmp_path / "view.pdf", pages=1, text="Invoice 4721")
    screen.add_files([str(pdf)])
    screen.process_results()
    jobs = screen.refresh_jobs()
    assert len(jobs) == 1
    assert jobs[0].status == "done"
    assert screen.see_pages_button.isEnabled() is False

    screen.jobs_list.setCurrentRow(0)
    assert screen.see_pages_button.isEnabled() is True
    qtbot.mouseClick(screen.see_pages_button, Qt.MouseButton.LeftButton)

    reading_screen = window.current_screen()
    assert reading_screen is not window.scan
    assert reading_screen.page_label.text() == "Page 1 of 1"
    assert reading_screen.original_text.toPlainText() == strings.t("reading_no_text")
    assert "Invoice" in reading_screen.cleaned_text.toPlainText()
    assert reading_screen.original_image.pixmap() is not None
    assert reading_screen.cleaned_image.pixmap() is not None
    assert reading_screen.original_image.pixmap().isNull() is False
    assert reading_screen.original_confidence.text() == strings.t("reading_no_text")
    assert "Confidence:" in reading_screen.cleaned_confidence.text()
    assert reading_screen.selected_label.text().startswith(strings.t("reading_selected"))
    assert reading_screen.previous_button.isEnabled() is False
    assert reading_screen.next_button.isEnabled() is False

    qtbot.mouseClick(reading_screen.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is screen


def test_duplicate_job_cannot_open_pages(qtbot, context, supervisor, qapp, tmp_path):
    from PySide6.QtCore import Qt

    from app.ui.main_window import MainWindow

    context.theme.apply(qapp)
    actor = context.users.sign_in("Ada Boss", "2468")

    def inline_tasks(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    window = MainWindow(
        ingest=context.ingest,
        tasks=inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["scan"], Qt.MouseButton.LeftButton)
    screen = window.scan
    pdf = make_pdf(tmp_path / "dup.pdf", pages=1)
    context.ingest.import_file(actor, str(pdf))
    context.ingest.import_file(actor, str(pdf))
    screen.refresh_jobs()
    assert screen.jobs_list.count() == 2
    screen.jobs_list.setCurrentRow(0)  # newest job is the duplicate
    assert screen.see_pages_button.isEnabled() is False
    screen.jobs_list.setCurrentRow(1)  # first copy can open pages
    assert screen.see_pages_button.isEnabled() is True


def test_render_page_names_are_fixed():
    assert render.page_image_name(1, "original") == "p0001-original.png"
    assert render.page_image_name(12, "enhanced") == "p0012-enhanced.png"
