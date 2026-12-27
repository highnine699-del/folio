"""Five-page degraded PDF benchmark and archived searchable PDF checks."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pymupdf
import pytest
from degraded_scans import SAMPLES, _clean_page_image, degrade_image
from PIL import Image

from app.pipeline import ocr
from app.security.permissions import SYSTEM_ACTOR


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _make_degraded_pdf(path: Path, pages: int = 5) -> None:
    """Write a five-page PDF of faded, noisy and slightly rotated scans."""
    sample = SAMPLES[0]
    text = str(sample["text"])
    doc = pymupdf.open()
    try:
        for index in range(pages):
            clean = _clean_page_image(text)
            degraded = degrade_image(
                clean,
                angle=-2.4 + 0.4 * index,
                fade=0.42,
                noise=7.0,
                seed=11 + index,
            )
            image_path = path.parent / f"degraded-page-{index + 1}.png"
            Image.fromarray(degraded).save(image_path)
            page = doc.new_page(width=595, height=842)
            page.insert_image(
                pymupdf.Rect(0, 0, 595, 842), filename=str(image_path)
            )
        doc.save(str(path))
    finally:
        doc.close()


def test_five_page_degraded_import_and_approve_benchmark_and_archived_pdf(
    context, boss, tmp_path
):
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    pdf = tmp_path / "degraded-5-pages.pdf"
    _make_degraded_pdf(pdf, pages=5)
    assert pdf.is_file()

    import_started = time.perf_counter()
    job = context.ingest.import_file(boss, str(pdf))
    import_seconds = time.perf_counter() - import_started
    assert job.status == "done", job.message
    assert job.document_id is not None

    context.review.get_review_item(boss, job.document_id)
    progress: list[tuple[int, int]] = []
    approve_started = time.perf_counter()
    result = context.review.approve(
        boss,
        job.document_id,
        progress=lambda page, total: progress.append((page, total)),
    )
    approve_seconds = time.perf_counter() - approve_started
    print(f"CPU_COUNT={os.cpu_count()}")
    print(f"OCR_POOL_SIZE={ocr.default_workers()}")
    print(f"\nBENCHMARK_STAGE import_pipeline={import_seconds:.3f} s")
    print(f"BENCHMARK_STAGE approve_step={approve_seconds:.3f} s")
    print(f"BENCHMARK_TOTAL={import_seconds + approve_seconds:.3f} s")

    assert progress == [(1, 5), (5, 5)]
    archived_path = archive_root / result.archive_path
    assert archived_path.is_file()

    doc = pymupdf.open(str(archived_path))
    try:
        assert doc.page_count == 5
        for page in doc:
            page_rect = page.rect
            text = page.get_text()
            lowered = text.lower()
            assert any(
                word in lowered
                for word in ("registrar", "4821", "registration", "reference")
            ), text
            found: list[pymupdf.Rect] = []
            for word in ("REGISTRAR", "4821", "registration", "Reference"):
                found.extend(page.search_for(word))
            assert found, f"no known word found on page {page.number + 1}"
            words = page.get_text("words")
            assert words
            for word in words:
                x0, y0, x1, y1 = word[:4]
                assert x0 >= -1.0 and y0 >= -1.0, (x0, y0)
                assert x1 <= page_rect.width + 1.0 and y1 <= page_rect.height + 1.0
                assert x1 > x0 and y1 > y0
            for rect in found:
                assert rect.width > 0 and rect.height > 0
                assert rect.x0 >= -1.0 and rect.y0 >= -1.0
                assert rect.x1 <= page_rect.width + 1.0
                assert rect.y1 <= page_rect.height + 1.0
                assert page_rect.intersects(rect)
            for block in page.get_text("blocks"):
                bx0, by0, bx1, by1 = block[:4]
                assert bx0 >= -1.0 and by0 >= -1.0
                assert bx1 <= page_rect.width + 1.0
                assert by1 <= page_rect.height + 1.0
    finally:
        doc.close()
