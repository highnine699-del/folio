"""Reading service: open a cleaned document and show its pages and text."""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import Document
from app.errors import NotFoundError
from app.security.permissions import ActorContext, authorize
from app.services.audit_service import AuditService
from app.services.reading_data import (
    DEFAULT_THRESHOLD,
    DocumentReading,
    PageReading,
    load_page_readings,
)
from app.services.settings_service import SettingsService

__all__ = ["DEFAULT_THRESHOLD", "DocumentReading", "PageReading", "ReadingService"]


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
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            status = document.status
        pages = load_page_readings(
            self._session_factory, self._config, self._settings, document_id
        )
        self._audit.record(actor, "read", "open_document", f"document:{document_id}")
        return DocumentReading(
            document_id=document_id, status=status, pages=tuple(pages)
        )
