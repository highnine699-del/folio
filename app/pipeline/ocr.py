"""Reading text with Tesseract: page OCR on both variants and searchable PDF.

``ocr_image`` returns the page text and the page confidence, which is the
mean of the word confidences above zero. Blank pages give empty text and no
confidence without an error. ``make_searchable_pdf`` merges each selected page
image with Tesseract's PDF text output using PyMuPDF.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import tempfile
from collections.abc import Callable, Iterable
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


def default_workers() -> int:
    """Process count for page OCR: CPU count minus one, at least one."""
    return max(1, (os.cpu_count() or 2) - 1)


def _ocr_worker(task: tuple[str, str, str]) -> tuple[str, object]:
    """Run one page OCR in a worker process and return a plain outcome."""
    image_path, language, tesseract_path = task
    # Limit OpenMP threads inside the worker so the pool does not oversubscribe.
    os.environ["OMP_THREAD_LIMIT"] = "1"
    configure_tesseract(tesseract_path)
    try:
        return ("ok", ocr_image(image_path, language))
    except FolioError as exc:
        return ("error", (exc.message, exc.retryable, exc.detail))


def ocr_images(
    image_paths: list[Path | str],
    language: str = "eng",
    *,
    tesseract_path: str = "",
    workers: int | None = None,
) -> list[tuple[str, float | None]]:
    """OCR several page images in a small process pool, keeping their order.

    The pool is sized to the CPU count minus one and never larger than the
    page count. Results come back in the same order as the input paths.
    """
    paths = [str(path) for path in image_paths]
    if not paths:
        return []
    limit = default_workers() if workers is None else int(workers)
    limit = max(1, min(limit, len(paths)))
    if limit <= 1:
        configure_tesseract(tesseract_path)
        return [ocr_image(path, language) for path in paths]
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    tasks = [(path, language, tesseract_path) for path in paths]
    try:
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=limit, mp_context=context) as pool:
            outcomes = list(pool.map(_ocr_worker, tasks))
    except Exception as exc:  # noqa: BLE001 - pool failure falls back to in-process OCR
        logger.warning(
            "OCR process pool failed; falling back to in-process OCR: %s",
            type(exc).__name__,
        )
        configure_tesseract(tesseract_path)
        return [ocr_image(path, language) for path in paths]
    results: list[tuple[str, float | None]] = []
    for kind, payload in outcomes:
        if kind == "error":
            message, retryable, detail = payload
            raise FolioError(message, retryable=retryable, detail=detail)
        results.append(payload)
    return results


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


JPEG_QUALITY = 80
PAGE_CACHE_MAX_BYTES = 512 * 1024 * 1024
_IMAGE_LINE_RE = re.compile(r"(?m)^.*?/\S+\s+Do\s+Q\s*$")


def page_cache_dir(data_root: Path | str) -> Path:
    """Folder that holds cached single-page searchable PDFs for a data root."""
    return Path(data_root) / "cache" / "searchable_pages"


def page_cache_key(image_path: Path | str, language: str) -> str:
    """Cache key from the page image path and OCR language."""
    return hashlib.sha256(
        f"{Path(image_path).resolve()}|{language}".encode()
    ).hexdigest()[:32]


def page_cache_entry(cache_dir: Path | str, image_path: Path | str, language: str) -> Path:
    """Path of the cached page PDF for one image and language."""
    return Path(cache_dir) / f"{page_cache_key(image_path, language)}.pdf"


def remove_page_cache_entries(
    cache_dir: Path | str,
    image_paths: Iterable[Path | str],
    languages: Iterable[str],
) -> int:
    """Delete cached page PDFs for the given page images. Returns files removed."""
    folder = Path(cache_dir)
    if not folder.is_dir():
        return 0
    language_list = [str(language) for language in languages]
    removed = 0
    seen: set[Path] = set()
    for image_path in image_paths:
        for language in language_list:
            entry = page_cache_entry(folder, image_path, language)
            if entry in seen:
                continue
            seen.add(entry)
            try:
                if entry.is_file():
                    entry.unlink()
                    removed += 1
            except OSError as exc:
                logger.debug("Could not remove cached page: %s", exc)
    return removed


def prune_page_cache(cache_dir: Path | str, max_bytes: int | None = None) -> int:
    """Remove the oldest cached page PDFs until the folder is under the cap."""
    limit = PAGE_CACHE_MAX_BYTES if max_bytes is None else int(max_bytes)
    folder = Path(cache_dir)
    if limit < 0 or not folder.is_dir():
        return 0
    entries: list[tuple[int, str, int, Path]] = []
    total = 0
    try:
        candidates = list(folder.glob("*.pdf"))
    except OSError:
        return 0
    for path in candidates:
        try:
            if not path.is_file():
                continue
            info = path.stat()
        except OSError:
            continue
        entries.append((info.st_mtime_ns, path.name, info.st_size, path))
        total += info.st_size
    if total <= limit:
        return 0
    entries.sort(key=lambda item: (item[0], item[1]))
    removed = 0
    for _mtime, _name, size, path in entries:
        if total <= limit:
            break
        try:
            path.unlink()
        except OSError:
            continue
        total -= size
        removed += 1
    return removed


def _page_cache_dir(out_path: Path) -> Path:
    """Folder for cached single-page searchable PDFs (outside derivatives)."""
    parent = Path(out_path).resolve().parent
    if parent.parent.name == "derivatives":
        return page_cache_dir(parent.parent.parent)
    return parent / ".pagecache"


def _jpeg_page(image_path: Path) -> tuple[bytes, float, float]:
    """Return JPEG bytes at quality 80 and the page size in points."""
    from PIL import Image

    with Image.open(image_path) as image:
        width_px, height_px = image.size
        if image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info
        ):
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.split()[-1])
            rgb = background
        else:
            rgb = image.convert("RGB")
        buffer = io.BytesIO()
        rgb.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    width_pt = width_px * 72.0 / RENDER_DPI
    height_pt = height_px * 72.0 / RENDER_DPI
    return buffer.getvalue(), width_pt, height_pt


def _strip_tesseract_image(text_doc: object, page: object) -> None:
    """Remove the image Tesseract draws so only its invisible text stays."""
    try:
        parts = page.get_contents()
        if not parts:
            return
        contents = page.read_contents().decode("latin-1")
        cleaned = _IMAGE_LINE_RE.sub("", contents)
        if cleaned == contents:
            return
        text_doc.update_stream(parts[0], cleaned.encode("latin-1"))
        text_doc.xref_set_key(page.xref, "Resources/XObject", "null")
    except Exception as exc:  # noqa: BLE001 - text layer still overlays if this fails
        logger.debug("Could not strip the OCR image: %s", exc)


def _build_page_pdf(image_path: Path, language: str) -> bytes:
    """Build one page PDF: JPEG page image plus Tesseract invisible text."""
    import pymupdf

    jpeg, width_pt, height_pt = _jpeg_page(image_path)
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=width_pt, height=height_pt)
        rect = pymupdf.Rect(0, 0, width_pt, height_pt)
        page.insert_image(rect, stream=jpeg, keep_proportion=False)
        text_pdf = _tesseract_pdf(image_path, language)
        try:
            text_doc = pymupdf.open(stream=text_pdf, filetype="pdf")
        except Exception as exc:
            raise FolioError(
                strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
            ) from exc
        try:
            if text_doc.page_count > 0:
                _strip_tesseract_image(text_doc, text_doc[0])
                page.show_pdf_page(
                    rect, text_doc, 0, overlay=True, keep_proportion=False
                )
        finally:
            text_doc.close()
        return doc.tobytes(garbage=3, deflate=True, no_new_id=True)
    finally:
        doc.close()


def _page_cache_path(cache_dir: Path, image_path: Path, language: str) -> Path:
    return page_cache_entry(cache_dir, image_path, language)


def _cached_page_bytes(
    cache_path: Path, image_path: Path, language: str, pymupdf: object
) -> bytes:
    if cache_path.is_file():
        try:
            data = cache_path.read_bytes()
            if data:
                doc = pymupdf.open(stream=data, filetype="pdf")
                try:
                    if doc.page_count == 1:
                        return data
                finally:
                    doc.close()
        except Exception as exc:  # noqa: BLE001 - a bad cache entry is rebuilt
            logger.debug("Searchable page cache miss: %s", type(exc).__name__)
    data = _build_page_pdf(image_path, language)
    try:
        write_bytes_atomic(cache_path, data)
        prune_page_cache(cache_path.parent)
    except OSError as exc:
        logger.debug("Could not cache a searchable page: %s", exc)
    return data


def make_searchable_pdf(
    page_images: list[Path],
    language: str,
    out_path: Path,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Build a searchable PDF from page images and Tesseract PDF output.

    Page images are embedded as JPEG at quality 80. Each page PDF is cached
    by image path and language, so a page whose chosen OCR variant did not
    change is copied from the cache and Tesseract is not run again. The
    optional ``progress`` callback gets ``(page_number, page_count)``.
    """
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(
            strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
        ) from exc

    out_path = Path(out_path)
    cache_dir = _page_cache_dir(out_path)
    total = len(page_images)
    out_doc = pymupdf.open()
    try:
        for index, image_path in enumerate(page_images, start=1):
            image_path = Path(image_path)
            if progress is not None:
                progress(index, total)
            cache_path = _page_cache_path(cache_dir, image_path, language)
            page_bytes = _cached_page_bytes(cache_path, image_path, language, pymupdf)
            page_doc = pymupdf.open(stream=page_bytes, filetype="pdf")
            try:
                if page_doc.page_count > 0:
                    out_doc.insert_pdf(page_doc, from_page=0, to_page=0)
            finally:
                page_doc.close()
        temp_dir = Path(tempfile.mkdtemp(prefix=".pdf-", dir=str(out_path.parent)))
        temp_file = temp_dir / "out.pdf"
        try:
            out_doc.save(str(temp_file), garbage=3, deflate=True, no_new_id=True)
            write_bytes_atomic(out_path, temp_file.read_bytes())
        finally:
            try:
                temp_file.unlink()
            except OSError:
                pass
            try:
                temp_dir.rmdir()
            except OSError:
                pass
        return out_path
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("Searchable PDF build failed: %s", exc)
        raise FolioError(
            strings.t("error_searchable_pdf_failed"), retryable=True, detail=str(exc)
        ) from exc
    finally:
        out_doc.close()
