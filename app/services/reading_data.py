"""Shared read helpers for pages, page images and OCR text.

Used by ReadingService (Pages and text) and ReviewService (Review Studio).
Plain data only; no UI imports.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.config import AppConfig
from app.db.models import Document, DocumentFile, Page, PageOcrResult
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


def load_page_readings(
    session_factory: sessionmaker[Session],
    config: AppConfig,
    settings: SettingsService,
    document_id: int,
) -> list[PageReading]:
    """Load the pages of one document with images, both OCR texts and confidence."""
    from app.security.permissions import SYSTEM_ACTOR

    threshold = settings.get_int(SYSTEM_ACTOR, "ocr_confidence_threshold")
    with session_factory() as session:
        pages = (
            session.query(Page)
            .filter(Page.document_id == document_id)
            .order_by(Page.page_no)
            .all()
        )
        page_ids = [page.id for page in pages]
        results = (
            session.query(PageOcrResult)
            .filter(PageOcrResult.page_id.in_(page_ids))
            .all()
            if page_ids
            else []
        )
        files = (
            session.query(DocumentFile)
            .filter(DocumentFile.document_id == document_id)
            .filter(DocumentFile.page_id.is_not(None))
            .all()
        )
        page_rows = [(page.id, page.page_no, page.selected_ocr) for page in pages]
    text_by_page: dict[int, dict[str, tuple[str, float | None]]] = {}
    for row in results:
        text_by_page.setdefault(row.page_id, {})[row.variant] = (row.text, row.confidence)
    paths: dict[tuple[int, str], str] = {}
    for row in files:
        if row.file_role in ("page_render", "page_enhanced") and row.page_id is not None:
            paths[(row.page_id, row.file_role)] = row.file_path

    items: list[PageReading] = []
    for page_id, page_no, selected in page_rows:
        texts = text_by_page.get(page_id, {})
        original_text, original_conf = texts.get("original", (None, None))
        enhanced_text, enhanced_conf = texts.get("enhanced", (None, None))
        selected_conf = original_conf if selected == "original" else enhanced_conf
        low = selected_conf is not None and selected_conf < threshold
        render_rel = paths.get((page_id, "page_render"))
        enhanced_rel = paths.get((page_id, "page_enhanced"))
        items.append(
            PageReading(
                page_id=page_id,
                page_no=page_no,
                render_path=str(config.data_root / render_rel) if render_rel else None,
                enhanced_path=str(config.data_root / enhanced_rel) if enhanced_rel else None,
                original_text=original_text,
                original_confidence=original_conf,
                enhanced_text=enhanced_text,
                enhanced_confidence=enhanced_conf,
                selected_ocr=selected,
                low_confidence=low,
            )
        )
    return items


def document_status(session_factory: sessionmaker[Session], document_id: int) -> str | None:
    with session_factory() as session:
        document = session.get(Document, document_id)
        return document.status if document is not None else None
