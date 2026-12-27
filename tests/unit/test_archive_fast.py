"""Fast archive tests: reuse, partial page rebuild, JPEG pages, progress."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pymupdf
import pytest
from file_factory import make_pdf

from app.db.models import DocumentFile, PageOcrResult, ProvenanceLog
from app.pipeline import ocr
from app.security.permissions import SYSTEM_ACTOR


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _read_detail(context, document_id):
    with context.db.session() as session:
        row = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == document_id)
            .filter(ProvenanceLog.stage == "read")
            .order_by(ProvenanceLog.id.desc())
            .first()
        )
        assert row is not None
        return json.loads(row.detail_json)


def _page_image_for(context, document_id, page_no, variant):
    role = "page_render" if variant == "original" else "page_enhanced"
    from app.db.models import Page

    with context.db.session() as session:
        row = (
            session.query(DocumentFile.file_path)
            .join(Page, Page.id == DocumentFile.page_id)
            .filter(DocumentFile.document_id == document_id)
            .filter(Page.page_no == page_no)
            .filter(DocumentFile.file_role == role)
            .one()
        )
        return context.config.data_root / row[0]


def test_approve_reuses_searchable_pdf_when_variants_unchanged(
    context, boss, tmp_path, monkeypatch
):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    context.settings.set(SYSTEM_ACTOR, "ocr_confidence_threshold", "101")
    pdf = make_pdf(
        tmp_path / "fees.pdf",
        pages=2,
        text="Fee Payment Receipt Accounts 12/03/2026",
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    detail = _read_detail(context, job.document_id)
    searchable_path = context.config.data_root / detail["searchable_pdf"]
    original_bytes = searchable_path.read_bytes()
    recorded_sha = detail["searchable_pdf_sha256"]
    context.review.get_review_item(boss, job.document_id)

    calls: list[str] = []

    def no_tesseract(*_args, **_kwargs):
        calls.append("_tesseract_pdf")
        raise AssertionError("Tesseract must not run when the PDF is reused")

    def no_rebuild(*_args, **_kwargs):
        calls.append("make_searchable_pdf")
        raise AssertionError("make_searchable_pdf must not run when reusing")

    monkeypatch.setattr(ocr, "_tesseract_pdf", no_tesseract)
    monkeypatch.setattr(ocr, "make_searchable_pdf", no_rebuild)
    progress: list[tuple[int, int]] = []
    result = context.review.approve(
        boss, job.document_id, progress=lambda page, total: progress.append((page, total))
    )

    assert calls == []
    assert progress == [(1, 2), (2, 2)]
    assert result.sha256 == recorded_sha
    archived = archive_root / result.archive_path
    assert archived.read_bytes() == original_bytes


def test_approve_rebuilds_only_the_page_whose_variant_changed(
    context, boss, tmp_path, monkeypatch
):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    context.settings.set(SYSTEM_ACTOR, "ocr_confidence_threshold", "101")
    pdf = make_pdf(
        tmp_path / "fees.pdf",
        pages=2,
        text="Fee Payment Receipt Accounts 12/03/2026",
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    item = context.review.get_review_item(boss, job.document_id)
    first_page = item.pages[0]
    other = "original" if first_page.selected_ocr == "enhanced" else "enhanced"
    context.review.select_ocr_variant(boss, first_page.page_id, other)

    with context.db.session() as session:
        chosen = (
            session.query(PageOcrResult.variant)
            .filter(PageOcrResult.page_id == first_page.page_id)
            .count()
        )
        assert chosen in (1, 2)

    called: list[tuple[Path, str]] = []
    real_tesseract_pdf = ocr._tesseract_pdf

    def spy_tesseract_pdf(image_path, language):
        called.append((Path(image_path), language))
        return real_tesseract_pdf(image_path, language)

    monkeypatch.setattr(ocr, "_tesseract_pdf", spy_tesseract_pdf)
    progress: list[tuple[int, int]] = []
    result = context.review.approve(
        boss, job.document_id, progress=lambda page, total: progress.append((page, total))
    )

    expected_image = _page_image_for(context, job.document_id, 1, other)
    assert len(called) == 1
    assert called[0][0].resolve() == expected_image.resolve()
    assert progress == [(1, 2), (2, 2)]
    assert (archive_root / result.archive_path).is_file()


def test_approve_rebuilds_when_searchable_pdf_hash_does_not_match(
    context, boss, tmp_path, monkeypatch
):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    pdf = make_pdf(
        tmp_path / "fees.pdf",
        pages=1,
        text="Fee Payment Receipt Accounts 12/03/2026",
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    detail = _read_detail(context, job.document_id)
    searchable_path = context.config.data_root / detail["searchable_pdf"]
    searchable_path.write_bytes(b"tampered pdf bytes")

    calls: list[str] = []
    real_make = ocr.make_searchable_pdf

    def spy_make(*args, **kwargs):
        calls.append("make_searchable_pdf")
        return real_make(*args, **kwargs)

    tesseract_calls: list[str] = []

    def spy_tesseract(*_args, **_kwargs):
        tesseract_calls.append("_tesseract_pdf")
        raise AssertionError("cached pages must not run Tesseract again")

    monkeypatch.setattr(ocr, "make_searchable_pdf", spy_make)
    monkeypatch.setattr(ocr, "_tesseract_pdf", spy_tesseract)
    context.review.get_review_item(boss, job.document_id)
    progress: list[tuple[int, int]] = []
    result = context.review.approve(
        boss, job.document_id, progress=lambda page, total: progress.append((page, total))
    )

    assert calls == ["make_searchable_pdf"]
    assert tesseract_calls == []
    assert progress == [(1, 1)]
    archived = archive_root / result.archive_path
    assert archived.read_bytes() != b"tampered pdf bytes"
    assert archived.read_bytes() == searchable_path.read_bytes()
    assert result.sha256 == hashlib.sha256(archived.read_bytes()).hexdigest()


def _scan_image(path: Path, text: str) -> None:
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=420, height=200)
        page.insert_text((30, 90), text, fontsize=22)
        pix = page.get_pixmap(dpi=100)
        pix.save(str(path))
    finally:
        doc.close()


def test_make_searchable_pdf_progress_jpeg_quality_and_searchable_text(tmp_path):
    first = tmp_path / "page-1.png"
    second = tmp_path / "page-2.png"
    _scan_image(first, "Payment receipt 4821 accounts")
    _scan_image(second, "Registrar memorandum 2026")
    out = tmp_path / "derivatives" / "sha" / "searchable.pdf"
    out.parent.mkdir(parents=True)
    progress: list[tuple[int, int]] = []

    ocr.make_searchable_pdf(
        [first, second],
        "eng",
        out,
        progress=lambda page, total: progress.append((page, total)),
    )

    assert ocr.JPEG_QUALITY == 80
    assert progress == [(1, 2), (2, 2)]
    assert out.is_file()
    doc = pymupdf.open(str(out))
    try:
        assert doc.page_count == 2
        text = doc[0].get_text()
        assert "Payment" in text or "receipt" in text.lower()
        for index in range(2):
            images = doc[index].get_images(full=True)
            assert len(images) == 1
            assert "DCTDecode" in images[0][8]
            extracted = doc.extract_image(images[0][0])
            assert extracted["ext"] in ("jpeg", "jpg")
    finally:
        doc.close()
    # The per-page cache is outside derivatives, so derivative counts stay the same.
    cache_dir = tmp_path / "cache" / "searchable_pages"
    assert cache_dir.is_dir()
    assert len(list(cache_dir.glob("*.pdf"))) == 2
    assert "cache" not in str(out.parent)


def test_page_cache_cap_removes_oldest_entries_first(tmp_path, monkeypatch):
    import os

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    files = []
    for index in range(4):
        path = cache_dir / f"page-{index}.pdf"
        path.write_bytes(b"x" * 100)
        stamp = 1_700_000_000 + index * 10
        os.utime(path, (stamp, stamp))
        files.append(path)
    monkeypatch.setattr(ocr, "PAGE_CACHE_MAX_BYTES", 250)

    removed = ocr.prune_page_cache(cache_dir)

    assert removed == 2
    assert not files[0].exists()
    assert not files[1].exists()
    assert files[2].is_file()
    assert files[3].is_file()
    assert sum(path.stat().st_size for path in cache_dir.glob("*.pdf")) <= 250
