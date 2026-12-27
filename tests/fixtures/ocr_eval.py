"""OCR quality measurement for the 16.8 gate.

Character error rate (CER) is measured with rapidfuzz against the ground
truth for the enhanced OCR text, the original OCR text when it was read and
the selected result.
"""

from __future__ import annotations

import json
from pathlib import Path

from tesseract_env import configure_local_tesseract

DEFAULT_TOLERANCE = 0.02  # 2 percentage points


def normalise(text: str) -> str:
    """Collapse whitespace and ignore case so line wrapping does not count."""
    return " ".join((text or "").split()).casefold()


def character_error_rate(reference: str, hypothesis: str) -> float:
    """Levenshtein distance divided by the reference length."""
    from rapidfuzz.distance import Levenshtein

    ref = normalise(reference)
    hyp = normalise(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return Levenshtein.distance(ref, hyp) / len(ref)


def evaluate_scans(context, actor, work_dir: Path | str) -> dict[str, object]:
    """Import the degraded scans and measure CER for original, enhanced, selected."""

    from degraded_scans import generate_degraded_scans

    configure_local_tesseract()
    work = Path(work_dir)
    manifest = generate_degraded_scans(work / "scans")

    from app.db.models import Document, JobDocument, Page, PageOcrResult

    per_page: list[dict[str, object]] = []
    with context.db.session() as session:
        for entry in manifest:
            job = context.ingest.import_file(actor, str(entry["scan_path"]))
            if job.status != "done" or job.document_id is None:
                raise AssertionError(f"import failed for {entry['name']}: {job.message}")
            link = (
                session.query(JobDocument)
                .filter(JobDocument.job_id == job.id)
                .first()
            )
            document = session.get(Document, link.document_id)
            pages = (
                session.query(Page)
                .filter(Page.document_id == document.id)
                .order_by(Page.page_no)
                .all()
            )
            for page in pages:
                results = {
                    row.variant: row
                    for row in session.query(PageOcrResult)
                    .filter(PageOcrResult.page_id == page.id)
                    .all()
                }
                truth = str(entry["ground_truth"])
                if "enhanced" not in results:
                    raise AssertionError(f"missing OCR results for {entry['name']}")
                original = results.get("original")
                selected = results.get(page.selected_ocr or "")
                if selected is None:
                    raise AssertionError(f"missing selected OCR result for {entry['name']}")
                per_page.append(
                    {
                        "name": entry["name"],
                        "page_no": page.page_no,
                        "selected_ocr": page.selected_ocr,
                        "original_cer": (
                            character_error_rate(truth, original.text)
                            if original is not None
                            else None
                        ),
                        "enhanced_cer": character_error_rate(truth, results["enhanced"].text),
                        "selected_cer": character_error_rate(truth, selected.text),
                    }
                )

    def _mean(key: str) -> float | None:
        values = [float(item[key]) for item in per_page if item[key] is not None]
        if not values:
            return None
        return round(sum(values) / len(values), 4)

    return {
        "samples": len(manifest),
        "pages": len(per_page),
        "original_mean_cer": _mean("original_cer"),
        "enhanced_mean_cer": _mean("enhanced_cer"),
        "selected_mean_cer": _mean("selected_cer"),
        "details": per_page,
    }


def make_baseline(context, actor, work_dir: Path | str) -> dict[str, object]:
    result = evaluate_scans(context, actor, work_dir)
    return {
        "samples": result["samples"],
        "pages": result["pages"],
        "original_mean_cer": result["original_mean_cer"],
        "enhanced_mean_cer": result["enhanced_mean_cer"],
        "selected_mean_cer": result["selected_mean_cer"],
    }


def load_baseline(path: Path | str) -> dict[str, object]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
