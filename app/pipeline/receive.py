"""Receive step: supported file kinds, SHA-256 hashing, verified copy.

Original files are never changed. A copied original is written to a temporary
``.part`` file, its hash is checked against the source, and only then is it
moved into the originals store and made read-only.
"""

from __future__ import annotations

import hashlib
import logging
import os
import stat
from pathlib import Path

from app import strings
from app.errors import FolioError

logger = logging.getLogger("folio.pipeline")

KIND_BY_EXTENSION: dict[str, str] = {
    ".pdf": "pdf",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".tif": "image",
    ".tiff": "image",
}
SUPPORTED_EXTENSIONS = tuple(KIND_BY_EXTENSION)

CHUNK_SIZE = 1024 * 1024


def file_kind(path: Path | str) -> str | None:
    """Return 'pdf', 'image' or None for an unsupported file suffix."""
    return KIND_BY_EXTENSION.get(Path(path).suffix.lower())


def is_supported(path: Path | str) -> bool:
    return file_kind(path) is not None


def sha256_file(path: Path | str) -> str:
    """SHA-256 hex digest of a file, read in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def copy_and_hash(source: Path, temp_dest: Path) -> str:
    """Copy source to temp_dest, verify the copy's hash, and return the digest.

    Raises FolioError with a plain message on a copy or verify failure. The
    source file is only read, never changed.
    """
    temp_dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        source_hash = sha256_file(source)
        with open(source, "rb") as reader, open(temp_dest, "wb") as writer:
            while True:
                chunk = reader.read(CHUNK_SIZE)
                if not chunk:
                    break
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        copy_hash = sha256_file(temp_dest)
    except OSError as exc:
        logger.warning("Could not copy %s: %s", source.name, exc)
        safe_unlink(temp_dest)
        raise FolioError(
            strings.t("error_copy_failed"), retryable=True, detail=str(exc)
        ) from exc

    if copy_hash != source_hash:
        logger.warning("Copy hash does not match source for %s", source.name)
        safe_unlink(temp_dest)
        raise FolioError(strings.t("error_copy_mismatch"), retryable=True)

    return source_hash


def set_read_only(path: Path) -> None:
    """Set the stored original read-only where the filesystem allows it."""
    try:
        path.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    except OSError as exc:  # pragma: no cover - platform dependent
        logger.warning("Could not set %s read-only: %s", path.name, exc)


def finalize_copy(temp_path: Path, final_path: Path) -> None:
    """Move the verified copy into place and make it read-only."""
    final_path.parent.mkdir(parents=True, exist_ok=True)
    os.replace(temp_path, final_path)
    set_read_only(final_path)


def verify_original(path: Path | str, expected_sha256: str) -> bool:
    """Re-verify a stored original against its recorded SHA-256."""
    try:
        return sha256_file(path) == expected_sha256
    except OSError:
        return False


def safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:  # pragma: no cover - platform dependent
        logger.warning("Could not remove temporary file: %s", exc)
