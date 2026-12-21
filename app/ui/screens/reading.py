"""Pages and text screen (Phase 2): original and cleaned page with the text read.

The screen calls the ReadingService only. It shows the two page images side
by side and the text read from each, with the confidence and the chosen text.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.strings import t


class ReadingScreen(QWidget):
    back_requested = Signal()

    def __init__(
        self,
        reading: Any = None,
        actor: Any = None,
        document_id: int | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("readingScreen")
        self.reading = reading
        self.actor = actor
        self.document_id = document_id
        self.pages: tuple[Any, ...] = ()
        self.index = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(12)

        heading = QLabel(t("reading_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.page_label = QLabel("")
        self.page_label.setObjectName("subheading")
        layout.addWidget(self.page_label)

        self.low_label = QLabel(t("reading_low_confidence"))
        self.low_label.setObjectName("errorText")
        self.low_label.setWordWrap(True)
        self.low_label.setVisible(False)
        layout.addWidget(self.low_label)

        images = QHBoxLayout()
        images.setSpacing(16)
        self.original_image = self._image_column(images, "reading_original_heading")
        self.cleaned_image = self._image_column(images, "reading_cleaned_heading")
        layout.addLayout(images, 3)

        texts = QHBoxLayout()
        texts.setSpacing(16)
        self.original_text, self.original_confidence = self._text_column(
            texts, "reading_text_original"
        )
        self.cleaned_text, self.cleaned_confidence = self._text_column(
            texts, "reading_text_cleaned"
        )
        layout.addLayout(texts, 2)

        self.selected_label = QLabel("")
        self.selected_label.setObjectName("messageText")
        self.selected_label.setWordWrap(True)
        layout.addWidget(self.selected_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.previous_button = QPushButton(t("reading_previous"))
        self.previous_button.clicked.connect(self.show_previous)
        self.next_button = QPushButton(t("reading_next"))
        self.next_button.clicked.connect(self.show_next)
        self.back_button = QPushButton(t("reading_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        buttons.addWidget(self.previous_button)
        buttons.addWidget(self.next_button)
        buttons.addStretch(1)
        buttons.addWidget(self.back_button)
        layout.addLayout(buttons)

        self._load()

    # -- layout helpers ---------------------------------------------------
    def _image_column(self, row: QHBoxLayout, title_key: str) -> QLabel:
        column = QWidget()
        box = QVBoxLayout(column)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        title = QLabel(t(title_key))
        title.setObjectName("subheading")
        box.addWidget(title)
        image = QLabel("")
        image.setObjectName("pageImage")
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setMinimumSize(280, 360)
        image.setWordWrap(True)
        box.addWidget(image, 1)
        row.addWidget(column, 1)
        return image

    def _text_column(
        self, row: QHBoxLayout, title_key: str
    ) -> tuple[QPlainTextEdit, QLabel]:
        column = QWidget()
        box = QVBoxLayout(column)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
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
        text.setMinimumHeight(120)
        box.addWidget(text, 1)
        row.addWidget(column, 1)
        return text, confidence

    # -- data -------------------------------------------------------------
    def _load(self) -> None:
        if self.reading is None or self.actor is None or self.document_id is None:
            self._show_error(t("reading_no_pages"))
            return
        try:
            reading = self.reading.open_document(self.actor, self.document_id)
        except FolioError as exc:
            self._show_error(exc.message)
            return
        self.pages = reading.pages
        if not self.pages:
            self._show_error(t("reading_no_pages"))
            return
        self.index = 0
        self._show_page()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.page_label.setText("")
        self.previous_button.setEnabled(False)
        self.next_button.setEnabled(False)

    def _place_image(self, label: QLabel, path: str | None) -> None:
        if not path:
            label.setText(t("reading_image_missing"))
            return
        pixmap = QPixmap(path)
        if pixmap.isNull():
            label.setText(t("reading_image_missing"))
            return
        width = max(1, label.width() or 420)
        height = max(1, label.height() or 480)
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
        page = self.pages[self.index]
        total = len(self.pages)
        self.page_label.setText(t("reading_page_label", page=page.page_no, total=total))
        self._place_image(self.original_image, page.render_path)
        self._place_image(self.cleaned_image, page.enhanced_path)
        self.original_text.setPlainText(page.original_text or t("reading_no_text"))
        self.cleaned_text.setPlainText(page.enhanced_text or t("reading_no_text"))
        self.original_confidence.setText(self._confidence_text(page.original_confidence))
        self.cleaned_confidence.setText(self._confidence_text(page.enhanced_confidence))
        self.low_label.setVisible(bool(page.low_confidence))
        if page.selected_ocr == "enhanced":
            self.selected_label.setText(
                t("reading_selected") + " " + t("reading_text_cleaned").lower() + "."
            )
        elif page.selected_ocr == "original":
            self.selected_label.setText(
                t("reading_selected") + " " + t("reading_text_original").lower() + "."
            )
        else:
            self.selected_label.setText("")
        self.previous_button.setEnabled(self.index > 0)
        self.next_button.setEnabled(self.index < total - 1)

    def show_previous(self) -> None:
        if self.index > 0:
            self.index -= 1
            self._show_page()

    def show_next(self) -> None:
        if self.index < len(self.pages) - 1:
            self.index += 1
            self._show_page()
