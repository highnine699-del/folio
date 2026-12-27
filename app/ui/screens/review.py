"""Review Studio (Phase 3): suggestions, pages side by side, approve or reject."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.background import UiTaskQueue, submit
from app.ui.strings import t

logger = logging.getLogger("folio.ui")

REVIEWABLE = ("SUGGESTED", "AWAITING_REVIEW")


class ReviewScreen(QWidget):
    back_requested = Signal()

    def __init__(
        self,
        review: Any = None,
        actor: Any = None,
        document_id: int | None = None,
        parent: QWidget | None = None,
        *,
        split: Any = None,
        tasks: Callable[..., Any] | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("reviewScreen")
        self.review = review
        self.split_service = split
        self.actor = actor
        self.document_id = document_id
        self.tasks = tasks
        self.item: Any = None
        self.index = 0
        self._busy = False
        self._results = UiTaskQueue(self, self._handle_result)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(10)

        heading = QLabel(t("review_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.message_label = QLabel("")
        self.message_label.setObjectName("messageText")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        self.page_label = QLabel("")
        self.page_label.setObjectName("subheading")
        layout.addWidget(self.page_label)

        self.low_label = QLabel(t("reading_low_confidence"))
        self.low_label.setObjectName("errorText")
        self.low_label.setWordWrap(True)
        self.low_label.setVisible(False)
        layout.addWidget(self.low_label)

        # -- pages side by side ------------------------------------------
        images = QHBoxLayout()
        images.setSpacing(14)
        self.original_image = self._image_column(images, "reading_original_heading")
        self.cleaned_image = self._image_column(images, "reading_cleaned_heading")
        layout.addLayout(images, 3)

        texts = QHBoxLayout()
        texts.setSpacing(14)
        (
            self.original_text,
            self.original_confidence,
            self.use_original_button,
        ) = self._text_column(
            texts, "review_text_original", "review_use_original", self._use_original
        )
        (
            self.cleaned_text,
            self.cleaned_confidence,
            self.use_cleaned_button,
        ) = self._text_column(
            texts, "review_text_cleaned", "review_use_cleaned", self._use_cleaned
        )
        layout.addLayout(texts, 2)

        page_row = QHBoxLayout()
        page_row.setSpacing(12)
        self.previous_button = QPushButton(t("reading_previous"))
        self.previous_button.clicked.connect(self.show_previous)
        self.next_button = QPushButton(t("reading_next"))
        self.next_button.clicked.connect(self.show_next)
        self.selected_label = QLabel("")
        self.selected_label.setObjectName("mutedText")
        self.selected_label.setWordWrap(True)
        page_row.addWidget(self.previous_button)
        page_row.addWidget(self.next_button)
        page_row.addWidget(self.selected_label, 1)
        layout.addLayout(page_row)

        # -- suggestions -------------------------------------------------
        suggestions_heading = QLabel(t("review_suggestions_heading"))
        suggestions_heading.setObjectName("subheading")
        layout.addWidget(suggestions_heading)

        form = QFormLayout()
        form.setSpacing(8)
        self.title_input = QLineEdit()
        self.title_input.setObjectName("reviewTitleInput")
        self.title_input.setAccessibleName(t("review_title"))
        form.addRow(t("review_title"), self.title_input)

        self.doc_type_input = QLineEdit()
        self.doc_type_input.setObjectName("reviewDocTypeInput")
        self.doc_type_input.setAccessibleName(t("review_doc_type"))
        form.addRow(t("review_doc_type"), self.doc_type_input)

        self.department_input = QLineEdit()
        self.department_input.setObjectName("reviewDepartmentInput")
        self.department_input.setAccessibleName(t("review_department"))
        form.addRow(t("review_department"), self.department_input)

        self.doc_date_input = QLineEdit()
        self.doc_date_input.setObjectName("reviewDateInput")
        self.doc_date_input.setAccessibleName(t("review_date"))
        form.addRow(t("review_date"), self.doc_date_input)
        layout.addLayout(form)

        self.folder_label = QLabel("")
        self.folder_label.setObjectName("mutedText")
        self.folder_label.setWordWrap(True)
        layout.addWidget(self.folder_label)

        self.file_name_label = QLabel("")
        self.file_name_label.setObjectName("mutedText")
        self.file_name_label.setWordWrap(True)
        layout.addWidget(self.file_name_label)

        self.update_button = QPushButton(t("review_update"))
        self.update_button.setObjectName("reviewUpdateButton")
        self.update_button.clicked.connect(self.save_changes)
        layout.addWidget(self.update_button, alignment=Qt.AlignmentFlag.AlignLeft)

        # -- split -------------------------------------------------------
        split_heading = QLabel(t("split_heading"))
        split_heading.setObjectName("subheading")
        layout.addWidget(split_heading)
        self.split_button = QPushButton(t("split_button"))
        self.split_button.setObjectName("reviewSplitButton")
        self.split_button.clicked.connect(self.open_split)
        layout.addWidget(self.split_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.split_panel = QWidget()
        split_box = QVBoxLayout(self.split_panel)
        split_box.setContentsMargins(0, 0, 0, 0)
        split_box.setSpacing(6)
        self.split_hint = QLabel(t("split_hint"))
        self.split_hint.setObjectName("mutedText")
        self.split_hint.setWordWrap(True)
        split_box.addWidget(self.split_hint)
        self.split_info = QLabel("")
        self.split_info.setObjectName("messageText")
        self.split_info.setWordWrap(True)
        split_box.addWidget(self.split_info)
        split_row = QHBoxLayout()
        split_row.setSpacing(10)
        self.split_ranges_input = QLineEdit()
        self.split_ranges_input.setObjectName("reviewSplitRangesInput")
        self.split_ranges_input.setAccessibleName(t("split_ranges_input_label"))
        self.split_ranges_input.setPlaceholderText(t("split_ranges_input_label"))
        split_row.addWidget(self.split_ranges_input, 1)
        self.split_suggest_button = QPushButton(t("split_propose"))
        self.split_suggest_button.setObjectName("reviewSplitSuggestButton")
        self.split_suggest_button.clicked.connect(self._suggest_split)
        split_row.addWidget(self.split_suggest_button)
        self.split_apply_button = QPushButton(t("split_apply"))
        self.split_apply_button.setObjectName("reviewSplitApplyButton")
        self.split_apply_button.clicked.connect(self.apply_split)
        split_row.addWidget(self.split_apply_button)
        self.split_cancel_button = QPushButton(t("split_cancel"))
        self.split_cancel_button.setObjectName("reviewSplitCancelButton")
        self.split_cancel_button.clicked.connect(self.close_split)
        split_row.addWidget(self.split_cancel_button)
        split_box.addLayout(split_row)
        self.split_panel.setVisible(False)
        layout.addWidget(self.split_panel)

        # -- approve or reject -------------------------------------------
        self.supervisor_label = QLabel(t("review_supervisor_only"))
        self.supervisor_label.setObjectName("errorText")
        self.supervisor_label.setWordWrap(True)
        self.supervisor_label.setVisible(False)
        layout.addWidget(self.supervisor_label)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        self.reject_reason_input = QLineEdit()
        self.reject_reason_input.setObjectName("reviewRejectReasonInput")
        self.reject_reason_input.setAccessibleName(t("review_reject_reason"))
        self.reject_reason_input.setPlaceholderText(t("review_reject_reason"))
        self.reject_button = QPushButton(t("review_reject"))
        self.reject_button.setObjectName("reviewRejectButton")
        self.reject_button.clicked.connect(self.reject_document)
        self.approve_button = QPushButton(t("review_approve"))
        self.approve_button.setObjectName("reviewApproveButton")
        self.approve_button.clicked.connect(self.approve_document)
        self.back_button = QPushButton(t("review_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        actions.addWidget(self.reject_reason_input, 1)
        actions.addWidget(self.reject_button)
        actions.addWidget(self.approve_button)
        actions.addStretch(1)
        actions.addWidget(self.back_button)
        layout.addLayout(actions)

        self._load_item(keep_page=False)

    # -- layout helpers ---------------------------------------------------
    def _image_column(self, row: QHBoxLayout, title_key: str) -> QLabel:
        column = QWidget()
        box = QVBoxLayout(column)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        title = QLabel(t(title_key))
        title.setObjectName("subheading")
        box.addWidget(title)
        image = QLabel("")
        image.setObjectName("pageImage")
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setMinimumSize(220, 200)
        image.setWordWrap(True)
        box.addWidget(image, 1)
        row.addWidget(column, 1)
        return image

    def _text_column(
        self, row: QHBoxLayout, title_key: str, button_key: str, handler
    ) -> tuple[QPlainTextEdit, QLabel, QPushButton]:
        column = QWidget()
        box = QVBoxLayout(column)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        title = QLabel(t(title_key))
        title.setObjectName("subheading")
        title.setWordWrap(True)
        box.addWidget(title)
        confidence = QLabel("")
        confidence.setObjectName("mutedText")
        box.addWidget(confidence)
        text = QPlainTextEdit()
        text.setObjectName("ocrText")
        text.setReadOnly(True)
        text.setMinimumHeight(90)
        box.addWidget(text, 1)
        button = QPushButton(t(button_key))
        button.clicked.connect(handler)
        box.addWidget(button)
        row.addWidget(column, 1)
        return text, confidence, button

    # -- data -------------------------------------------------------------
    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.setVisible(False)

    def _load_item(self, *, keep_page: bool = True) -> None:
        if self.review is None or self.actor is None or self.document_id is None:
            self._show_error(t("error_review_not_ready"))
            return
        try:
            item = self.review.get_review_item(self.actor, self.document_id)
        except FolioError as exc:
            self._show_error(exc.message)
            self._set_editable(False)
            return
        self.item = item
        reviewable = item.status in REVIEWABLE
        self.title_input.setText(item.title)
        self.doc_type_input.setText(item.doc_type)
        self.department_input.setText(item.department)
        self.doc_date_input.setText(item.doc_date)
        self.folder_label.setText(t("review_folder", folder=item.folder_path))
        self.file_name_label.setText(t("review_file_name", file_name=item.file_name))
        if item.status == "ARCHIVED":
            if self.message_label.text() == "" or not self.message_label.text().startswith(
                t("review_approved").split(":")[0]
            ):
                if item.archive_path:
                    self.message_label.setText(
                        t("review_approved", folder=item.archive_path)
                    )
                else:
                    self.message_label.setText(t("review_archived_note"))
        elif item.status == "REJECTED" and self.message_label.text() == "":
            self.message_label.setText(t("review_rejected"))
        is_supervisor = getattr(self.actor, "role", "") == "supervisor"
        self.supervisor_label.setVisible(reviewable and not is_supervisor)
        if not reviewable:
            self.split_panel.setVisible(False)
        else:
            self.split_panel.setVisible(self.split_panel.isVisible() and reviewable)
        if not item.pages:
            self._show_error(t("reading_no_pages"))
            self._apply_control_state()
            return
        total = len(item.pages)
        if keep_page:
            self.index = max(0, min(self.index, total - 1))
        else:
            self.index = 0
        self._show_page()
        self._apply_control_state()

    def _apply_control_state(self) -> None:
        reviewable = self.item is not None and self.item.status in REVIEWABLE
        is_supervisor = getattr(self.actor, "role", "") == "supervisor"
        editable = reviewable and not self._busy
        self._set_editable(editable)
        self._update_ocr_buttons()
        self.approve_button.setEnabled(editable and is_supervisor)
        self.split_button.setEnabled(editable and self.split_service is not None)
        split_enabled = editable and self.split_service is not None
        for widget in (
            self.split_suggest_button,
            self.split_apply_button,
            self.split_cancel_button,
        ):
            widget.setEnabled(split_enabled)
        if self._busy or self.item is None or not self.item.pages:
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
        else:
            self.previous_button.setEnabled(self.index > 0)
            self.next_button.setEnabled(self.index < len(self.item.pages) - 1)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_control_state()

    def _set_editable(self, editable: bool) -> None:
        for widget in (
            self.title_input,
            self.doc_type_input,
            self.department_input,
            self.doc_date_input,
            self.update_button,
            self.reject_button,
            self.reject_reason_input,
            self.use_cleaned_button,
        ):
            widget.setEnabled(editable)

    def _update_ocr_buttons(self) -> None:
        reviewable = self.item is not None and self.item.status in REVIEWABLE
        editable = reviewable and not self._busy
        page = self._current_page()
        has_original = bool(page is not None and (page.original_text or "").strip())
        self.use_original_button.setEnabled(editable and has_original)
        if has_original:
            self.use_original_button.setToolTip("")
        else:
            self.use_original_button.setToolTip(t("reading_no_text"))

    def _place_image(self, label: QLabel, path: str | None) -> None:
        if not path:
            label.setText(t("reading_image_missing"))
            return
        pixmap = QPixmap(path)
        if pixmap.isNull():
            label.setText(t("reading_image_missing"))
            return
        width = max(1, label.width() or 380)
        height = max(1, label.height() or 320)
        label.setPixmap(
            pixmap.scaled(
                width,
                height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def _confidence_text(self, confidence: float | None) -> str:
        if confidence is None:
            return t("reading_no_text")
        return t("reading_confidence", confidence=f"{confidence:.0f}")

    def _show_page(self) -> None:
        if self.item is None or not self.item.pages:
            return
        page = self.item.pages[self.index]
        total = len(self.item.pages)
        self.page_label.setText(
            t("reading_page_label", page=page.page_no, total=total)
        )
        self._place_image(self.original_image, page.render_path)
        self._place_image(self.cleaned_image, page.enhanced_path)
        self.original_text.setPlainText(page.original_text or t("reading_no_text"))
        self.cleaned_text.setPlainText(page.enhanced_text or t("reading_no_text"))
        self.original_confidence.setText(self._confidence_text(page.original_confidence))
        self.cleaned_confidence.setText(self._confidence_text(page.enhanced_confidence))
        self.low_label.setVisible(bool(page.low_confidence))
        if page.selected_ocr == "original":
            self.selected_label.setText(
                t("reading_selected") + " " + t("review_text_original").lower() + "."
            )
        elif page.selected_ocr == "enhanced":
            self.selected_label.setText(
                t("reading_selected") + " " + t("review_text_cleaned").lower() + "."
            )
        else:
            self.selected_label.setText(t("review_choose_ocr"))
        self._update_ocr_buttons()
        if self._busy:
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
        else:
            self.previous_button.setEnabled(self.index > 0)
            self.next_button.setEnabled(self.index < total - 1)

    def show_previous(self) -> None:
        if self.index > 0:
            self.index -= 1
            self._show_page()

    def show_next(self) -> None:
        if self.item is not None and self.index < len(self.item.pages) - 1:
            self.index += 1
            self._show_page()

    # -- actions ----------------------------------------------------------
    def _current_page(self) -> Any:
        if self.item is None or not self.item.pages:
            return None
        return self.item.pages[self.index]

    def _select_variant(self, variant: str) -> None:
        page = self._current_page()
        if page is None or self.review is None:
            return
        try:
            self.review.select_ocr_variant(self.actor, page.page_id, variant)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self._clear_error()
        self._load_item(keep_page=True)

    # -- splitting --------------------------------------------------------
    def _format_ranges(self, ranges: Any) -> str:
        return ", ".join(f"{item.start_page}-{item.end_page}" for item in ranges)

    def _show_split(self, visible: bool) -> None:
        self.split_panel.setVisible(visible)

    def open_split(self) -> None:
        if self.split_service is None or self.document_id is None:
            return
        self._clear_error()
        self.split_info.setText("")
        self._show_split(True)
        self._suggest_split()

    def close_split(self) -> None:
        self._show_split(False)

    def _suggest_split(self) -> None:
        if self.split_service is None or self.document_id is None:
            return
        try:
            proposal = self.split_service.propose_split(self.actor, self.document_id)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self._clear_error()
        ranges = proposal.ranges
        if len(ranges) <= 1:
            self.split_info.setText(t("split_single"))
        else:
            self.split_info.setText(
                t("split_suggested", ranges=self._format_ranges(ranges))
            )
        self.split_ranges_input.setText(self._format_ranges(ranges))

    def _parse_split_ranges(self, text: str) -> list[tuple[int, int]]:
        pairs = re.findall(r"(\d+)\s*[-–]\s*(\d+)", text or "")
        if not pairs:
            raise ValueError("no ranges")
        return [(int(start), int(end)) for start, end in pairs]

    def apply_split(self) -> None:
        if self.split_service is None or self.document_id is None or self._busy:
            return
        try:
            ranges = self._parse_split_ranges(self.split_ranges_input.text())
        except ValueError:
            self._show_error(t("split_invalid_ranges"))
            return
        self._clear_error()
        self.message_label.setText(t("review_split_working"))
        self._set_busy(True)
        document_id = self.document_id
        submit(self.tasks, self._split_worker, document_id, ranges)
        self._results.drain()

    def _split_worker(self, document_id: int, ranges: list[tuple[int, int]]) -> None:
        try:
            results = self.split_service.apply_split(
                self.actor, document_id, ranges
            )
        except FolioError as exc:
            self._results.put("split_error", exc.message)
        except Exception:
            logger.exception("Split task failed")
            self._results.put("split_error", t("error_split_failed"))
        else:
            self._results.put("split_done", results)

    def _use_original(self) -> None:
        self._select_variant("original")

    def _use_cleaned(self) -> None:
        self._select_variant("enhanced")

    def save_changes(self) -> None:
        if self.review is None or self.document_id is None:
            return
        metadata = {
            "title": self.title_input.text(),
            "doc_type": self.doc_type_input.text(),
            "department": self.department_input.text(),
            "doc_date": self.doc_date_input.text(),
        }
        try:
            self.review.update_suggestions(self.actor, self.document_id, metadata)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self._clear_error()
        self._load_item(keep_page=True)

    def approve_document(self) -> None:
        if self.review is None or self.document_id is None or self._busy:
            return
        self._clear_error()
        total = 1
        if self.item is not None and self.item.pages:
            total = len(self.item.pages)
        self.message_label.setText(
            t("review_archiving_page", page=1, total=total)
        )
        self._set_busy(True)
        document_id = self.document_id
        submit(self.tasks, self._approve_worker, document_id)
        self._results.drain()

    def _approve_worker(self, document_id: int) -> None:
        def on_progress(current: int, total: int) -> None:
            self._results.put("progress", (current, total))

        try:
            result = self.review.approve(
                self.actor, document_id, progress=on_progress
            )
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:
            logger.exception("Approve task failed")
            self._results.put("error", t("error_job_failed"))
        else:
            self._results.put("approved", result)

    def _handle_result(self, kind: str, payload: Any) -> None:
        if kind == "progress":
            if self._busy and payload is not None:
                current, total = payload
                self.message_label.setText(
                    t(
                        "review_archiving_page",
                        page=int(current),
                        total=int(total),
                    )
                )
        elif kind == "approved":
            self._set_busy(False)
            self._clear_error()
            self.message_label.setText(
                t("review_approved", folder=payload.archive_path)
            )
            self._load_item(keep_page=True)
        elif kind == "error":
            self._set_busy(False)
            self._show_error(str(payload))
        elif kind == "split_done":
            self._set_busy(False)
            self._clear_error()
            self.message_label.setText(t("split_done", count=len(payload)))
            self._show_split(False)
            self._load_item(keep_page=False)
        elif kind == "split_error":
            self._set_busy(False)
            self._show_error(str(payload))

    def reject_document(self) -> None:
        if self.review is None or self.document_id is None:
            return
        try:
            self.review.reject(
                self.actor, self.document_id, self.reject_reason_input.text()
            )
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self._clear_error()
        self.message_label.setText(t("review_rejected"))
        self._load_item(keep_page=True)
