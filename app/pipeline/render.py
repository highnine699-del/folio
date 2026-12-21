"""Render pages to images at 300 dpi and save them as derivatives.

PDF pages are rendered with PyMuPDF at 300 dpi. Image sources (JPG, PNG and
multi-page TIFF) are saved frame by frame as PNG images. Output names are
fixed per source and page, so running the stage again replaces the same file
and never makes a second copy.
"""

from __future__ import annotations

import io
import logging
import os
from pathlib import Path

from app import strings
from app.errors import FolioError

logger = logging.getLogger("folio.pipeline")

RENDER_DPI = 300


def page_image_name(page_no: int, variant: str) -> str:
    """Fixed derivative name for one page and variant ('original' or 'enhanced')."""
    return f"p{page_no:04d}-{variant}.png"


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write bytes to a temporary file next to ``path`` and move it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.part")
    try:
        with open(temp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def render_page(original_path: Path, kind: str, page_no: int, target: Path) -> Path:
    """Render one 1-based page of the stored original to ``target``."""
    if kind == "pdf":
        return _render_pdf_page(Path(original_path), page_no, Path(target))
    if kind == "image":
        return _render_image_page(Path(original_path), page_no, Path(target))
    raise FolioError(strings.t("error_unsupported_file"), retryable=False)


def _render_pdf_page(pdf_path: Path, page_no: int, target: Path) -> Path:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(strings.t("error_render_failed"), retryable=True, detail=str(exc)) from exc

    doc = None
    try:
        doc = pymupdf.open(str(pdf_path))
        if doc.needs_pass:
            raise FolioError(strings.t("error_pdf_unreadable"), retryable=False)
        index = page_no - 1
        if index < 0 or index >= doc.page_count:
            raise FolioError(
                strings.t("error_render_failed"), retryable=True, detail="page out of range"
            )
        zoom = RENDER_DPI / 72.0
        pix = doc.load_page(index).get_pixmap(
            matrix=pymupdf.Matrix(zoom, zoom), alpha=False
        )
        write_bytes_atomic(target, pix.tobytes("png"))
        return target
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("PDF render failed for page %s: %s", page_no, exc)
        raise FolioError(
            strings.t("error_render_failed"), retryable=True, detail=str(exc)
        ) from exc
    finally:
        if doc is not None:
            try:
                doc.close()
            except (RuntimeError, ValueError, OSError):  # pragma: no cover
                pass


def _render_image_page(image_path: Path, page_no: int, target: Path) -> Path:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(strings.t("error_render_failed"), retryable=True, detail=str(exc)) from exc

    try:
        with Image.open(image_path) as image:
            frames = max(1, int(getattr(image, "n_frames", 1)))
            index = page_no - 1
            if index < 0 or index >= frames:
                raise FolioError(
                    strings.t("error_render_failed"), retryable=True, detail="page out of range"
                )
            image.seek(index)
            frame = image.convert("RGB")
            buffer = io.BytesIO()
            frame.save(buffer, format="PNG", dpi=(RENDER_DPI, RENDER_DPI))
        write_bytes_atomic(target, buffer.getvalue())
        return target
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("Image render failed for page %s: %s", page_no, exc)
        raise FolioError(
            strings.t("error_render_failed"), retryable=True, detail=str(exc)
        ) from exc
