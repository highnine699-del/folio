"""ReviewService: suggestions, OCR choice, approve and reject (spec 16.6).

Reviewers (operators and supervisors) edit the suggested name and folder,
choose the OCR text that reads best for each page, and reject a document.
Only a supervisor can approve into the archive.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import Document, Page, ProvenanceLog, utcnow
from app.errors import NotFoundError, ValidationError
from app.pipeline import naming
from app.security.permissions import ActorContext, authorize
from app.services.archive_service import ArchiveResult, ArchiveService
from app.services.audit_service import AuditService
from app.services.reading_data import PageReading, load_page_readings
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.review")

REVIEWABLE_STATUSES = ("SUGGESTED", "AWAITING_REVIEW")
VISIBLE_STATUSES = (
    "SUGGESTED",
    "AWAITING_REVIEW",
    "APPROVED",
    "ARCHIVED",
    "REJECTED",
)
EDITABLE_FIELDS = ("title", "doc_type", "department", "doc_date")


@dataclass(frozen=True)
class ReviewItem:
    document_id: int
    status: str
    title: str
    doc_type: str
    department: str
    doc_date: str
    folder_path: str
    file_name: str
    archive_path: str | None
    pages: tuple[PageReading, ...]


class ReviewService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: AppConfig,
        settings: SettingsService,
        audit: AuditService,
        archive: ArchiveService,
    ):
        self._session_factory = session_factory
        self._config = config
        self._settings = settings
        self._audit = audit
        self._archive = archive

    # -- helpers ----------------------------------------------------------
    def _require_reviewable(self, session: Session, document_id: int) -> Document:
        document = session.get(Document, document_id)
        if document is None:
            raise NotFoundError(strings.t("error_not_found"))
        if document.status in ("APPROVED", "ARCHIVED", "REJECTED"):
            raise ValidationError(strings.t("error_review_finished"))
        if document.status not in REVIEWABLE_STATUSES:
            raise ValidationError(strings.t("error_not_reviewable"))
        return document

    def _add_provenance(
        self, session: Session, document_id: int, stage: str, detail: dict, when: str
    ) -> None:
        session.add(
            ProvenanceLog(
                document_id=document_id,
                stage=stage,
                detail_json=json.dumps(detail, sort_keys=True),
                at=when,
            )
        )

    # -- public contract (specification 16.6) ----------------------------
    @authorize("review_suggestions")
    def get_review_item(self, actor: ActorContext, document_id: int) -> ReviewItem:
        """Return the document, its pages and the current name and folder."""
        with self._session_factory() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            if document.status not in VISIBLE_STATUSES:
                raise ValidationError(strings.t("error_review_not_ready"))
            removed = (
                session.query(ProvenanceLog.id)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "removed")
                .first()
            )
            if removed is not None:
                raise ValidationError(strings.t("error_document_removed"))
            status = document.status
            if status == "SUGGESTED":
                document.status = "AWAITING_REVIEW"
                now = utcnow()
                exists = (
                    session.query(ProvenanceLog.id)
                    .filter(ProvenanceLog.document_id == document_id)
                    .filter(ProvenanceLog.stage == "awaiting_review")
                    .first()
                )
                if exists is None:
                    self._add_provenance(
                        session,
                        document_id,
                        "awaiting_review",
                        {"opened_by": actor.name},
                        now,
                    )
                session.commit()
                status = "AWAITING_REVIEW"
            title = document.title or ""
            doc_type = document.doc_type or ""
            department = document.department or ""
            doc_date = document.doc_date or ""
            folder_path = document.folder_path or naming.folder_for(
                department, doc_type, doc_date
            )
            archive_path = None
            archived = (
                session.query(ProvenanceLog)
                .filter(ProvenanceLog.document_id == document_id)
                .filter(ProvenanceLog.stage == "archived")
                .order_by(ProvenanceLog.id.desc())
                .first()
            )
            if archived is not None and archived.detail_json:
                try:
                    archive_path = json.loads(archived.detail_json).get("archive_path")
                except (ValueError, TypeError):
                    archive_path = None
        pages = load_page_readings(
            self._session_factory, self._config, self._settings, document_id
        )
        self._audit.record(actor, "read", "open_review", f"document:{document_id}")
        return ReviewItem(
            document_id=document_id,
            status=status,
            title=title,
            doc_type=doc_type,
            department=department,
            doc_date=doc_date,
            folder_path=folder_path,
            file_name=naming.file_name_for(department, doc_type, doc_date, title),
            archive_path=archive_path,
            pages=tuple(pages),
        )

    @authorize("review_suggestions")
    def update_suggestions(
        self, actor: ActorContext, document_id: int, metadata: dict
    ) -> None:
        """Save the reviewer's corrections to the name and folder fields."""
        if not isinstance(metadata, dict):
            raise ValidationError(strings.t("error_review_not_ready"))
        with self._session_factory.begin() as session:
            document = self._require_reviewable(session, document_id)
            values = {
                "title": document.title or "",
                "doc_type": document.doc_type or "",
                "department": document.department or "",
                "doc_date": document.doc_date or "",
            }
            changed: dict[str, str] = {}
            for field in EDITABLE_FIELDS:
                if field not in metadata:
                    continue
                raw = metadata[field]
                if raw is None:
                    raw = ""
                if not isinstance(raw, str):
                    raise ValidationError(
                        strings.t(
                            "error_field_required",
                            field=strings.t(f"review_{field}"),
                        )
                    )
                clean = raw.strip()
                if not clean:
                    raise ValidationError(
                        strings.t(
                            "error_field_required",
                            field=strings.t(f"review_{field}"),
                        )
                    )
                if field == "doc_date":
                    parsed = naming.parse_doc_date(clean)
                    if parsed is None:
                        raise ValidationError(strings.t("error_date_format"))
                    clean = parsed.isoformat()
                else:
                    clean = naming.clean_text(clean, max_len=80)
                    if not clean:
                        raise ValidationError(
                            strings.t(
                                "error_field_required",
                                field=strings.t(f"review_{field}"),
                            )
                        )
                values[field] = clean
                changed[field] = clean
            if not changed:
                raise ValidationError(
                    strings.t(
                        "error_field_required", field=strings.t("review_title")
                    )
                )
            folder_path = naming.folder_for(
                values["department"], values["doc_type"], values["doc_date"]
            )
            file_name = naming.file_name_for(
                values["department"],
                values["doc_type"],
                values["doc_date"],
                values["title"],
            )
            document.title = values["title"]
            document.doc_type = values["doc_type"]
            document.department = values["department"]
            document.doc_date = values["doc_date"]
            document.folder_path = folder_path
            document.status = "AWAITING_REVIEW"
            self._add_provenance(
                session,
                document_id,
                "review_edited",
                {
                    "changed": changed,
                    "folder_path": folder_path,
                    "file_name": file_name,
                    "edited_by": actor.name,
                },
                utcnow(),
            )
        self._audit.record(actor, "change", "update_suggestions", f"document:{document_id}")

    @authorize("review_suggestions")
    def select_ocr_variant(self, actor: ActorContext, page_id: int, variant: str) -> None:
        """Choose the original or cleaned OCR text for one page."""
        if variant not in ("original", "enhanced"):
            raise ValidationError(strings.t("error_not_reviewable"))
        with self._session_factory.begin() as session:
            page = session.get(Page, page_id)
            if page is None:
                raise NotFoundError(strings.t("error_not_found"))
            document = self._require_reviewable(session, page.document_id)
            if page.selected_ocr == variant:
                return
            page.selected_ocr = variant
            self._add_provenance(
                session,
                document.id,
                "ocr_selected",
                {
                    "page_id": page.id,
                    "page_no": page.page_no,
                    "variant": variant,
                    "chosen_by": actor.name,
                },
                utcnow(),
            )
            document_id = document.id
            page_no = page.page_no
        self._audit.record(
            actor, "change", "select_ocr_variant", f"page:{page_id} ({document_id}#{page_no})"
        )

    @authorize("reject_documents")
    def reject(self, actor: ActorContext, document_id: int, reason: str) -> None:
        """Reject a document with a reason. Nothing is deleted."""
        clean_reason = (reason or "").strip()
        if not clean_reason:
            raise ValidationError(strings.t("error_reason_required"))
        with self._session_factory.begin() as session:
            document = self._require_reviewable(session, document_id)
            document.status = "REJECTED"
            self._add_provenance(
                session,
                document_id,
                "rejected",
                {"reason": clean_reason, "rejected_by": actor.name},
                utcnow(),
            )
        self._audit.record(actor, "change", "reject_document", f"document:{document_id}")

    @authorize("approve_document")
    def approve(
        self,
        actor: ActorContext,
        document_id: int,
        *,
        progress: Callable[[int, int], None] | None = None,
    ) -> ArchiveResult:
        """Supervisor only: approve and archive the document."""
        return self._archive.archive(actor, document_id, progress=progress)
