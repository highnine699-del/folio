"""Helpers that make small valid and broken sample files for tests."""

from __future__ import annotations

from pathlib import Path

from PIL import Image


def make_pdf(path: Path, pages: int = 1, text: str = "Sample page") -> Path:
    """Small text PDF. The page is small so 300 dpi OCR stays quick in tests."""
    import pymupdf

    doc = pymupdf.open()
    for index in range(pages):
        page = doc.new_page(width=300, height=200)
        page.insert_text((24, 70), f"{text} {index + 1}", fontsize=14)
    doc.save(str(path))
    doc.close()
    return path


def make_blank_pdf(path: Path, pages: int = 1) -> Path:
    """PDF with empty pages and no text at all."""
    import pymupdf

    doc = pymupdf.open()
    for _index in range(pages):
        doc.new_page(width=300, height=200)
    doc.save(str(path))
    doc.close()
    return path


def make_encrypted_pdf(path: Path, password: str = "secret") -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Private page")
    doc.save(
        str(path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-pass",
        user_pw=password,
    )
    doc.close()
    return path


def make_corrupt_pdf(path: Path) -> Path:
    path.write_bytes(b"%PDF-1.4\nthis is not a real pdf\n")
    return path


def make_png(path: Path, color: str = "red") -> Path:
    Image.new("RGB", (120, 160), color).save(path, format="PNG")
    return path


def make_jpeg(path: Path, color: str = "blue") -> Path:
    Image.new("RGB", (120, 160), color).save(path, format="JPEG")
    return path


def make_tiff(path: Path, pages: int = 3) -> Path:
    first = Image.new("RGB", (120, 160), "white")
    rest = [Image.new("RGB", (120, 160), "lightgray") for _ in range(max(0, pages - 1))]
    first.save(path, format="TIFF", save_all=True, append_images=rest)
    return path


def make_corrupt_png(path: Path) -> Path:
    path.write_bytes(b"\x89PNG\r\n\x1a\nbroken")
    return path
