"""Reading text with Tesseract: page OCR on both variants and searchable PDF.

``ocr_image`` returns the page text and the page confidence, which is the
mean of the word confidences above zero. Blank pages give empty text and no
confidence without an error. ``make_searchable_pdf`` merges each selected page
image with Tesseract's PDF text output using PyMuPDF.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from app import strings
from app import tesseract as tesseract_lookup
from app.errors import FolioError
from app.pipeline.render import RENDER_DPI, write_bytes_atomic

logger = logging.getLogger("folio.pipeline")

VARIANTS = ("original", "enhanced")

_configured_tesseract = ""


def configure_tesseract(configured_path: str = "") -> None:
    """Use the tesseract_path setting for the next Tesseract calls."""
    global _configured_tesseract
    _configured_tesseract = str(configured_path or "")


def _tesseract():
    """Return the pytesseract module with the discovered command."""
    import pytesseract

    found = tesseract_lookup.find_tesseract(_configured_tesseract)
    if found is not None:
        pytesseract.pytesseract.tesseract_cmd = str(found)
    elif _configured_tesseract.strip():
        # Let pytesseract report the path as not found with the plain message.
        pytesseract.pytesseract.tesseract_cmd = _configured_tesseract.strip()
    elif os.environ.get(tesseract_lookup.ENV_VAR):
        pytesseract.pytesseract.tesseract_cmd = os.environ[tesseract_lookup.ENV_VAR]
    return pytesseract


def text_and_confidence(data: dict) -> tuple[str, float | None]:
    """Build page text and mean confidence from pytesseract image_to_data output."""
    texts = data.get("text", []) or []
    confs = data.get("conf", []) or []
    blocks = data.get("block_num", []) or []
    paragraphs = data.get("par_num", []) or []
    lines = data.get("line_num", []) or []
    grouped: dict[tuple[int, int, int], list[str]] = {}
    order: list[tuple[int, int, int]] = []
    word_confs: list[float] = []
    for index, raw_word in enumerate(texts):
        word = (raw_word or "").strip()
        if not word:
            continue
        try:
            confidence = float(confs[index]) if index < len(confs) else -1.0
        except (TypeError, ValueError):
            confidence = -1.0
        if confidence > 0:
            word_confs.append(confidence)
        key = (
            int(blocks[index]) if index < len(blocks) else 0,
            int(paragraphs[index]) if index < len(paragraphs) else 0,
            int(lines[index]) if index < len(lines) else 0,
        )
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(word)
    page_text = "\n".join(" ".join(grouped[key]) for key in order)
    mean_conf = round(sum(word_confs) / len(word_confs), 2) if word_confs else None
    return page_text, mean_conf


def choose_variant(
    original_confidence: float | None, enhanced_confidence: float | None
) -> str:
    """Pick the variant with the higher confidence; a tie stays 'original'."""
    original_value = original_confidence if original_confidence is not None else -1.0
    enhanced_value = enhanced_confidence if enhanced_confidence is not None else -1.0
    if enhanced_value > original_value:
        return "enhanced"
    return "original"


def ocr_image(image_path: Path | str, language: str = "eng") -> tuple[str, float | None]:
    """Read one page image. Returns (text, confidence)."""
    pytesseract = _tesseract()
    try:
        data = pytesseract.image_to_data(
            str(image_path), lang=language, output_type=pytesseract.Output.DICT
        )
    except pytesseract.TesseractNotFoundError as exc:
        raise FolioError(
            strings.t("error_ocr_unavailable"), retryable=True, detail=str(exc)
        ) from exc
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("OCR failed: %s", exc)
        raise FolioError(
            strings.t("error_ocr_failed"), retryable=True, detail=str(exc)
        ) from exc
    return text_and_confidence(data)


def _tesseract_pdf(image_path: Path, language: str) -> bytes:
    pytesseract = _tesseract()
    try:
        return bytes(
            pytesseract.image_to_pdf_or_hocr(
                str(image_path), lang=language, extension="pdf"
            )
        )
    except pytesseract.TesseractNotFoundError as exc:
        raise FolioError(
            strings.t("error_ocr_unavailable"), retryable=True, detail=str(exc)
        ) from exc
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("Tesseract PDF output failed: %s", exc)
        raise FolioError(
            strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
        ) from exc


def make_searchable_pdf(
    page_images: list[Path], language: str, out_path: Path
) -> Path:
    """Build a searchable PDF from page images and Tesseract PDF output."""
    try:
        import pymupdf
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(
            strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
        ) from exc

    out_doc = pymupdf.open()
    try:
        for image_path in page_images:
            image_path = Path(image_path)
            with Image.open(image_path) as image:
                width_px, height_px = image.size
            width_pt = width_px * 72.0 / RENDER_DPI
            height_pt = height_px * 72.0 / RENDER_DPI
            page = out_doc.new_page(width=width_pt, height=height_pt)
            rect = pymupdf.Rect(0, 0, width_pt, height_pt)
            page.insert_image(rect, filename=str(image_path))
            text_pdf = _tesseract_pdf(image_path, language)
            try:
                text_doc = pymupdf.open(stream=text_pdf, filetype="pdf")
            except Exception as exc:
                raise FolioError(
                    strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
                ) from exc
            try:
                if text_doc.page_count > 0:
                    page.show_pdf_page(rect, text_doc, 0, overlay=True, keep_proportion=False)
            finally:
                text_doc.close()
        temp_dir = Path(tempfile.mkdtemp(prefix=".pdf-", dir=str(out_path.parent)))
        temp_file = temp_dir / "out.pdf"
        try:
            out_doc.save(str(temp_file), garbage=3, deflate=True, no_new_id=True)
            write_bytes_atomic(Path(out_path), temp_file.read_bytes())
        finally:
            try:
                temp_file.unlink()
            except OSError:
                pass
            try:
                temp_dir.rmdir()
            except OSError:
                pass
        return Path(out_path)
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("Searchable PDF build failed: %s", exc)
        raise FolioError(
            strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
        ) from exc
    finally:
        out_doc.close()
