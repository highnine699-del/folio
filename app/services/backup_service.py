"""BackupService: tested backup and restore (Phase 12, part 1).

A backup is one zip file named ``folio-backup-<stamp>.zip``. It holds:

- ``manifest.json``: format number, app version, time, file list with sizes
  and SHA-256 hashes, and row counts.
- ``db/folio.db``: a consistent copy of the SQLite database, made with the
  SQLite backup API so committed WAL data is included.
- ``originals/``, ``derivatives/``, ``archive/``, ``templates/``: stored
  files, working files, archived files and letter templates.
- ``settings/``: plain settings files, except ``google_client.json``.

Logs, the incoming folder, the recycle folder, generated letters, the page
cache and the operating system keyring are not in a backup. Google tokens and
API keys stay in the keyring and must be connected again after a restore.

A restore is verified before anything is written, goes only into a folder
without Folio data, and never overwrites the live data folder of the running
app. A database row is added to the restored audit log so the restore itself
is recorded. The archive root setting is reset so the restored archive folder
under the target data root is used.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from sqlalchemy.orm import Session, sessionmaker

from app import __version__, strings
from app.config import AppConfig
from app.db.models import AuditLog, Document, Page, ProvenanceLog, utcnow
from app.errors import FolioError, ValidationError
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.backup")

BACKUP_FORMAT = 1
BACKUP_PREFIX = "folio-backup-"
MANIFEST_NAME = "manifest.json"
DB_MEMBER = "db/folio.db"
DATA_FOLDERS = ("originals", "derivatives", "archive", "templates", "settings")
FILE_FOLDERS = ("originals", "derivatives", "templates")
SETTINGS_EXCLUDED = ("google_client.json",)
REQUIRED_TABLES = (
    "users",
    "documents",
    "pages",
    "source_files",
    "audit_log",
    "provenance_log",
    "app_settings",
    "pages_fts",
)
COUNT_KEYS = ("documents", "pages", "audit_rows", "provenance_rows")
CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class BackupInfo:
    path: str
    created_at: str
    version: str
    file_count: int
    total_bytes: int
    documents: int
    pages: int
    audit_rows: int
    provenance_rows: int
    skipped: tuple[str, ...] = ()


def _invalid() -> FolioError:
    return FolioError(strings.t("error_backup_invalid"))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_database(source: Path, dest: Path) -> None:
    """Copy the live database in one consistent step, including WAL data."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source), timeout=10.0)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()


def _row_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        return {
            "documents": int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]),
            "pages": int(conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]),
            "audit_rows": int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]),
            "provenance_rows": int(
                conn.execute("SELECT COUNT(*) FROM provenance_log").fetchone()[0]
            ),
        }
    finally:
        conn.close()


def _database_problem(db_path: Path) -> bool:
    """True when the database file is damaged or missing expected tables."""
    if not db_path.is_file():
        return True
    try:
        conn = sqlite3.connect(str(db_path), timeout=10.0)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            if row is None or str(row[0]).lower() != "ok":
                return True
            names = {
                str(name)
                for (name,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
                ).fetchall()
            }
        finally:
            conn.close()
    except sqlite3.Error:
        return True
    return any(table not in names for table in REQUIRED_TABLES)


def _safe_member(name: str) -> bool:
    if not name or "\\" in name or name.startswith("/") or ":" in name:
        return False
    parts = PurePosixPath(name).parts
    if any(part in ("", ".", "..") for part in parts):
        return False
    if name == MANIFEST_NAME or name == DB_MEMBER:
        return True
    return parts[0] in DATA_FOLDERS and len(parts) > 1


def _extract_and_verify(source_path: Path, staging: Path) -> BackupInfo:
    """Unpack a backup into staging and check every hash, size and the database."""
    try:
        archive = zipfile.ZipFile(source_path)
    except (zipfile.BadZipFile, OSError):
        raise _invalid() from None
    with archive:
        try:
            raw_manifest = archive.read(MANIFEST_NAME)
        except KeyError:
            raise _invalid() from None
        try:
            manifest = json.loads(raw_manifest.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise _invalid() from None
        if not isinstance(manifest, dict) or manifest.get("format") != BACKUP_FORMAT:
            raise _invalid()
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            raise _invalid()

        listed: set[str] = {MANIFEST_NAME}
        clean_entries: list[dict[str, object]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise _invalid()
            name = entry.get("path")
            size = entry.get("size")
            digest = entry.get("sha256")
            if (
                not isinstance(name, str)
                or not _safe_member(name)
                or not isinstance(size, int)
                or isinstance(size, bool)
                or size < 0
                or not isinstance(digest, str)
            ):
                raise _invalid()
            if name in listed:
                raise _invalid()
            listed.add(name)
            clean_entries.append({"path": name, "size": size, "sha256": digest})

        if set(archive.namelist()) != listed:
            raise _invalid()

        staging.mkdir(parents=True, exist_ok=True)
        total = 0
        for entry in clean_entries:
            name = str(entry["path"])
            target = staging / PurePosixPath(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            hasher = hashlib.sha256()
            written = 0
            try:
                with archive.open(name) as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(CHUNK_BYTES)
                        if not chunk:
                            break
                        hasher.update(chunk)
                        written += len(chunk)
                        dst.write(chunk)
            except (zipfile.BadZipFile, OSError):
                raise _invalid() from None
            if written != entry["size"] or hasher.hexdigest() != entry["sha256"]:
                raise _invalid()
            total += written

    db_path = staging / "db" / "folio.db"
    if _database_problem(db_path):
        raise _invalid()

    counts = manifest.get("counts")
    if not isinstance(counts, dict):
        raise _invalid()
    expected: dict[str, int] = {}
    for key in COUNT_KEYS:
        value = counts.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise _invalid()
        expected[key] = value
    try:
        actual = _row_counts(db_path)
    except sqlite3.Error:
        raise _invalid() from None
    if actual != expected:
        raise _invalid()

    skipped = manifest.get("skipped")
    skipped_lines = tuple(str(item) for item in skipped) if isinstance(skipped, list) else ()
    return BackupInfo(
        path=str(source_path),
        created_at=str(manifest.get("created_at") or ""),
        version=str(manifest.get("version") or ""),
        file_count=len(clean_entries),
        total_bytes=total,
        documents=actual["documents"],
        pages=actual["pages"],
        audit_rows=actual["audit_rows"],
        provenance_rows=actual["provenance_rows"],
        skipped=skipped_lines,
    )


def verify_backup_archive(source: Path | str, staging: Path | str) -> BackupInfo:
    """Verify one backup archive and unpack it into an empty staging folder."""
    source_path = Path(source).expanduser()
    if not source_path.is_file():
        raise FolioError(strings.t("error_backup_missing"))
    return _extract_and_verify(source_path, Path(staging))


def _target_has_data(target: Path) -> bool:
    """True when a data folder already holds Folio records or stored files."""
    db_file = target / "db" / "folio.db"
    if db_file.exists():
        try:
            conn = sqlite3.connect(str(db_file), timeout=10.0)
            try:
                for table in ("users", "documents", "source_files", "audit_log"):
                    count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    if count:
                        return True
            finally:
                conn.close()
        except sqlite3.Error:
            return True
    for name in ("originals", "derivatives", "archive", "templates"):
        folder = target / name
        if folder.is_dir() and any(path.is_file() for path in folder.rglob("*")):
            return True
    return False


def _prepare_restored_database(db_path: Path, restored_by: str) -> None:
    """Point the archive at the restored folder and record the restore."""
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        conn.execute("UPDATE app_settings SET value = '' WHERE key = 'archive_root'")
        user_id: int | None = None
        row = conn.execute(
            "SELECT id FROM users WHERE name = ? AND role = 'supervisor'", (restored_by,)
        ).fetchone()
        if row is not None:
            user_id = int(row[0])
        conn.execute(
            "INSERT INTO audit_log (user_id, event_class, action, target, at) "
            "VALUES (?, 'admin', 'restore_backup', 'backup', ?)",
            (user_id, utcnow()),
        )
        conn.commit()
    finally:
        conn.close()


def restore_backup_files(
    source: Path | str, target_root: Path | str, *, restored_by: str = ""
) -> BackupInfo:
    """Verify a backup and restore it into an empty data folder.

    All checks run on a staging copy before any file is moved into the target.
    If a move fails, the moved files go back to staging and the target keeps
    no partial restore.
    """
    source_path = Path(source).expanduser()
    if not source_path.is_file():
        raise FolioError(strings.t("error_backup_missing"))
    target = Path(target_root).expanduser().resolve()
    if _target_has_data(target):
        raise ValidationError(strings.t("error_restore_target_not_empty"))

    staging = Path(tempfile.mkdtemp(prefix="folio-restore-"))
    moved: list[tuple[Path, Path]] = []
    tmp_db: Path | None = None
    try:
        info = _extract_and_verify(source_path, staging)
        try:
            _prepare_restored_database(staging / "db" / "folio.db", restored_by)
        except sqlite3.Error:
            raise _invalid() from None
        try:
            target.mkdir(parents=True, exist_ok=True)
            for folder in DATA_FOLDERS:
                src_dir = staging / folder
                if not src_dir.is_dir():
                    continue
                for path in sorted(src_dir.rglob("*")):
                    if not path.is_file():
                        continue
                    rel = path.relative_to(staging)
                    dst = target / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(path), str(dst))
                    moved.append((dst, path))
            db_dst = target / "db" / "folio.db"
            db_dst.parent.mkdir(parents=True, exist_ok=True)
            tmp_db = db_dst.with_name(db_dst.name + ".restore-part")
            shutil.copyfile(staging / "db" / "folio.db", tmp_db)
            for suffix in ("-wal", "-shm"):
                stale = target / "db" / f"folio.db{suffix}"
                if stale.exists():
                    stale.unlink()
            os.replace(tmp_db, db_dst)
            tmp_db = None
        except OSError as exc:
            logger.warning("Restore move failed: %s", exc)
            if tmp_db is not None:
                try:
                    tmp_db.unlink(missing_ok=True)
                except OSError:
                    pass
            for dst, src in reversed(moved):
                try:
                    if dst.exists() and not src.exists():
                        src.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(dst), str(src))
                except OSError:  # pragma: no cover - best effort rollback
                    logger.warning("Could not move a restored file back")
            raise FolioError(strings.t("error_restore_failed"), retryable=True) from exc
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    return BackupInfo(
        path=str(target),
        created_at=info.created_at,
        version=info.version,
        file_count=info.file_count,
        total_bytes=info.total_bytes,
        documents=info.documents,
        pages=info.pages,
        audit_rows=info.audit_rows,
        provenance_rows=info.provenance_rows,
        skipped=info.skipped,
    )


class BackupService:
    """Supervisor-only backup, verification and restore."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: AppConfig,
        settings: SettingsService,
        audit=None,
    ) -> None:
        self._session_factory = session_factory
        self._config = config
        self._settings = settings
        self._audit = audit

    def _archive_root(self) -> Path:
        try:
            value = self._settings.get(SYSTEM_ACTOR, "archive_root")
        except FolioError:
            value = ""
        return Path(value).expanduser() if value else self._config.archive_dir

    def _archive_entries(self, session: Session) -> tuple[list[tuple[Path, str]], list[str]]:
        root = self._archive_root()
        rows = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.stage == "archived")
            .order_by(ProvenanceLog.id)
            .all()
        )
        items: list[tuple[Path, str]] = []
        skipped: list[str] = []
        seen: set[str] = set()
        for row in rows:
            detail = row.detail_json or ""
            try:
                rel = json.loads(detail).get("archive_path")
            except (ValueError, TypeError, AttributeError):
                rel = None
            if not rel or not isinstance(rel, str) or rel in seen:
                continue
            seen.add(rel)
            posix = PurePosixPath(rel.replace("\\", "/"))
            if posix.is_absolute() or ".." in posix.parts:
                skipped.append(f"archive/{rel} (unsafe path)")
                continue
            full_path = root.joinpath(*posix.parts)
            if full_path.is_file():
                items.append((full_path, f"archive/{posix.as_posix()}"))
            else:
                skipped.append(f"archive/{posix.as_posix()} (file not found)")
        return items, skipped

    def _file_entries(self) -> tuple[list[tuple[Path, str]], list[str]]:
        items: list[tuple[Path, str]] = []
        skipped: list[str] = []
        for folder in FILE_FOLDERS:
            base = self._config.data_root / folder
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file() or path.name.endswith(".part"):
                    continue
                rel = path.relative_to(base).as_posix()
                items.append((path, f"{folder}/{rel}"))
        settings_dir = self._config.settings_dir
        if settings_dir.is_dir():
            for path in sorted(settings_dir.rglob("*")):
                if not path.is_file():
                    continue
                rel = path.relative_to(settings_dir).as_posix()
                if path.name in SETTINGS_EXCLUDED:
                    skipped.append(f"settings/{rel} (secret file, not backed up)")
                    continue
                items.append((path, f"settings/{rel}"))
        return items, skipped

    @staticmethod
    def _free_name(destination: Path, stamp: str) -> Path:
        name = f"{BACKUP_PREFIX}{stamp}.zip"
        candidate = destination / name
        index = 2
        while candidate.exists():
            candidate = destination / f"{BACKUP_PREFIX}{stamp}_{index}.zip"
            index += 1
        return candidate

    @authorize("manage_backup")
    def create_backup(self, actor: ActorContext, destination_dir: Path | str) -> BackupInfo:
        """Write one verified backup zip into the chosen folder."""
        destination = Path(destination_dir).expanduser()
        try:
            destination.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FolioError(strings.t("error_backup_write"), retryable=True) from exc

        with self._session_factory() as session:
            archive_items, skipped_archive = self._archive_entries(session)
            documents = session.query(Document).count()
            pages = session.query(Page).count()
            audit_rows = session.query(AuditLog).count()
            provenance_rows = session.query(ProvenanceLog).count()
        file_items, skipped_files = self._file_entries()
        skipped = skipped_files + skipped_archive

        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        final_path = self._free_name(destination, stamp)
        part_path = final_path.with_name(final_path.name + ".part")
        staging = Path(tempfile.mkdtemp(prefix="folio-backup-"))
        check_dir = Path(tempfile.mkdtemp(prefix="folio-backup-check-"))
        try:
            snapshot = staging / "db" / "folio.db"
            try:
                _snapshot_database(self._config.db_path, snapshot)
            except sqlite3.Error as exc:
                logger.warning("Backup database snapshot failed: %s", exc)
                raise FolioError(strings.t("error_backup_write"), retryable=True) from exc
            entries = [*file_items, *archive_items, (snapshot, DB_MEMBER)]
            manifest_files: list[dict[str, object]] = []
            total = 0
            with zipfile.ZipFile(part_path, "w", zipfile.ZIP_DEFLATED) as archive:
                for source_path, arcname in entries:
                    try:
                        size = source_path.stat().st_size
                        digest = _sha256_file(source_path)
                    except OSError as exc:
                        logger.warning("Backup could not read one file: %s", exc)
                        raise FolioError(
                            strings.t("error_backup_write"), retryable=True
                        ) from exc
                    archive.write(source_path, arcname)
                    manifest_files.append(
                        {"path": arcname, "size": size, "sha256": digest}
                    )
                    total += size
                manifest = {
                    "format": BACKUP_FORMAT,
                    "version": __version__,
                    "created_at": utcnow(),
                    "created_by": actor.name,
                    "counts": {
                        "documents": documents,
                        "pages": pages,
                        "audit_rows": audit_rows,
                        "provenance_rows": provenance_rows,
                    },
                    "skipped": skipped,
                    "files": manifest_files,
                }
                archive.writestr(
                    MANIFEST_NAME, json.dumps(manifest, indent=2, sort_keys=True)
                )
            os.replace(part_path, final_path)
        except OSError as exc:
            for leftover in (part_path, final_path):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            logger.warning("Backup write failed: %s", exc)
            raise FolioError(strings.t("error_backup_write"), retryable=True) from exc
        except FolioError:
            for leftover in (part_path, final_path):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        try:
            info = _extract_and_verify(final_path, check_dir)
        except FolioError:
            try:
                final_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        finally:
            shutil.rmtree(check_dir, ignore_errors=True)

        if self._audit is not None:
            self._audit.record(actor, "admin", "create_backup", "backup")
        logger.info(
            "Backup written: %s files, %s bytes", info.file_count, info.total_bytes
        )
        return info

    @authorize("manage_backup")
    def verify_backup(self, actor: ActorContext, archive_path: Path | str) -> BackupInfo:
        """Check a backup file without changing any data folder."""
        staging = Path(tempfile.mkdtemp(prefix="folio-backup-check-"))
        try:
            return verify_backup_archive(archive_path, staging)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    @authorize("manage_backup")
    def restore_backup(
        self, actor: ActorContext, source: Path | str, target_root: Path | str
    ) -> BackupInfo:
        """Restore a backup into a different, empty data folder."""
        source_path = Path(source).expanduser()
        if not source_path.is_file():
            raise FolioError(strings.t("error_backup_missing"))
        target = Path(target_root).expanduser().resolve()
        live_root = self._config.data_root.expanduser().resolve()
        if target == live_root:
            raise ValidationError(strings.t("error_restore_live_root"))
        info = restore_backup_files(source_path, target, restored_by=actor.name)
        if self._audit is not None:
            self._audit.record(actor, "admin", "restore_backup", "backup")
        logger.info("Backup restored: %s documents, %s files", info.documents, info.file_count)
        return info
