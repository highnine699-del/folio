"""Find a Document screen (Phase 4): search archived pages by word."""

from __future__ import annotations

from html import escape
from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.services.search_service import SearchFilters
from app.ui.strings import t


class FindScreen(QWidget):
    back_requested = Signal()
    open_document = Signal(int, int)
    open_review = Signal(int)

    def __init__(
        self,
        search: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("findScreen")
        self.search = search
        self.actor = actor
        self.hits: tuple[Any, ...] = ()
        self._loading = False
        self._library: Any = None
        self._last_query = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(12)

        heading = QLabel(t("find_heading"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        search_row = QHBoxLayout()
        search_row.setSpacing(12)
        self.search_input = QLineEdit()
        self.search_input.setObjectName("findSearchInput")
        self.search_input.setAccessibleName(t("find_search_label"))
        self.search_input.setPlaceholderText(t("find_search_placeholder"))
        self.search_input.returnPressed.connect(self.run_search)
        self.search_button = QPushButton(t("find_search_button"))
        self.search_button.setObjectName("findSearchButton")
        self.search_button.clicked.connect(self.run_search)
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        filters = QHBoxLayout()
        filters.setSpacing(12)
        self.department_filter = self._filter_combo(
            filters, "find_filter_department", "findDepartmentFilter"
        )
        self.year_filter = self._filter_combo(filters, "find_filter_year", "findYearFilter")
        self.doc_type_filter = self._filter_combo(
            filters, "find_filter_type", "findTypeFilter"
        )
        layout.addLayout(filters)

        self.empty_label = QLabel(t("find_prompt"))
        self.empty_label.setObjectName("mutedText")
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)

        self.count_label = QLabel("")
        self.count_label.setObjectName("mutedText")
        layout.addWidget(self.count_label)

        library_row = QHBoxLayout()
        library_row.setSpacing(12)
        self.library_label = QLabel("")
        self.library_label.setObjectName("findLibraryCounts")
        self.library_label.setWordWrap(True)
        library_row.addWidget(self.library_label, 1)
        self.waiting_button = QPushButton(t("library_waiting_button"))
        self.waiting_button.setObjectName("findWaitingButton")
        self.waiting_button.setVisible(False)
        self.waiting_button.clicked.connect(self.open_waiting_review)
        library_row.addWidget(self.waiting_button)
        layout.addLayout(library_row)

        self.results = QListWidget()
        self.results.setObjectName("findResultsList")
        self.results.itemClicked.connect(self._open_item)
        layout.addWidget(self.results, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addStretch(1)
        self.back_button = QPushButton(t("placeholder_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        buttons.addWidget(self.back_button)
        layout.addLayout(buttons)

        self._fill_combo(self.department_filter, ())
        self._fill_combo(self.year_filter, ())
        self._fill_combo(self.doc_type_filter, ())

    # -- layout helpers ---------------------------------------------------
    def _filter_combo(
        self, row: QHBoxLayout, label_key: str, object_name: str
    ) -> QComboBox:
        column = QWidget()
        box = QVBoxLayout(column)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        label = QLabel(t(label_key))
        label.setObjectName("mutedText")
        box.addWidget(label)
        combo = QComboBox()
        combo.setObjectName(object_name)
        combo.setAccessibleName(t(label_key))
        combo.currentIndexChanged.connect(self._on_filter_changed)
        box.addWidget(combo)
        row.addWidget(column, 1)
        return combo

    def _fill_combo(self, combo: QComboBox, values: tuple[str, ...]) -> None:
        previous = combo.currentData()
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(t("find_filter_all"), None)
            for value in values:
                combo.addItem(value, value)
            index = combo.findData(previous)
            combo.setCurrentIndex(max(index, 0))
        finally:
            combo.blockSignals(False)

    def _preview_html(self, hit: Any) -> str:
        title = escape(hit.title or t("find_untitled"))
        bits = [hit.department, hit.doc_date, hit.doc_type]
        meta = " · ".join(bit for bit in bits if bit)
        page_ref = t("find_page_ref", page=hit.page_no)
        meta_line = escape(" · ".join(part for part in (meta, page_ref) if part))
        lines = [f"<b>{title}</b>", meta_line]
        if hit.snippet_html:
            lines.append(hit.snippet_html)
        return "<br>".join(lines)

    # -- data -------------------------------------------------------------
    def refresh(self) -> None:
        """Reload the counts and filter choices and focus the search box."""
        self._clear_error()
        self._load_filters()
        self._update_library()
        if self._library is not None and self._library.searchable == 0:
            self.hits = ()
            self.results.clear()
            self.count_label.setText("")
            self._show_empty(self._nothing_approved_message())
        elif not self.hits:
            self._show_empty(t("find_prompt"))
        self.search_input.setFocus()

    def _update_library(self) -> None:
        if self.search is None or self.actor is None:
            self._library = None
            self.library_label.setText("")
            self.waiting_button.setVisible(False)
            return
        try:
            counts = self.search.library_counts(self.actor)
        except (FolioError, AttributeError):
            self._library = None
            self.library_label.setText("")
            self.waiting_button.setVisible(False)
            return
        self._library = counts
        searchable = int(getattr(counts, "searchable", 0) or 0)
        waiting = int(getattr(counts, "waiting_review", 0) or 0)
        self.library_label.setText(
            t("library_counts", searchable=searchable, waiting=waiting)
        )
        first_waiting = getattr(counts, "first_waiting_document_id", None)
        self.waiting_button.setVisible(waiting > 0 and first_waiting is not None)

    def _nothing_approved_message(self) -> str:
        waiting = int(getattr(self._library, "waiting_review", 0) or 0)
        if waiting > 0:
            return t("library_nothing_approved_waiting", waiting=waiting)
        return t("library_nothing_approved_none")

    def open_waiting_review(self) -> None:
        first_waiting = getattr(self._library, "first_waiting_document_id", None)
        if first_waiting is None:
            self._show_error(t("library_waiting_missing"))
            return
        self.open_review.emit(int(first_waiting))

    def _load_filters(self) -> None:
        options = None
        if self.search is not None and self.actor is not None:
            try:
                options = self.search.list_filters(self.actor)
            except FolioError as exc:
                self._show_error(exc.message)
        self._loading = True
        try:
            self._fill_combo(
                self.department_filter, options.departments if options else ()
            )
            self._fill_combo(self.year_filter, options.years if options else ())
            self._fill_combo(self.doc_type_filter, options.doc_types if options else ())
        finally:
            self._loading = False

    def _on_filter_changed(self, _index: int) -> None:
        if self._loading:
            return
        if self.search_input.text().strip():
            self.run_search()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _clear_error(self) -> None:
        self.error_label.setText("")
        self.error_label.setVisible(False)

    def _show_empty(self, message: str) -> None:
        self.empty_label.setText(message)
        self.empty_label.setVisible(bool(message))

    def run_search(self) -> None:
        query = self.search_input.text().strip()
        self._clear_error()
        self._last_query = query
        self._update_library()
        if not query:
            self.hits = ()
            self.results.clear()
            self.count_label.setText("")
            if self._library is not None and self._library.searchable == 0:
                self._show_empty(self._nothing_approved_message())
            else:
                self._show_empty(t("find_prompt"))
            return
        if self.search is None or self.actor is None:
            self.hits = ()
            self.results.clear()
            self.count_label.setText("")
            self._show_empty("")
            self._show_error(t("error_search_failed"))
            return
        filters = SearchFilters(
            department=self.department_filter.currentData(),
            year=self.year_filter.currentData(),
            doc_type=self.doc_type_filter.currentData(),
        )
        try:
            hits = self.search.search(self.actor, query, filters)
        except FolioError as exc:
            self.hits = ()
            self.results.clear()
            self.count_label.setText("")
            self._show_empty("")
            self._show_error(exc.message)
            return
        self.hits = tuple(hits)
        self._update_library()
        self._fill_results()

    def _fill_results(self) -> None:
        self.results.clear()
        self.count_label.setText(t("find_results_count", count=len(self.hits)))
        if self._library is not None and self._library.searchable == 0:
            self.count_label.setText("")
            self._show_empty(self._nothing_approved_message())
            return
        if not self.hits:
            self._show_empty(t("find_no_results", query=self._last_query))
            return
        self._show_empty("")
        for hit in self.hits:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, hit.document_id)
            item.setData(int(Qt.ItemDataRole.UserRole) + 1, hit.page_no)
            label = QLabel(self._preview_html(hit))
            label.setObjectName("findResultPreview")
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            label.setContentsMargins(10, 8, 10, 8)
            available = max(320, self.results.viewport().width() - 32)
            height = max(96, label.heightForWidth(available) + 8)
            item.setSizeHint(QSize(100, height))
            self.results.addItem(item)
            self.results.setItemWidget(item, label)

    def _open_item(self, item: QListWidgetItem) -> None:
        document_id = item.data(Qt.ItemDataRole.UserRole)
        page_no = item.data(int(Qt.ItemDataRole.UserRole) + 1)
        if document_id is None:
            return
        self.open_document.emit(int(document_id), int(page_no or 1))
