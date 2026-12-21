"""Probe step: read the page count and check the file is readable.

PDF page counts come from PyMuPDF. Images (JPG, PNG and multi-page TIFF) are
checked with Pillow. A damaged or password-protected file raises a plain
FolioError and leaves the caller to record a failed job with no partial rows.
"""

from __future__ import annotations

import logging
from pathlib import Path

from app import strings
from app.errors import FolioError

logger = logging.getLogger("folio.pipeline")


def probe_page_count(path: Path | str, kind: str) -> int:
    """Return the number of pages. Raises FolioError when unreadable."""
    if kind == "pdf":
        return _pdf_page_count(Path(path))
    if kind == "image":
        return _image_page_count(Path(path))
    raise FolioError(strings.t("error_unsupported_file"), retryable=False)


def _pdf_page_count(path: Path) -> int:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(strings.t("error_pdf_unreadable"), detail=str(exc)) from exc

    doc = None
    try:
        doc = pymupdf.open(str(path))
        if doc.needs_pass:
            raise FolioError(
                strings.t("error_pdf_unreadable"), retryable=False, detail="password protected"
            )
        count = doc.page_count
        if count < 1:
            raise FolioError(
                strings.t("error_pdf_unreadable"), retryable=False, detail="no pages"
            )
        return count
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("PDF probe failed: %s", exc)
        raise FolioError(
            strings.t("error_pdf_unreadable"), retryable=False, detail=str(exc)
        ) from exc
    finally:
        if doc is not None:
            try:
                doc.close()
            except (RuntimeError, ValueError, OSError) as exc:  # pragma: no cover
                logger.debug("Could not close PDF: %s", exc)


def _image_page_count(path: Path) -> int:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(strings.t("error_image_unreadable"), detail=str(exc)) from exc

    try:
        with Image.open(path) as image:
            frames = max(1, int(getattr(image, "n_frames", 1)))
            if frames > 1:
                for index in range(frames):
                    image.seek(index)
                    image.load()
            else:
                image.load()
            return frames
    except Exception as exc:
        logger.warning("Image probe failed: %s", exc)
        raise FolioError(
            strings.t("error_image_unreadable"), retryable=False, detail=str(exc)
        ) from exc
