"""Generate degraded scans from clean pages with known text (spec 16.8).

Each sample is a clean page rendered at 300 dpi with PyMuPDF, then damaged:
rotated by up to 3 degrees, faded ink, noise, a shadow gradient, a
signature-like scribble and a stamp. The clean text is saved as ground truth.
The result is deterministic: the same code gives the same files.

Run ``python tests/fixtures/degraded_scans.py <output folder>`` to make the
sample scans by hand.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

DPI = 300

# Known text. Plain words and numbers so OCR can be measured fairly.
SAMPLES: tuple[dict[str, object], ...] = (
    {
        "name": "faded_letter",
        "text": (
            "OFFICE OF THE REGISTRAR\n"
            "\n"
            "This is to confirm that Ada Obi\n"
            "has completed her registration for\n"
            "the academic session 2026.\n"
            "\n"
            "Reference number 4821."
        ),
        "angle": -2.4,
        "fade": 0.42,
        "noise": 7.0,
        "seed": 11,
    },
    {
        "name": "skewed_memo",
        "text": (
            "INTERNAL MEMORANDUM\n"
            "\n"
            "From the accounts department\n"
            "Please approve the payment of\n"
            "school fees for the new term.\n"
            "\n"
            "Date 12 March 2026."
        ),
        "angle": 2.8,
        "fade": 0.48,
        "noise": 8.0,
        "seed": 23,
    },
)


def _clean_page_image(text: str):
    """Render text on a clean A4 page at 300 dpi as a grey image."""
    import numpy as np
    import pymupdf

    doc = pymupdf.open()
    try:
        page = doc.new_page(width=595, height=842)
        y = 96
        for line in text.splitlines():
            if line:
                page.insert_text((64, y), line, fontsize=16, fontname="helv")
            y += 34
        zoom = DPI / 72.0
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
        array = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        return array.copy()
    finally:
        doc.close()


def degrade_image(
    clean,
    *,
    angle: float,
    fade: float,
    noise: float,
    seed: int,
):
    """Damage a clean grey page image the way a bad scan looks."""
    import cv2
    import numpy as np

    rng = np.random.default_rng(seed)
    height, width = clean.shape[:2]
    image = 238.0 - (255.0 - clean.astype(np.float32)) * float(fade)

    # Uneven lighting: a shadow gradient across the page.
    xs = np.linspace(0.0, 1.0, width, dtype=np.float32)
    ys = np.linspace(0.0, 1.0, height, dtype=np.float32)
    shade = 1.0 - 0.35 * (0.6 * xs[None, :] + 0.4 * ys[:, None])
    image = image * shade

    # Noise.
    image = image + rng.normal(0.0, float(noise), size=image.shape)
    image = np.clip(image, 0, 255).astype(np.uint8)

    # Signature-like scribble near the bottom left.
    ink = 70
    points = np.array(
        [
            [int(width * 0.12), int(height * 0.80)],
            [int(width * 0.18), int(height * 0.76)],
            [int(width * 0.22), int(height * 0.83)],
            [int(width * 0.29), int(height * 0.77)],
            [int(width * 0.34), int(height * 0.82)],
            [int(width * 0.41), int(height * 0.79)],
        ],
        dtype=np.int32,
    )
    cv2.polylines(image, [points], False, ink, 5, cv2.LINE_AA)

    # Stamp outline and word near the top right.
    center = (int(width * 0.72), int(height * 0.20))
    cv2.circle(image, center, int(width * 0.085), 105, 8, cv2.LINE_AA)
    cv2.putText(
        image,
        "RECEIVED",
        (center[0] - int(width * 0.07), center[1] + 12),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.5,
        105,
        4,
        cv2.LINE_AA,
    )

    # Rotate by up to 3 degrees, filling the border with paper colour.
    if abs(angle) > 0.001:
        matrix = cv2.getRotationMatrix2D((width / 2.0, height / 2.0), angle, 1.0)
        image = cv2.warpAffine(
            image,
            matrix,
            (width, height),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=230,
        )
    return image


def generate_degraded_scans(out_dir: Path | str) -> list[dict[str, object]]:
    """Write the degraded scans, ground-truth text files and manifest.json."""
    import cv2

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, object]] = []
    for sample in SAMPLES:
        name = str(sample["name"])
        text = str(sample["text"])
        clean = _clean_page_image(text)
        degraded = degrade_image(
            clean,
            angle=float(sample["angle"]),
            fade=float(sample["fade"]),
            noise=float(sample["noise"]),
            seed=int(sample["seed"]),
        )
        scan_path = out / f"{name}.png"
        cv2.imwrite(str(scan_path), degraded)
        truth_path = out / f"{name}.txt"
        truth_path.write_text(text, encoding="utf-8")
        manifest.append(
            {
                "name": name,
                "scan_path": str(scan_path),
                "ground_truth_path": str(truth_path),
                "ground_truth": text,
            }
        )
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    return manifest


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("sample_scans")
    entries = generate_degraded_scans(target)
    print(f"Wrote {len(entries)} degraded scans to {target}")
