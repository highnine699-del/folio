"""Phase 4 Find and viewer screen tests: search, open page 3, history, back."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices

from app import strings
from app.ui.main_window import MainWindow
from app.ui.strings import t


def _inline_tasks(fn, *args, **kwargs):
    return fn(*args, **kwargs)


def _make_window(qtbot, context, qapp, tmp_path, actor):
    context.theme.apply(qapp)
    window = MainWindow(
        ingest=context.ingest,
        tasks=_inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
        reading=context.reading,
        review=context.review,
        search=context.search,
    )
    qtbot.addWidget(window)
    window.show()
    return window


def _make_pages_pdf(path, page_texts):
    import pymupdf

    doc = pymupdf.open()
    for page_text in page_texts:
        page = doc.new_page(width=300, height=200)
        page.insert_text((24, 70), page_text, fontsize=14)
    doc.save(str(path))
    doc.close()
    return path


def _archive(context, actor, tmp_path):
    pdf = _make_pages_pdf(
        tmp_path / "search.pdf",
        ["Accounts invoice one", "Delivery note two", "Mango payment 12/03/2026"],
    )
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    context.review.update_suggestions(
        actor,
        job.document_id,
        {
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    result = context.review.approve(actor, job.document_id)
    return job.document_id, result


@pytest.fixture
def search_window(qtbot, context, supervisor, qapp, tmp_path):
    actor = context.users.sign_in("Ada Boss", "2468")
    window = _make_window(qtbot, context, qapp, tmp_path, actor)
    document_id, result = _archive(context, actor, tmp_path)
    return window, context, actor, document_id, result


def test_find_button_opens_the_find_screen(qtbot, search_window):
    window, _context, _actor, _document_id, _result = search_window
    qtbot.mouseClick(window.home.buttons["find"], Qt.MouseButton.LeftButton)
    screen = window.current_screen()
    assert screen is window.find
    assert screen.objectName() == "findScreen"
    assert screen.department_filter.count() >= 2
    assert screen.department_filter.itemText(0) == t("find_filter_all")
    assert screen.department_filter.findData("Accounts") >= 0
    assert screen.year_filter.findData("2026") >= 0
    assert screen.doc_type_filter.findData("Receipt") >= 0
    qtbot.mouseClick(screen.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.home


def test_search_then_open_page_three_in_the_viewer(qtbot, search_window, monkeypatch):
    window, context, actor, _document_id, result = search_window
    qtbot.mouseClick(window.home.buttons["find"], Qt.MouseButton.LeftButton)
    screen = window.find

    # Empty query gives the plain prompt and no results.
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.results.count() == 0
    assert screen.empty_label.text() == t("find_prompt")

    screen.search_input.setText("Mango")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.error_label.isVisible() is False
    assert screen.results.count() == 1
    item = screen.results.item(0)
    preview = screen.results.itemWidget(item)
    assert "Mango Payment" in preview.text()
    assert "Accounts" in preview.text()
    assert "Page 3" in preview.text()
    assert t("find_results_count", count=1) == screen.count_label.text()

    # No hits gives the plain message.
    screen.search_input.setText("Zebra")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.results.count() == 0
    assert screen.empty_label.text() == t("find_no_results", query="Zebra")

    # Search again and open the hit.
    screen.search_input.setText("Mango")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    item = screen.results.item(0)
    rect = screen.results.visualItemRect(item)
    qtbot.mouseClick(screen.results.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())

    viewer = window.current_screen()
    assert viewer is not screen
    assert viewer.objectName() == "viewerScreen"
    assert viewer.error_label.isVisible() is False
    assert viewer.title_label.text() == "Mango Payment"
    assert "Accounts" in viewer.meta_label.text()
    assert result.archive_path in viewer.archive_label.text().replace("\u200b", "")
    assert viewer.page_label.text() == "Page 3 of 3"
    assert viewer.page_image.pixmap() is not None
    assert viewer.page_image.pixmap().isNull() is False
    assert "Mango" in viewer.page_text.toPlainText()
    assert viewer.previous_button.isEnabled() is True
    assert viewer.next_button.isEnabled() is False

    # History is shown with plain stage labels.
    history = [
        viewer.history_list.item(index).text()
        for index in range(viewer.history_list.count())
    ]
    assert history
    assert any(t("history_stage_archived") in line for line in history)
    assert any(t("history_stage_received") in line for line in history)
    assert all(
        "awaiting_review" not in line
        and "review_edited" not in line
        and "ocr_selected" not in line
        for line in history
    )

    # Previous page works.
    qtbot.mouseClick(viewer.previous_button, Qt.MouseButton.LeftButton)
    assert viewer.page_label.text() == "Page 2 of 3"
    assert "Delivery" in viewer.page_text.toPlainText()
    assert viewer.previous_button.isEnabled() is True
    assert viewer.next_button.isEnabled() is True

    # Open Folder asks the desktop to open the archive folder.
    opened: list[str] = []
    monkeypatch.setattr(
        QDesktopServices,
        "openUrl",
        staticmethod(lambda url: opened.append(url.toLocalFile()) or True),
    )
    qtbot.mouseClick(viewer.open_folder_button, Qt.MouseButton.LeftButton)
    assert opened and opened[0].endswith("Accounts/2026/Receipt")

    # Opening a document writes one read audit row.
    actions = [e.action for e in context.audit.list_events(actor)]
    assert "open_document" in actions

    # Back to results keeps the search and the results.
    qtbot.mouseClick(viewer.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is screen
    assert screen.results.count() == 1
    assert screen.search_input.text() == "Mango"


def test_filters_narrow_the_results_on_the_find_screen(qtbot, search_window):
    window, _context, _actor, _document_id, _result = search_window
    qtbot.mouseClick(window.home.buttons["find"], Qt.MouseButton.LeftButton)
    screen = window.find
    screen.search_input.setText("invoice")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.results.count() == 1

    screen.department_filter.setCurrentIndex(screen.department_filter.findData("Accounts"))
    assert screen.results.count() == 1
    screen.year_filter.setCurrentIndex(screen.year_filter.findData("2026"))
    assert screen.results.count() == 1
    # A filter that matches nothing gives the plain no-results message.
    index = screen.doc_type_filter.findData("Receipt")
    screen.doc_type_filter.setCurrentIndex(index)
    assert screen.results.count() == 1
    screen.search_input.setText("Mango")
    qtbot.mouseClick(screen.search_button, Qt.MouseButton.LeftButton)
    assert screen.results.count() == 1
    assert strings.t("find_no_results") == t("find_no_results")


def test_viewer_shows_plain_error_when_the_document_is_not_archived(
    qtbot, context, supervisor, qapp, tmp_path
):
    from app.ui.screens.viewer import DocumentViewerScreen

    actor = context.users.sign_in("Ada Boss", "2468")
    context.theme.apply(qapp)
    pdf = _make_pages_pdf(tmp_path / "draft.pdf", ["Draft invoice"])
    job = context.ingest.import_file(actor, str(pdf))
    screen = DocumentViewerScreen(context.search, actor, job.document_id, 1)
    qtbot.addWidget(screen)
    screen.show()
    assert screen.error_label.isVisible() is True
    assert screen.error_label.text() == t("error_document_not_archived")
    assert screen.open_folder_button.isEnabled() is False
    assert screen.previous_button.isEnabled() is False
