"""OCR quality gate (spec 16.8) and searchable PDF checks on degraded scans."""

from __future__ import annotations

from pathlib import Path

from ocr_eval import character_error_rate, evaluate_scans, load_baseline

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
BASELINE_PATH = FIXTURES / "ocr_baseline.json"
TOLERANCE = 0.02  # 2 percentage points


def test_character_error_rate_counts_edits():
    assert character_error_rate("Rent receipt", "rent  receipt") == 0.0
    assert character_error_rate("abcd", "abce") == 0.25
    assert character_error_rate("", "anything") == 1.0


def test_degraded_scans_ocr_quality_and_searchable_pdfs(
    context, supervisor, tmp_path
):
    actor = context.users.sign_in("Ada Boss", "2468")
    baseline = load_baseline(BASELINE_PATH)

    result = evaluate_scans(context, actor, tmp_path / "work")

    # On the sample_scans set, both OCR results are stored for every page.
    assert result["samples"] == 2
    assert result["pages"] == 2
    assert len(result["details"]) == 2
    for item in result["details"]:
        assert item["selected_ocr"] in ("original", "enhanced")
        if item["original_cer"] is not None:
            assert 0.0 <= item["original_cer"] <= 1.0
        assert 0.0 <= item["enhanced_cer"] <= 1.0
        assert 0.0 <= item["selected_cer"] <= 1.0

    # The enhanced text wins on these faded, skewed scans. The original is
    # read only when the enhanced confidence is below the threshold.
    if result["original_mean_cer"] is not None:
        assert result["enhanced_mean_cer"] < result["original_mean_cer"]
    assert result["selected_mean_cer"] <= result["enhanced_mean_cer"]

    # The average accuracy across the set must not drop between releases.
    assert baseline["samples"] == result["samples"]
    assert baseline["pages"] == result["pages"]
    assert result["selected_mean_cer"] <= baseline["selected_mean_cer"] + TOLERANCE
    assert baseline["selected_mean_cer"] <= 0.05
    if result["original_mean_cer"] is not None:
        assert result["original_mean_cer"] <= baseline["original_mean_cer"] + TOLERANCE
    assert result["enhanced_mean_cer"] <= baseline["enhanced_mean_cer"] + TOLERANCE

    # Every output PDF opens and is searchable.
    import pymupdf

    from app.db.models import Document, DocumentFile, PageOcrResult

    searchable_pdfs = sorted(context.config.derivatives_dir.rglob("searchable.pdf"))
    assert len(searchable_pdfs) == 2
    words = ("REGISTRAR", "MEMORANDUM", "accounts", "4821", "2026")
    for path in searchable_pdfs:
        doc = pymupdf.open(str(path))
        try:
            assert doc.page_count == 1
            text = doc[0].get_text()
            assert any(word.lower() in text.lower() for word in words), text
            found = []
            for word in words:
                found.extend(doc[0].search_for(word))
            assert found, "the searchable PDF has no findable word"
        finally:
            doc.close()

    with context.db.session() as session:
        assert session.query(Document).count() == 2
        ocr_pages = session.query(PageOcrResult.page_id).distinct().count()
        assert ocr_pages == result["pages"]
        searchable_rows = (
            session.query(DocumentFile)
            .filter(DocumentFile.file_role == "searchable_pdf")
            .all()
        )
        assert len(searchable_rows) == 2
        for row in searchable_rows:
            assert (context.config.data_root / row.file_path).is_file()
