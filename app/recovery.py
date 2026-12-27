"""Startup recovery helpers: remove unfinished temporary files after a crash."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from app.config import AppConfig
from app.db.models import ProvenanceLog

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


def cleanup_orphan_archive_files(
    session_factory: sessionmaker, archive_roots: Iterable[Path | str]
) -> int:
    """Remove archive PDFs that have no archived provenance row.

    Only files inside the archive roots are touched. A file is kept when its
    path relative to the root matches the ``archive_path`` of an archived
    provenance row. Returns the number of files removed.
    """
    referenced: set[str] = set()
    with session_factory() as session:
        rows = (
            session.query(ProvenanceLog.detail_json)
            .filter(ProvenanceLog.stage == "archived")
            .all()
        )
    for (detail_json,) in rows:
        if not detail_json:
            continue
        try:
            detail = json.loads(detail_json)
        except (ValueError, TypeError):
            continue
        if not isinstance(detail, dict):
            continue
        archive_path = detail.get("archive_path")
        if not archive_path:
            continue
        referenced.add(str(archive_path).replace("\\", "/").lstrip("/"))

    removed = 0
    seen_roots: set[Path] = set()
    for root in archive_roots:
        try:
            folder = Path(root).expanduser()
            resolved = folder.resolve()
        except OSError:
            continue
        if resolved in seen_roots or not resolved.is_dir():
            continue
        seen_roots.add(resolved)
        try:
            candidates = list(folder.rglob("*.pdf"))
        except OSError:
            continue
        for path in candidates:
            try:
                if not path.is_file():
                    continue
                relative = path.relative_to(folder).as_posix()
            except (OSError, ValueError):
                continue
            if relative in referenced:
                continue
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                logger.debug("Could not remove orphan archive file %s: %s", relative, exc)
    return removed
