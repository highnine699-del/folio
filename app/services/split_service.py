"""SplitService: propose and apply document splits (specification 16.7A).

A source file can hold several documents. Signals used for the proposal:

- a blank page
- a separator sheet (short text such as "separator" or "new document")
- a large layout change (page image aspect ratio changes)

The proposal is always shown to the reviewer. Applying a split rewrites the
source ranges, re-points and renumbers pages and page files, links the jobs
and writes a provenance row for every resulting document in one transaction.
The source file and its hash are never touched. Splitting is allowed only
until a document is approved, archived or rejected.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.config import AppConfig
from app.db.models import (
    Document,
    DocumentFile,
    DocumentSourceRange,
    Page,
    PageOcrResult,
    ProvenanceLog,
    utcnow,
)
from app.errors import FolioError, NotFoundError, ValidationError
from app.pipeline import suggest
from app.security.permissions import ActorContext, authorize
from app.services.settings_service import SettingsService

logger = logging.getLogger("folio.split")

REVIEW_STATUSES = ("SUGGESTED", "AWAITING_REVIEW")
SEPARATOR_WORDS = (
    "separator",
    "separator page",
    "new document",
    "start of new document",
    "start of document",
    "blank separator",
    "page separator",
)
_NAME_RE = re.compile(r"[^a-z0-9]+")
ASPECT_CHANGE_RATIO = 0.15


@dataclass(frozen=True)
class ProposedRange:
    start_page: int  # source page number
    end_page: int
    signal: str | None = None  # why a new document starts at start_page


@dataclass(frozen=True)
class SplitProposal:
    document_id: int
    source_file_id: int | None
    page_count: int
    ranges: tuple[ProposedRange, ...]


@dataclass(frozen=True)
class SplitResult:
    document_id: int
    start_page: int
    end_page: int
    title: str
    status: str


def _normalise_words(text: str) -> str:
    return _NAME_RE.sub(" ", (text or "").lower()).strip()


def _is_blank(text: str) -> bool:
    return not any(char.isalnum() for char in (text or ""))


def _is_separator(text: str) -> bool:
    words = _normalise_words(text)
    if not words:
        return False
    if words in SEPARATOR_WORDS:
        return True
    return len(words) <= 40 and any(words == word for word in SEPARATOR_WORDS)


class SplitService:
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

    # -- helpers ----------------------------------------------------------
    def _page_rows(
        self, session: Session, document_id: int
    ) -> list[tuple[Page, str]]:
        pages = (
            session.query(Page)
            .filter(Page.document_id == document_id)
            .order_by(Page.page_no)
            .all()
        )
        rows: list[tuple[Page, str]] = []
        for page in pages:
            variant = (
                page.selected_ocr
                if page.selected_ocr in ("original", "enhanced")
                else "original"
            )
            ocr = (
                session.query(PageOcrResult.text)
                .filter(PageOcrResult.page_id == page.id)
                .filter(PageOcrResult.variant == variant)
                .first()
            )
            rows.append((page, ocr[0] if ocr is not None else ""))
        return rows

    def _aspect_ratio(self, session: Session, page_id: int) -> float | None:
        """Width / height of the page render image, read from the PNG header."""
        row = (
            session.query(DocumentFile.file_path)
            .filter(DocumentFile.page_id == page_id)
            .filter(DocumentFile.file_role == "page_render")
            .first()
        )
        if row is None:
            return None
        path = self._config.data_root / row[0]
        try:
            with open(path, "rb") as handle:
                header = handle.read(24)
            if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
                return None
            width = int.from_bytes(header[16:20], "big")
            height = int.from_bytes(header[20:24], "big")
            if height <= 0:
                return None
            return width / height
        except OSError:
            return None

    def _document_for_split(self, session: Session, document_id: int) -> Document:
        document = session.get(Document, document_id)
        if document is None:
            raise NotFoundError(strings.t("error_not_found"))
        removed = (
            session.query(ProvenanceLog.id)
            .filter(ProvenanceLog.document_id == document_id)
            .filter(ProvenanceLog.stage == "removed")
            .first()
        )
        if removed is not None:
            raise ValidationError(strings.t("error_document_removed"))
        if document.status in ("APPROVED", "ARCHIVED"):
            raise ValidationError(strings.t("split_already_archived"))
        if document.status in ("REJECTED", "DUPLICATE"):
            raise ValidationError(strings.t("error_review_finished"))
        if document.status not in REVIEW_STATUSES:
            raise ValidationError(strings.t("error_review_not_ready"))
        return document

    # -- public contract --------------------------------------------------
    @authorize("split_document")
    def propose_split(self, actor: ActorContext, document_id: int) -> SplitProposal:
        """Suggest page ranges for one reviewable document."""
        with self._session_factory() as session:
            self._document_for_split(session, document_id)
            rows = self._page_rows(session, document_id)
            if not rows:
                raise ValidationError(strings.t("split_no_pages"))
            source_ids = {page.source_file_id for page, _text in rows}
            source_file_id = next(iter(source_ids)) if len(source_ids) == 1 else None
            starts: list[tuple[int, str]] = [
                (rows[0][0].source_page_no, "start")
            ]
            pending: str | None = None
            previous_aspect: float | None = None
            for position, (page, page_text) in enumerate(rows):
                aspect = self._aspect_ratio(session, page.id)
                started_here = position == 0
                if position > 0:
                    if pending is not None:
                        starts.append((page.source_page_no, pending))
                        pending = None
                        started_here = True
                    elif (
                        aspect is not None
                        and previous_aspect is not None
                        and previous_aspect > 0
                        and abs(aspect - previous_aspect) / previous_aspect
                        > ASPECT_CHANGE_RATIO
                    ):
                        starts.append((page.source_page_no, "layout"))
                        started_here = True
                if position > 0 and not started_here:
                    if _is_blank(page_text):
                        pending = pending or "blank"
                    elif _is_separator(page_text):
                        pending = pending or "separator"
                if aspect is not None:
                    previous_aspect = aspect
            ranges: list[ProposedRange] = []
            for index, (start, signal) in enumerate(starts):
                end = (
                    starts[index + 1][0] - 1
                    if index + 1 < len(starts)
                    else rows[-1][0].source_page_no
                )
                end = max(end, start)
                ranges.append(
                    ProposedRange(
                        start_page=start,
                        end_page=end,
                        signal=None if index == 0 else signal,
                    )
                )
            return SplitProposal(
                document_id=document_id,
                source_file_id=source_file_id,
                page_count=len(rows),
                ranges=tuple(ranges),
            )

    @authorize("split_document")
    def apply_split(
        self,
        actor: ActorContext,
        document_id: int,
        ranges: Sequence[tuple[int, int] | dict | ProposedRange],
    ) -> list[SplitResult]:
        """Split a reviewable document into the given source page ranges."""
        parsed = self._parse_ranges(ranges)
        with self._session_factory() as session:
            document = self._document_for_split(session, document_id)
            rows = self._page_rows(session, document_id)
            if not rows:
                raise ValidationError(strings.t("split_no_pages"))
            page_numbers = sorted(page.source_page_no for page, _text in rows)
            self._validate_coverage(parsed, page_numbers)
            if len(parsed) == 1:
                return [
                    SplitResult(
                        document_id=document_id,
                        start_page=parsed[0][0],
                        end_page=parsed[0][1],
                        title=document.title or "",
                        status=document.status,
                    )
                ]
            status = document.status
            original_title = document.title or ""

        now = utcnow()
        try:
            results = self._apply_transaction(
                actor, document_id, parsed, status, original_title, now
            )
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Split failed for document %s: %s", document_id, exc)
            raise FolioError(strings.t("error_split_failed"), retryable=True) from exc
        if self._audit is not None:
            self._audit.record(actor, "change", "split_document", f"document:{document_id}")
        return results

    # -- helpers ----------------------------------------------------------
    def _parse_ranges(
        self, ranges: Sequence[tuple[int, int] | dict | ProposedRange]
    ) -> list[tuple[int, int]]:
        parsed: list[tuple[int, int]] = []
        try:
            for item in ranges:
                if isinstance(item, ProposedRange):
                    start, end = item.start_page, item.end_page
                elif isinstance(item, dict):
                    start, end = int(item["start_page"]), int(item["end_page"])
                elif isinstance(item, (tuple, list)) and len(item) == 2:
                    start, end = int(item[0]), int(item[1])
                else:
                    raise ValueError("bad range")
                parsed.append((start, end))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(strings.t("split_invalid_ranges")) from exc
        if not parsed:
            raise ValidationError(strings.t("split_invalid_ranges"))
        return parsed

    def _validate_coverage(
        self, ranges: list[tuple[int, int]], page_numbers: list[int]
    ) -> None:
        covered: list[int] = []
        for start, end in ranges:
            if start < 1 or end < start:
                raise ValidationError(strings.t("split_invalid_ranges"))
            covered.extend(range(start, end + 1))
        if sorted(covered) != page_numbers:
            raise ValidationError(strings.t("split_invalid_ranges"))

    def _apply_transaction(
        self,
        actor: ActorContext,
        document_id: int,
        ranges: list[tuple[int, int]],
        status: str,
        original_title: str,
        now: str,
    ) -> list[SplitResult]:
        with self._session_factory.begin() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise NotFoundError(strings.t("error_not_found"))
            if document.status not in REVIEW_STATUSES:
                raise ValidationError(strings.t("split_already_archived"))
            pages = (
                session.query(Page)
                .filter(Page.document_id == document_id)
                .order_by(Page.page_no)
                .all()
            )
            page_ids = [page.id for page in pages]
            ocr_rows = (
                session.query(PageOcrResult)
                .filter(PageOcrResult.page_id.in_(page_ids))
                .all()
                if page_ids
                else []
            )
            text_by_page: dict[int, dict[str, str]] = {}
            for ocr in ocr_rows:
                text_by_page.setdefault(ocr.page_id, {})[ocr.variant] = ocr.text
            selected_by_page = {page.id: page.selected_ocr for page in pages}
            source_by_page = {
                page.source_page_no: (page, page.source_file_id) for page in pages
            }
            source_file_id = next(
                (page.source_file_id for page in pages), None
            )
            job_ids = [
                row[0]
                for row in session.execute(
                    text("SELECT job_id FROM job_documents WHERE document_id = :doc"),
                    {"doc": document_id},
                ).all()
            ]

            # 1. Create the new documents and update the provisional one.
            result_docs: list[tuple[Document, int, int, list[Page]]] = []
            for index, (start, end) in enumerate(ranges):
                doc_pages = [
                    source_by_page[number][0]
                    for number in sorted(source_by_page)
                    if start <= number <= end
                ]
                if index == 0:
                    target = document
                else:
                    target = Document(
                        title=original_title or None,
                        status=status,
                        created_at=now,
                    )
                    session.add(target)
                    session.flush()
                    if job_ids:
                        for job_id in job_ids:
                            session.execute(
                                text(
                                    "INSERT OR IGNORE INTO job_documents (job_id, document_id) "
                                    "VALUES (:job, :doc)"
                                ),
                                {"job": job_id, "doc": target.id},
                            )
                result_docs.append((target, start, end, doc_pages))

            # 2. Rewrite document_source_ranges for the provisional document.
            session.query(DocumentSourceRange).filter(
                DocumentSourceRange.document_id == document_id
            ).delete()
            session.flush()

            # 3. Re-point and renumber pages, then page-level document_files.
            moved_page_ids: dict[int, int] = {}
            whole_doc_rows = (
                session.query(DocumentFile)
                .filter(DocumentFile.document_id == document_id)
                .filter(DocumentFile.page_id.is_(None))
                .all()
            )
            for row in whole_doc_rows:
                # Whole-document files are rebuilt from the pages on archive.
                session.delete(row)
            session.flush()
            for target, start, end, doc_pages in result_docs:
                for position, page in enumerate(doc_pages, start=1):
                    if target.id != document_id:
                        moved_page_ids[page.id] = target.id
                    page.document_id = target.id
                    page.page_no = position
                session.flush()
                if source_file_id is not None:
                    session.add(
                        DocumentSourceRange(
                            document_id=target.id,
                            source_file_id=source_file_id,
                            start_page=start,
                            end_page=end,
                        )
                    )
            if moved_page_ids:
                file_rows = (
                    session.query(DocumentFile)
                    .filter(DocumentFile.page_id.in_(list(moved_page_ids)))
                    .all()
                )
                for row in file_rows:
                    row.document_id = moved_page_ids[row.page_id]
            session.flush()

            # 4. Rule suggestions and provenance for every resulting document.
            results: list[SplitResult] = []
            for index, (target, start, end, doc_pages) in enumerate(result_docs):
                parts: list[str] = []
                for page in doc_pages:
                    selected = selected_by_page.get(page.id)
                    variant = selected if selected in ("original", "enhanced") else "original"
                    parts.append(text_by_page.get(page.id, {}).get(variant, ""))
                try:
                    suggestion = suggest.suggest_from_text("\n".join(parts), self._config)
                except Exception:  # noqa: BLE001 - keep the split usable without rules
                    logger.warning("Suggestion failed for split document %s", target.id)
                    suggestion = suggest.build_suggestion(
                        title="",
                        doc_type="",
                        department="",
                        doc_date=None,
                        confidence=0.0,
                        source="rules",
                    )
                target.title = suggestion.title
                target.doc_type = suggestion.doc_type
                target.department = suggestion.department
                target.doc_date = suggestion.doc_date
                target.folder_path = suggestion.folder_path
                if target.status in ("SUGGESTED", "AWAITING_REVIEW"):
                    target.status = status
                session.add(
                    ProvenanceLog(
                        document_id=target.id,
                        stage="split",
                        detail_json=json.dumps(
                            {
                                "split_from": document_id,
                                "range_index": index,
                                "start_page": start,
                                "end_page": end,
                                "source_file_id": source_file_id,
                                "split_by": actor.name,
                            },
                            sort_keys=True,
                        ),
                        at=now,
                    )
                )
                session.flush()
                results.append(
                    SplitResult(
                        document_id=target.id,
                        start_page=start,
                        end_page=end,
                        title=target.title or "",
                        status=target.status,
                    )
                )
            return results

