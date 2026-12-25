"""Startup recovery helpers: remove unfinished temporary files after a crash."""

from __future__ import annotations

import logging

from app.config import AppConfig

logger = logging.getLogger("folio.recovery")


def cleanup_part_files(config: AppConfig) -> int:
    """Remove ``*.part`` files left behind when Folio closed mid-write.

    Only temporary part files are removed. Stored originals and derivatives
    are never touched. Returns the number of files removed.
    """
    removed = 0
    for folder in (config.originals_dir, config.derivatives_dir):
        if not folder.is_dir():
            continue
        try:
            candidates = list(folder.rglob("*.part"))
        except OSError:
            continue
        for path in candidates:
            if not path.is_file():
                continue
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                logger.debug("Could not remove stale part file %s: %s", path.name, exc)
    return removed
