"""RetentionService: supervisor-controlled removal of document files.

Section 11: no automatic deletion anywhere. Deleting a document is a
supervisor action that moves it to a recycle area first. The audit entry
never identifies the content. Audit and provenance history are never edited;
one ``removed`` provenance row records what happened.

Files are moved (not deleted) to ``<data root>/recycle/doc-<id>-<stamp>/``.
The document row stays so its history remains readable. Its identifying
fields are cleared and its search index rows are removed.
"""

from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import (
    AuditLog,
    Document,
    DocumentFile,
    DocumentSourceRange,
    Page,
    ProvenanceLog,
    SourceFile,
    utcnow,
)
from app.errors import FolioError, NotFoundError, ValidationError
from app.pipeline import ocr
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.retention")


@dataclass(frozen=True)
class RemovalFile:
    role: str
    path: str  # full path shown in the preview
    relative_to_root: str | None  # set when the file lives under the data root
    size_bytes: int
    exists: bool


@dataclass(frozen=True)
class RemovalPlan:
    document_id: int
    title: str
    status: str
    files: tuple[RemovalFile, ...]
    total_bytes: int
    already_removed: bool
    shared_files_kept: tuple[str, ...] = ()


class RetentionService:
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

    def _removed(self, session: Session, document_id: int) -> bool:
        row = (
            session.query(ProvenanceLog.id)
            .filter(ProvenanceLog.document_id == document_id)
            .filter(ProvenanceLog.stage == "removed")
            .first()
        )
        return row is not None

    def _build_plan(self, session: Session, document: Document) -> RemovalPlan:
        document_id = document.id
        title = document.title or ""
        status = document.status
        if self._removed(session, document_id):
            return RemovalPlan(
                document_id=document_id,
                title=title,
                status=status,
                files=(),
                total_bytes=0,
                already_removed=True,
            )

        files: list[RemovalFile] = []
        kept: list[str] = []
        seen_paths: set[str] = set()

        def add(role: str, full_path: Path, relative: str | None) -> None:
            key = str(full_path)
            if key in seen_paths:
                return
            seen_paths.add(key)
            exists = full_path.is_file()
            size = 0
            if exists:
                try:
                    size = full_path.stat().st_size
                except OSError:
                    size = 0
            files.append(
                RemovalFile(
                    role=role,
                    path=str(full_path),
                    relative_to_root=relative,
                    size_bytes=size,
                    exists=exists,
                )
            )

        # 1. Archive copy, when the document is archived.
        archived = (
            session.query(ProvenanceLog)
            .filter(ProvenanceLog.document_id == document_id)
            .filter(ProvenanceLog.stage == "archived")
            .order_by(ProvenanceLog.id.desc())
            .first()
        )
        archive_rel: str | None = None
        if archived is not None and archived.detail_json:
            try:
                archive_rel = json.loads(archived.detail_json).get("archive_path")
            except (ValueError, TypeError):
                archive_rel = None
        if archive_rel:
            archive_path = self._archive_root() / str(archive_rel)
            if archive_path.is_file():
                add("archive", archive_path, None)

        # 2. Derivative files owned by this document.
        file_rows = (
            session.query(DocumentFile)
            .filter(DocumentFile.document_id == document_id)
            .order_by(DocumentFile.id)
            .all()
        )
        for row in file_rows:
            full_path = self._config.data_root / row.file_path
            if not full_path.is_file():
                continue
            shared = self._shared_by_other_document(
                session, row.file_path, document_id, row.page_id is None
            )
            if shared:
                kept.append(str(full_path))
                continue
            add(row.file_role, full_path, row.file_path)

        # 3. Stored original, only when no other live document uses the source.
        ranges = (
            session.query(DocumentSourceRange)
            .filter(DocumentSourceRange.document_id == document_id)
            .all()
        )
        source_ids = {row.source_file_id for row in ranges}
        for source_id in sorted(source_ids):
            source = session.get(SourceFile, source_id)
            if source is None:
                continue
            users = (
                session.query(DocumentSourceRange.document_id)
                .filter(DocumentSourceRange.source_file_id == source_id)
                .filter(DocumentSourceRange.document_id != document_id)
                .all()
            )
            other_live = False
            for (other_id,) in users:
                if not self._removed(session, other_id):
                    other_live = True
                    break
            if other_live:
                kept.append(str(self._config.data_root / source.original_path))
                continue
            original_path = self._config.data_root / source.original_path
            if original_path.is_file():
                add("original", original_path, source.original_path)

        total = sum(item.size_bytes for item in files)
        return RemovalPlan(
            document_id=document_id,
            title=title,
            status=status,
            files=tuple(files),
            total_bytes=total,
            already_removed=False,
            shared_files_kept=tuple(kept),
        )

    def _shared_by_other_document(
        self, session: Session, file_path: str, document_id: int, whole_document: bool
    ) -> bool:
        """True when a whole-document derivative file is used by another live document."""
        if not whole_document:
            return False
        rows = (
            session.query(DocumentFile.document_id)
            .filter(DocumentFile.file_path == file_path)
            .filter(DocumentFile.document_id != document_id)
            .all()
        )
        for (other_id,) in rows:
            if not self._removed(session, other_id):
                return True
        return False

    def _cache_entries_for_removal(
        self, session: Session, document_id: int
    ) -> list[Path]:
        """Cached page PDFs that no other live document needs."""
        rows = (
            session.query(DocumentFile.file_path)
            .filter(DocumentFile.document_id == document_id)
            .filter(DocumentFile.file_role.in_(("page_render", "page_enhanced")))
            .filter(DocumentFile.page_id.is_not(None))
            .all()
        )
        languages = {"eng"}
        try:
            configured = self._settings.get(SYSTEM_ACTOR, "ocr_language")
        except FolioError:
            configured = ""
        if configured:
            languages.add(str(configured))
        cache_dir = ocr.page_cache_dir(self._config.data_root)
        entries: list[Path] = []
        for (file_path,) in rows:
            other = (
                session.query(DocumentFile.document_id)
                .filter(DocumentFile.file_path == file_path)
                .filter(DocumentFile.document_id != document_id)
                .all()
            )
            if any(not self._removed(session, other_id) for (other_id,) in other):
                continue
            image_path = (self._config.data_root / file_path).resolve()
            for language in sorted(languages):
                entries.append(ocr.page_cache_entry(cache_dir, image_path, language))
        return entries

    def _clear_page_cache(self, entries: list[Path]) -> int:
        removed = 0
        for entry in entries:
            try:
                if entry.is_file():
                    entry.unlink()
                    removed += 1
            except OSError as exc:
                logger.debug("Could not clear a cached page: %s", exc)
        return removed

    # -- public contract (specification 16.6) -----------------------------
    @authorize("run_retention")
    def preview_removal(self, actor: ActorContext, document_id: int) -> RemovalPlan:
        """Show which files a removal would move to the recycle folder."""
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            return self._build_plan(session, document)

    @authorize("run_retention")
    def remove_document_files(
        self, actor: ActorContext, document_id: int, reason: str
    ) -> RemovalPlan:
        """Move one document's files to the recycle folder and redact its record."""
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise ValidationError(strings.t("error_retention_reason"))
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            plan = self._build_plan(session, document)
            cache_entries = (
                [] if plan.already_removed else self._cache_entries_for_removal(session, document_id)
            )
        if plan.already_removed:
            raise ValidationError(strings.t("retention_already_removed"))

        stamp = utcnow().replace(":", "").replace("-", "").replace("+", "")
        recycle_dir = self._config.recycle_dir / f"doc-{document_id}-{stamp}"
        moved: list[tuple[Path, Path]] = []
        manifest_files: list[dict[str, object]] = []
        try:
            for index, item in enumerate(plan.files):
                source = Path(item.path)
                if not source.is_file():
                    continue
                if item.relative_to_root:
                    target = recycle_dir / item.relative_to_root
                else:
                    target = recycle_dir / "archive" / source.name
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    target = target.with_name(f"{target.name}.{index}")
                shutil.move(str(source), str(target))
                moved.append((source, target))
                manifest_files.append(
                    {
                        "role": item.role,
                        "from": item.relative_to_root or source.name,
                        "recycled_to": str(target.relative_to(self._config.data_root)),
                    }
                )
            recycle_dir.mkdir(parents=True, exist_ok=True)
            manifest_path = recycle_dir / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "document_id": document_id,
                        "at": utcnow(),
                        "by": actor.name,
                        "reason": clean_reason,
                        "files": manifest_files,
                    },
                    indent=2,
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
        except OSError as exc:
            logger.warning("Retention move failed for document %s: %s", document_id, exc)
            for source, target in reversed(moved):
                try:
                    if target.exists() and not source.exists():
                        source.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(target), str(source))
                except OSError:  # pragma: no cover - best effort restore
                    logger.warning("Could not restore %s after a failed removal", source.name)
            raise FolioError(
                strings.t("error_retention_failed"), retryable=True
            ) from exc

        recycled_rel = str(recycle_dir.relative_to(self._config.data_root))
        now = utcnow()
        try:
            with self._session_factory.begin() as session:
                document = session.get(Document, document_id)
                if document is None:
                    raise NotFoundError(strings.t("error_not_found"))
                document.title = None
                document.doc_type = None
                document.department = None
                document.doc_date = None
                document.folder_path = None
                detail = {
                    "reason": clean_reason,
                    "removed_by": actor.name,
                    "recycled_to": recycled_rel,
                    "files": manifest_files,
                    "shared_files_kept": list(plan.shared_files_kept),
                }
                session.add(
                    ProvenanceLog(
                        document_id=document_id,
                        stage="removed",
                        detail_json=json.dumps(detail, sort_keys=True),
                        at=now,
                    )
                )
                session.add(
                    AuditLog(
                        user_id=actor.user_id if actor.role != "system" else None,
                        event_class="admin",
                        action="remove_document_files",
                        target=f"document:{document_id}",
                        at=now,
                    )
                )
                page_ids = [
                    row.id
                    for row in session.query(Page.id)
                    .filter(Page.document_id == document_id)
                    .all()
                ]
                for page_id in page_ids:
                    session.execute(
                        text("DELETE FROM pages_fts WHERE rowid = :rowid"),
                        {"rowid": page_id},
                    )
        except (SQLAlchemyError, NotFoundError, ValidationError) as exc:
            logger.warning("Retention record failed for document %s: %s", document_id, exc)
            for source, target in reversed(moved):
                try:
                    if target.exists() and not source.exists():
                        source.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(target), str(source))
                except OSError:  # pragma: no cover - best effort restore
                    logger.warning("Could not restore %s after a failed removal", source.name)
            if isinstance(exc, FolioError):
                raise
            raise FolioError(strings.t("error_retention_failed"), retryable=True) from exc

        cleared = self._clear_page_cache(cache_entries)
        if cleared:
            logger.info("Cleared %s cached page files for document %s", cleared, document_id)
        return self.preview_removal(actor, document_id)

    @authorize("run_retention")
    def list_recycled(self, actor: ActorContext, document_id: int | None = None) -> list[str]:
        """List recycle folder names, newest first."""
        root = self._config.recycle_dir
        if not root.is_dir():
            return []
        names = sorted(
            (entry.name for entry in root.iterdir() if entry.is_dir()), reverse=True
        )
        if document_id is not None:
            prefix = f"doc-{int(document_id)}-"
            names = [name for name in names if name.startswith(prefix)]
        return names
