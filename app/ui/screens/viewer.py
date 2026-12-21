"""Document viewer screen (Phase 4): one page image, text, history and folder.

The screen calls the SearchService only. It opens at the page that matched
the search, lets the reader move between pages, open the archive folder and
go back to the results.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.strings import t


class DocumentViewerScreen(QWidget):
    back_requested = Signal()

    def __init__(
        self,
        search: Any = None,
        actor: Any = None,
        document_id: int | None = None,
        page_no: int = 1,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("viewerScreen")
        self.search = search
        self.actor = actor
        self.document_id = document_id
        self.view: Any = None
        self.pages: tuple[Any, ...] = ()
        self.index = 0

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

        self.title_label = QLabel(t("viewer_heading"))
        self.title_label.setObjectName("heading")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("mutedText")
        self.meta_label.setWordWrap(True)
        layout.addWidget(self.meta_label)

        self.archive_label = QLabel("")
        self.archive_label.setObjectName("mutedText")
        self.archive_label.setWordWrap(True)
        layout.addWidget(self.archive_label)

        self.page_label = QLabel("")
        self.page_label.setObjectName("subheading")
        layout.addWidget(self.page_label)

        self.page_image = QLabel("")
        self.page_image.setObjectName("pageImage")
        self.page_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_image.setMinimumSize(320, 240)
        self.page_image.setWordWrap(True)
        layout.addWidget(self.page_image)

        page_row = QHBoxLayout()
        page_row.setSpacing(12)
        self.previous_button = QPushButton(t("reading_previous"))
        self.previous_button.clicked.connect(self.show_previous)
        self.next_button = QPushButton(t("reading_next"))
        self.next_button.clicked.connect(self.show_next)
        page_row.addWidget(self.previous_button)
        page_row.addWidget(self.next_button)
        page_row.addStretch(1)
        layout.addLayout(page_row)

        self.page_text = QPlainTextEdit()
        self.page_text.setObjectName("ocrText")
        self.page_text.setReadOnly(True)
        self.page_text.setMinimumHeight(140)
        layout.addWidget(self.page_text)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        self.open_folder_button = QPushButton(t("viewer_open_folder"))
        self.open_folder_button.setObjectName("viewerOpenFolderButton")
        self.open_folder_button.clicked.connect(self.open_folder)
        self.back_button = QPushButton(t("viewer_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        actions.addWidget(self.open_folder_button)
        actions.addStretch(1)
        actions.addWidget(self.back_button)
        layout.addLayout(actions)

        history_heading = QLabel(t("viewer_history_heading"))
        history_heading.setObjectName("subheading")
        layout.addWidget(history_heading)
        self.history_list = QListWidget()
        self.history_list.setObjectName("viewerHistoryList")
        layout.addWidget(self.history_list)

        self._load(page_no)

    # -- data -------------------------------------------------------------
    def _load(self, page_no: int) -> None:
        if self.search is None or self.actor is None or self.document_id is None:
            self._show_error(t("error_document_preview_failed"))
            self._set_controls(False)
            return
        try:
            view = self.search.get_document(self.actor, self.document_id)
        except FolioError as exc:
            self._show_error(exc.message)
            self._set_controls(False)
            return
        self.view = view
        self.pages = view.pages
        self.title_label.setText(view.title or t("find_untitled"))
        meta = " · ".join(
            bit for bit in (view.department, view.doc_type, view.doc_date) if bit
        )
        self.meta_label.setText(meta)
        self.meta_label.setVisible(bool(meta))
        # A zero-width space after each slash lets a long path wrap on any window.
        shown_path = view.archive_path.replace("/", "/\u200b")
        self.archive_label.setText(t("viewer_archive_path", path=shown_path))
        self.archive_label.setVisible(bool(view.archive_path))
        self.history_list.clear()
        for entry in view.history:
            self.history_list.addItem(
                t("viewer_history_entry", label=entry.label, at=entry.at[:10])
            )
        if not self.pages:
            self._show_error(t("viewer_no_pages"))
            self._set_controls(False)
            return
        target = 0
        for position, page in enumerate(self.pages):
            if page.page_no == page_no:
                target = position
                break
        self.index = target
        self._show_page()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _set_controls(self, enabled: bool) -> None:
        self.open_folder_button.setEnabled(enabled)
        if not enabled:
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)

    def _show_page(self) -> None:
        page = self.pages[self.index]
        total = len(self.pages)
        self.page_label.setText(
            t("reading_page_label", page=page.page_no, total=total)
        )
        pixmap = QPixmap()
        if page.image_png:
            pixmap.loadFromData(page.image_png, "PNG")
        if pixmap.isNull():
            self.page_image.setText(t("viewer_image_missing"))
        else:
            self.page_image.setPixmap(
                pixmap.scaled(
                    760,
                    900,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        self.page_text.setPlainText(page.text or t("reading_no_text"))
        self.previous_button.setEnabled(self.index > 0)
        self.next_button.setEnabled(self.index < total - 1)

    # -- actions ----------------------------------------------------------
    def show_previous(self) -> None:
        if self.index > 0:
            self.index -= 1
            self._show_page()

    def show_next(self) -> None:
        if self.index < len(self.pages) - 1:
            self.index += 1
            self._show_page()

    def open_folder(self) -> None:
        if self.view is None or not self.view.folder_full_path:
            return
        folder = Path(self.view.folder_full_path)
        target = folder if folder.is_dir() else folder.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
