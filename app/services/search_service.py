"""SearchService: find archived pages, view them and rebuild the index (Phase 4).

Search runs only over the chosen OCR text of archived documents. Filters
limit the hits by department, year and document type. Search queries are
never written to the audit log; opening a document writes one read event.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import (
    Document,
    DocumentFile,
    Page,
    PageOcrResult,
    ProvenanceLog,
)
from app.errors import FolioError, NotFoundError, ValidationError
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services import search_index
from app.services.audit_service import AuditService
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.search")

VIEW_DPI = 120
MAX_LIMIT = 200
SNIPPET_TOKENS = 14


@dataclass(frozen=True)
class SearchFilters:
    department: str | None = None
    year: str | None = None
    doc_type: str | None = None


@dataclass(frozen=True)
class SearchHit:
    page_id: int
    document_id: int
    title: str
    department: str
    doc_type: str
    doc_date: str
    page_no: int
    snippet: str
    snippet_html: str


@dataclass(frozen=True)
class FilterOptions:
    departments: tuple[str, ...]
    years: tuple[str, ...]
    doc_types: tuple[str, ...]


@dataclass(frozen=True)
class LibraryCounts:
    searchable: int
    waiting_review: int
    first_waiting_document_id: int | None = None


@dataclass(frozen=True)
class ViewerPage:
    page_no: int
    text: str
    image_png: bytes


@dataclass(frozen=True)
class HistoryEntry:
    stage: str
    label: str
    at: str


@dataclass(frozen=True)
class DocumentView:
    document_id: int
    title: str
    department: str
    doc_type: str
    doc_date: str
    archive_path: str
    folder_full_path: str
    pages: tuple[ViewerPage, ...]
    history: tuple[HistoryEntry, ...]


def _clean_filter(value: str | None) -> str | None:
    if value is None:
        return None
    clean = str(value).strip()
    if not clean or clean.lower() == "all":
        return None
    return clean


class SearchService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: AppConfig,
        settings: SettingsService,
        audit: AuditService,
    ):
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

    # -- public contract --------------------------------------------------
    @authorize("search_documents")
    def library_counts(self, actor: ActorContext) -> LibraryCounts:
        """Count archived searchable documents and documents waiting for review."""
        with self._session_factory() as session:
            searchable = session.execute(
                text(
                    "SELECT COUNT(DISTINCT p.document_id) FROM pages_fts f "
                    "JOIN pages p ON p.id = f.rowid "
                    "JOIN documents d ON d.id = p.document_id "
                    "WHERE d.status = 'ARCHIVED' AND NOT EXISTS ("
                    "SELECT 1 FROM provenance_log pl "
                    "WHERE pl.document_id = d.id AND pl.stage = 'removed')"
                )
            ).scalar_one()
            waiting_ids = [
                row[0]
                for row in session.execute(
                    text(
                        "SELECT d.id FROM documents d WHERE d.status IN "
                        "('SUGGESTED', 'AWAITING_REVIEW') AND NOT EXISTS ("
                        "SELECT 1 FROM provenance_log pl "
                        "WHERE pl.document_id = d.id AND pl.stage = 'removed') "
                        "ORDER BY d.id"
                    )
                ).all()
            ]
        return LibraryCounts(
            searchable=int(searchable or 0),
            waiting_review=len(waiting_ids),
            first_waiting_document_id=int(waiting_ids[0]) if waiting_ids else None,
        )

    @authorize("search_documents")
    def search(
        self,
        actor: ActorContext,
        query: str,
        filters: SearchFilters | None = None,
        limit: int = 20,
    ) -> list[SearchHit]:
        """Find archived pages whose chosen OCR text matches every query word."""
        match = search_index.match_expression(query)
        if match is None:
            return []
        try:
            limit_value = int(limit)
        except (TypeError, ValueError):
            limit_value = 20
        if limit_value <= 0:
            return []
        limit_value = min(limit_value, MAX_LIMIT)
        filters = filters or SearchFilters()
        department = _clean_filter(filters.department)
        year = _clean_filter(filters.year)
        doc_type = _clean_filter(filters.doc_type)

        clauses = ["pages_fts MATCH :match", "d.status = 'ARCHIVED'"]
        params: dict[str, Any] = {
            "match": match,
            "mark_open": search_index.MARK_OPEN,
            "mark_close": search_index.MARK_CLOSE,
            "tokens": SNIPPET_TOKENS,
            "limit": limit_value,
        }
        if department is not None:
            clauses.append("d.department = :department")
            params["department"] = department
        if year is not None:
            clauses.append("substr(d.doc_date, 1, 4) = :year")
            params["year"] = year
        if doc_type is not None:
            clauses.append("d.doc_type = :doc_type")
            params["doc_type"] = doc_type
        sql = (
            "SELECT p.id AS page_id, p.page_no, p.document_id, d.title, d.department, "
            "d.doc_type, d.doc_date, "
            "snippet(pages_fts, 0, :mark_open, :mark_close, '...', :tokens) AS snip "
            "FROM pages_fts "
            "JOIN pages p ON p.id = pages_fts.rowid "
            "JOIN documents d ON d.id = p.document_id "
            "WHERE " + " AND ".join(clauses) + " "
            "ORDER BY bm25(pages_fts), d.id DESC, p.page_no "
            "LIMIT :limit"
        )
        with self._session_factory() as session:
            rows = session.execute(text(sql), params).all()
        hits: list[SearchHit] = []
        for row in rows:
            raw = row[7]
            hits.append(
                SearchHit(
                    page_id=row[0],
                    document_id=row[2],
                    title=row[3] or "",
                    department=row[4] or "",
                    doc_type=row[5] or "",
                    doc_date=row[6] or "",
                    page_no=row[1],
                    snippet=search_index.plain_snippet(raw),
                    snippet_html=search_index.snippet_html(raw),
                )
            )
        return hits

    @authorize("search_documents")
    def list_filters(self, actor: ActorContext) -> FilterOptions:
        """Return the departments, years and document types in the archive."""
        with self._session_factory() as session:
            departments = session.execute(
                text(
                    "SELECT DISTINCT department FROM documents "
                    "WHERE status = 'ARCHIVED' AND department IS NOT NULL "
                    "AND department <> '' ORDER BY department"
                )
            ).scalars().all()
            years = session.execute(
                text(
                    "SELECT DISTINCT substr(doc_date, 1, 4) FROM documents "
                    "WHERE status = 'ARCHIVED' AND doc_date IS NOT NULL "
                    "AND length(doc_date) >= 4 ORDER BY 1 DESC"
                )
            ).scalars().all()
            doc_types = session.execute(
                text(
                    "SELECT DISTINCT doc_type FROM documents "
                    "WHERE status = 'ARCHIVED' AND doc_type IS NOT NULL "
                    "AND doc_type <> '' ORDER BY doc_type"
                )
            ).scalars().all()
        return FilterOptions(
            departments=tuple(departments),
            years=tuple(years),
            doc_types=tuple(doc_types),
        )

    @authorize("search_documents")
    def get_document(self, actor: ActorContext, document_id: int) -> DocumentView:
        """Return one archived document with page images, text and history."""
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            if document.status != "ARCHIVED":
                raise ValidationError(strings.t("error_document_not_archived"))
            title = document.title or ""
            department = document.department or ""
            doc_type = document.doc_type or ""
            doc_date = document.doc_date or ""
            folder_path = document.folder_path or ""
            file_row = (
                session.query(DocumentFile)
                .filter(DocumentFile.document_id == document_id)
                .filter(DocumentFile.file_role == "searchable_pdf")
                .filter(DocumentFile.page_id.is_(None))
                .first()
            )
            searchable_rel = file_row.file_path if file_row is not None else None
            archived_row = (
                session.query(ProvenanceLog)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "archived")
                .order_by(ProvenanceLog.id.desc())
                .first()
            )
            removed_row = (
                session.query(ProvenanceLog.id)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "removed")
                .first()
            )
            if removed_row is not None:
                raise ValidationError(strings.t("error_document_removed"))
            archive_path = ""
            if archived_row is not None and archived_row.detail_json:
                try:
                    archive_path = str(
                        json.loads(archived_row.detail_json).get("archive_path") or ""
                    )
                except (ValueError, TypeError):
                    archive_path = ""
            pages: list[tuple[int, str]] = []
            for page in (
                session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            ):
                variant = (
                    page.selected_ocr
                    if page.selected_ocr in ("original", "enhanced")
                    else "original"
                )
                ocr_row = (
                    session.query(PageOcrResult.text)
                    .filter(PageOcrResult.page_id == page.id)
                    .filter(PageOcrResult.variant == variant)
                    .first()
                )
                pages.append((page.page_no, ocr_row[0] if ocr_row is not None else ""))
            history_rows = (
                session.query(ProvenanceLog)
                .filter(ProvenanceLog.document_id == document_id)
                .order_by(ProvenanceLog.id)
                .all()
            )
            history = tuple(
                HistoryEntry(
                    stage=row.stage,
                    label=strings.history_label(row.stage),
                    at=row.at or "",
                )
                for row in history_rows
            )

        pdf_path = self._find_pdf(archive_path, searchable_rel)
        if pdf_path is None:
            raise FolioError(strings.t("error_document_preview_failed"), retryable=True)
        viewer_pages = self._render_pages(pdf_path, pages)
        archive_root = self._archive_root()
        folder_full_path = str(archive_root / folder_path) if folder_path else str(archive_root)
        self._audit.record(actor, "read", "open_document", f"document:{document_id}")
        return DocumentView(
            document_id=document_id,
            title=title,
            department=department,
            doc_type=doc_type,
            doc_date=doc_date,
            archive_path=archive_path,
            folder_full_path=folder_full_path,
            pages=viewer_pages,
            history=history,
        )

    @authorize("rebuild_search_index")
    def rebuild_index(self, actor: ActorContext) -> int:
        """Supervisor only: rebuild the page search index from archived documents."""
        try:
            with self._session_factory.begin() as session:
                count = search_index.rebuild_index_rows(session)
        except SQLAlchemyError as exc:
            logger.warning("Search index rebuild failed: %s", exc)
            raise FolioError(strings.t("error_rebuild_failed"), retryable=True) from exc
        self._audit.record(actor, "change", "rebuild_search_index", "pages_fts")
        return count

    # -- helpers ----------------------------------------------------------
    def _find_pdf(self, archive_path: str, searchable_rel: str | None) -> Path | None:
        if archive_path:
            candidate = self._archive_root() / archive_path
            if candidate.is_file():
                return candidate
        if searchable_rel:
            candidate = self._config.data_root / searchable_rel
            if candidate.is_file():
                return candidate
        return None

    def _render_pages(
        self, pdf_path: Path, pages: list[tuple[int, str]]
    ) -> tuple[ViewerPage, ...]:
        import pymupdf

        try:
            doc = pymupdf.open(str(pdf_path))
        except Exception as exc:
            logger.warning("Could not open archived PDF for viewing: %s", exc)
            raise FolioError(
                strings.t("error_document_preview_failed"), retryable=True
            ) from exc
        try:
            rendered: list[ViewerPage] = []
            for page_no, body in pages:
                if page_no < 1 or page_no > doc.page_count:
                    continue
                try:
                    pixmap = doc[page_no - 1].get_pixmap(dpi=VIEW_DPI)
                    png = pixmap.tobytes("png")
                except Exception as exc:
                    logger.warning("Could not render page %s: %s", page_no, exc)
                    raise FolioError(
                        strings.t("error_document_preview_failed"), retryable=True
                    ) from exc
                rendered.append(ViewerPage(page_no=page_no, text=body, image_png=png))
            return tuple(rendered)
        finally:
            doc.close()


__all__ = [
    "DocumentView",
    "FilterOptions",
    "HistoryEntry",
    "SearchFilters",
    "SearchHit",
    "SearchService",
    "ViewerPage",
]
