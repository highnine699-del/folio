"""Startup recovery helpers: remove unfinished temporary files after a crash.

Only ``*.part`` files and explicitly recorded archive journal entries are
handled. Archive folders are never scanned and nothing inside an archive
folder is ever deleted.
"""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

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


def _archived_paths(session_factory: sessionmaker[Session]) -> set[str]:
    """Relative archive paths that have an ``archived`` provenance row."""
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
    return referenced


def _quarantine(config: AppConfig, source: Path) -> Path:
    """Move one recorded archive file into ``recycle/orphans`` and return it."""
    orphans = config.recycle_dir / "orphans"
    orphans.mkdir(parents=True, exist_ok=True)
    target = orphans / f"{source.stem}-{uuid.uuid4().hex[:8]}{source.suffix}"
    shutil.move(str(source), str(target))
    return target


def recover_archive_journal(
    config: AppConfig, session_factory: sessionmaker[Session]
) -> int:
    """Resolve pending archive journal records left by a crash.

    Each record names one exact target file. When the archived provenance row
    does not exist, that one file is moved to ``recycle/orphans`` (never
    deleted). When the row exists, the record is simply cleared. Archive
    folders are never scanned. Returns the number of files moved.
    """
    journal_dir = config.journal_dir
    if not journal_dir.is_dir():
        return 0
    try:
        records = sorted(journal_dir.glob("*.json"))
    except OSError:
        return 0
    if not records:
        return 0
    referenced = _archived_paths(session_factory)
    moved = 0
    for record in records:
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            logger.warning("Ignored an unreadable archive journal record: %s", record.name)
            continue
        if not isinstance(data, dict):
            logger.warning("Ignored an invalid archive journal record: %s", record.name)
            continue
        archive_path = str(data.get("archive_path") or "").replace("\\", "/").lstrip("/")
        target_raw = data.get("target")
        if not archive_path or not target_raw:
            logger.warning("Ignored an incomplete archive journal record: %s", record.name)
            continue
        if archive_path in referenced:
            # The database commit succeeded; the record was just not cleared.
            try:
                record.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("Could not clear archive journal record: %s", exc)
            continue
        source = Path(str(target_raw))
        if not source.is_file():
            try:
                record.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("Could not clear archive journal record: %s", exc)
            continue
        try:
            destination = _quarantine(config, source)
        except OSError as exc:
            logger.warning(
                "Could not move uncommitted archive file %s to recycle: %s",
                archive_path,
                exc,
            )
            continue
        moved += 1
        logger.info(
            "Moved uncommitted archive file %s to recycle/orphans/%s",
            archive_path,
            destination.name,
        )
        try:
            record.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Could not clear archive journal record: %s", exc)
    return moved
