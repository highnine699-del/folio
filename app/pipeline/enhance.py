"""Enhancement: deskew, remove noise, correct uneven lighting, boost faded ink.

The enhanced page is always a separate derivative file. The original page
render is never changed, so signatures and stamps stay as scanned in the
original record. Enhancement is deterministic: the same input image gives the
same output bytes.
"""

from __future__ import annotations

import logging
from pathlib import Path

from app import strings
from app.errors import FolioError
from app.pipeline.render import write_bytes_atomic

logger = logging.getLogger("folio.pipeline")

# Small angles in degrees. Scans are usually within a few degrees of straight.
DESKEW_LIMIT = 6.0
DESKEW_COARSE_STEP = 0.5
DESKEW_FINE_STEP = 0.1


def enhance_page(render_path: Path, enhanced_path: Path) -> Path:
    """Clean one original page render and write the enhanced PNG file."""
    try:
        import cv2
        import numpy as np
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise FolioError(
            strings.t("error_enhance_failed"), retryable=True, detail=str(exc)
        ) from exc

    try:
        image = cv2.imread(str(render_path), cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise FolioError(strings.t("error_enhance_failed"), retryable=True)
        cleaned = _fix_lighting(image, np)
        cleaned = _denoise(cleaned, cv2)
        cleaned = _deskew(cleaned, cv2, np)
        cleaned = _boost_ink_contrast(cleaned, np)
        ok, buffer = cv2.imencode(".png", cleaned)
        if not ok:
            raise FolioError(strings.t("error_enhance_failed"), retryable=True)
        write_bytes_atomic(Path(enhanced_path), buffer.tobytes())
        return Path(enhanced_path)
    except FolioError:
        raise
    except Exception as exc:
        logger.warning("Enhance failed: %s", exc)
        raise FolioError(
            strings.t("error_enhance_failed"), retryable=True, detail=str(exc)
        ) from exc


def _fix_lighting(gray, np):
    """Correct uneven lighting and shadows by dividing out the paper brightness.

    The paper brightness is estimated on a small copy so noise and ink strokes
    do not disturb it, then scaled back up and divided out. Paper becomes
    near-white everywhere even under a shadow gradient.
    """
    import cv2

    height, width = gray.shape[:2]
    scale = min(1.0, 400.0 / max(height, width))
    small = cv2.resize(
        gray,
        (max(1, int(width * scale)), max(1, int(height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    kernel_size = max(9, (min(small.shape[:2]) // 20) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    background = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    background = cv2.GaussianBlur(background, (0, 0), max(1.0, kernel_size / 3.0))
    background = cv2.resize(
        background, (width, height), interpolation=cv2.INTER_LINEAR
    ).astype(np.float32)
    normalised = 255.0 * gray.astype(np.float32) / np.maximum(background, 1.0)
    return np.clip(normalised, 0, 255).astype(np.uint8)


def _denoise(gray, cv2):
    """Remove small speckle noise without blurring letter edges."""
    return cv2.medianBlur(gray, 3)


def _deskew(gray, cv2, np):
    """Straighten the page using a projection-profile angle search."""
    # Work on a small copy so the angle search is fast. Multiply the angle
    # result back to full resolution (angles do not change with scale).
    height, width = gray.shape[:2]
    scale = 1000.0 / max(height, width) if max(height, width) > 1000 else 1.0
    if scale < 1.0:
        small = cv2.resize(
            gray, (max(1, int(width * scale)), max(1, int(height * scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small = gray
    ink = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    coarse = _best_angle(ink, np, cv2, -DESKEW_LIMIT, DESKEW_LIMIT, DESKEW_COARSE_STEP)
    fine = _best_angle(
        ink,
        np,
        cv2,
        coarse - DESKEW_COARSE_STEP,
        coarse + DESKEW_COARSE_STEP,
        DESKEW_FINE_STEP,
    )
    if abs(fine) < 0.05:
        return gray
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, fine, 1.0)
    return cv2.warpAffine(
        gray,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=255,
    )


def _best_angle(ink, np, cv2, start: float, stop: float, step: float) -> float:
    height, width = ink.shape[:2]
    center = (width / 2.0, height / 2.0)
    best_angle = 0.0
    best_score = -1.0
    angle = start
    while angle <= stop + 1e-9:
        matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
        rotated = cv2.warpAffine(
            ink,
            matrix,
            (width, height),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        rows = rotated.sum(axis=1, dtype=np.float64)
        score = float(np.sum(rows * rows))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
        angle += step
    return best_angle


def _boost_ink_contrast(gray, np):
    """Stretch faded ink to dark and paper to white."""
    low = float(np.percentile(gray, 1.0))
    high = float(np.percentile(gray, 99.5))
    if high - low < 40.0:
        # Almost no ink on the page (for example a blank page): leave it as is.
        return gray
    # Paper is never treated as ink, even when the page has almost no text.
    low = min(low, 190.0)
    high = max(high, low + 20.0)
    values = gray.astype(np.float32)
    stretched = np.clip((values - low) * 255.0 / (high - low), 0, 255)
    # Slightly darken mid-tones so faded ink reads as ink, not as grey paper.
    boosted = 255.0 * np.power(stretched / 255.0, 1.2)
    return np.clip(boosted, 0, 255).astype(np.uint8)
