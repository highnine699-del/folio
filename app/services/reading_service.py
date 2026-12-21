"""Reading service: open a cleaned document and show its pages and text."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import Document, DocumentFile, Page, PageOcrResult
from app.errors import NotFoundError
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.audit_service import AuditService
from app.services.settings_service import SettingsService

DEFAULT_THRESHOLD = 70


@dataclass(frozen=True)
class PageReading:
    page_id: int
    page_no: int
    render_path: str | None
    enhanced_path: str | None
    original_text: str | None
    original_confidence: float | None
    enhanced_text: str | None
    enhanced_confidence: float | None
    selected_ocr: str | None
    low_confidence: bool


@dataclass(frozen=True)
class DocumentReading:
    document_id: int
    status: str
    pages: tuple[PageReading, ...]


class ReadingService:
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

    @authorize("search_documents")
    def open_document(self, actor: ActorContext, document_id: int) -> DocumentReading:
        """Return the page images and both OCR texts for a document."""
        threshold = self._settings.get_int(SYSTEM_ACTOR, "ocr_confidence_threshold")
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            pages = (
                session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            )
            results = (
                session.query(PageOcrResult)
                .filter(PageOcrResult.page_id.in_([page.id for page in pages]))
                .all()
                if pages
                else []
            )
            files = (
                session.query(DocumentFile)
                .filter(DocumentFile.document_id == document_id)
                .filter(DocumentFile.page_id.is_not(None))
                .all()
            )
            status = document.status

        text_by_page: dict[int, dict[str, tuple[str, float | None]]] = {}
        for row in results:
            text_by_page.setdefault(row.page_id, {})[row.variant] = (row.text, row.confidence)
        paths: dict[tuple[int, str], str] = {}
        for row in files:
            if row.file_role in ("page_render", "page_enhanced") and row.page_id is not None:
                paths[(row.page_id, row.file_role)] = row.file_path

        page_items: list[PageReading] = []
        for page in pages:
            texts = text_by_page.get(page.id, {})
            original_text, original_conf = texts.get("original", (None, None))
            enhanced_text, enhanced_conf = texts.get("enhanced", (None, None))
            selected = page.selected_ocr
            selected_conf = original_conf if selected == "original" else enhanced_conf
            low = selected_conf is not None and selected_conf < threshold
            render_rel = paths.get((page.id, "page_render"))
            enhanced_rel = paths.get((page.id, "page_enhanced"))
            page_items.append(
                PageReading(
                    page_id=page.id,
                    page_no=page.page_no,
                    render_path=(
                        str(self._config.data_root / render_rel) if render_rel else None
                    ),
                    enhanced_path=(
                        str(self._config.data_root / enhanced_rel) if enhanced_rel else None
                    ),
                    original_text=original_text,
                    original_confidence=original_conf,
                    enhanced_text=enhanced_text,
                    enhanced_confidence=enhanced_conf,
                    selected_ocr=selected,
                    low_confidence=low,
                )
            )
        self._audit.record(actor, "read", "open_document", f"document:{document_id}")
        return DocumentReading(
            document_id=document_id, status=status, pages=tuple(page_items)
        )
