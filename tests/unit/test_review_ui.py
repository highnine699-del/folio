"""Review Studio screen tests: edit name, switch OCR text, approve and reject."""

from __future__ import annotations

import pytest
from file_factory import make_pdf
from PySide6.QtCore import Qt

from app import strings
from app.security.permissions import SYSTEM_ACTOR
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
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["scan"], Qt.MouseButton.LeftButton)
    return window


def _import_and_open_review(qtbot, window, tmp_path, text="Fee Payment Receipt 12/03/2026 Accounts"):
    screen = window.scan
    pdf = make_pdf(tmp_path / f"scan-{len(list(tmp_path.glob('scan-*.pdf')))}.pdf", pages=1, text=text)
    screen.add_files([str(pdf)])
    screen.process_results()
    jobs = screen.refresh_jobs()
    assert jobs and jobs[0].status == "done"
    screen.jobs_list.setCurrentRow(0)
    assert screen.review_button.isEnabled() is True
    qtbot.mouseClick(screen.review_button, Qt.MouseButton.LeftButton)
    review_screen = window.current_screen()
    assert review_screen is not screen
    assert review_screen.objectName() == "reviewScreen"
    return review_screen, jobs[0]


@pytest.fixture
def supervisor_window(qtbot, context, supervisor, qapp, tmp_path):
    actor = context.users.sign_in("Ada Boss", "2468")
    archive_root = tmp_path / "archive"
    context.settings.set(SYSTEM_ACTOR, "archive_root", str(archive_root))
    context.settings.set(SYSTEM_ACTOR, "ocr_confidence_threshold", "101")
    window = _make_window(qtbot, context, qapp, tmp_path, actor)
    return window, context, actor, archive_root


@pytest.fixture
def operator_actor(context, supervisor):
    boss = context.users.sign_in("Ada Boss", "2468")
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def test_supervisor_edits_name_and_approves_into_the_folder_tree(
    qtbot, supervisor_window, tmp_path
):
    window, context, actor, archive_root = supervisor_window
    review_screen, job = _import_and_open_review(qtbot, window, tmp_path)

    assert review_screen.item.status == "AWAITING_REVIEW"
    assert review_screen.doc_type_input.text() == "Receipt"
    assert review_screen.department_input.text() == "Accounts"
    assert review_screen.doc_date_input.text() == "2026-03-12"
    assert "Accounts/2026/Receipt" in review_screen.folder_label.text()
    assert review_screen.page_label.text() == "Page 1 of 1"
    assert review_screen.original_image.pixmap() is not None
    assert review_screen.cleaned_image.pixmap() is not None
    assert "Receipt" in review_screen.cleaned_text.toPlainText()
    assert review_screen.approve_button.isEnabled() is True
    assert review_screen.supervisor_label.isVisible() is False

    # Correct the suggested name and date, then save.
    review_screen.title_input.setText("School Fees Receipt")
    review_screen.doc_date_input.setText("2026-04-12")
    qtbot.mouseClick(review_screen.update_button, Qt.MouseButton.LeftButton)
    assert review_screen.error_label.isVisible() is False
    assert "Accounts/2026/Receipt" in review_screen.folder_label.text()
    assert (
        "Accounts_Receipt_20260412_School_Fees_Receipt.pdf"
        in review_screen.file_name_label.text()
    )

    # Bad date gives a plain message and keeps the old value.
    review_screen.doc_date_input.setText("12/03/2026")
    qtbot.mouseClick(review_screen.update_button, Qt.MouseButton.LeftButton)
    assert review_screen.error_label.isVisible() is True
    assert review_screen.error_label.text() == t("error_date_format")
    review_screen.doc_date_input.setText("2026-04-12")

    # Approve: the PDF lands in Department/Year/Document Type.
    qtbot.mouseClick(review_screen.approve_button, Qt.MouseButton.LeftButton)
    expected_rel = (
        "Accounts/2026/Receipt/Accounts_Receipt_20260412_School_Fees_Receipt.pdf"
    )
    assert expected_rel in review_screen.message_label.text()
    archived = archive_root / expected_rel
    assert archived.is_file()
    assert review_screen.item.status == "ARCHIVED"
    assert review_screen.approve_button.isEnabled() is False
    assert review_screen.update_button.isEnabled() is False
    assert review_screen.reject_button.isEnabled() is False
    assert review_screen.use_original_button.isEnabled() is False

    item = context.review.get_review_item(actor, job.document_id)
    assert item.status == "ARCHIVED"
    assert item.archive_path == expected_rel

    # Back to Scan works and the Scan screen still lists the job.
    qtbot.mouseClick(review_screen.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.scan


def test_operator_cannot_approve_but_can_edit_and_reject(
    qtbot, context, supervisor, operator_actor, qapp, tmp_path
):
    window = _make_window(qtbot, context, qapp, tmp_path, operator_actor)
    review_screen, job = _import_and_open_review(qtbot, window, tmp_path)

    assert review_screen.approve_button.isEnabled() is False
    assert review_screen.supervisor_label.isVisible() is True
    assert review_screen.supervisor_label.text() == t("review_supervisor_only")

    # The reviewer can still correct the name.
    review_screen.title_input.setText("Corrected Receipt")
    qtbot.mouseClick(review_screen.update_button, Qt.MouseButton.LeftButton)
    assert review_screen.error_label.isVisible() is False
    item = context.review.get_review_item(operator_actor, job.document_id)
    assert item.title == "Corrected Receipt"
    assert review_screen.approve_button.isEnabled() is False

    # Reject needs a reason and shows plain messages.
    qtbot.mouseClick(review_screen.reject_button, Qt.MouseButton.LeftButton)
    assert review_screen.error_label.text() == t("error_reason_required")
    review_screen.reject_reason_input.setText("Not our document")
    qtbot.mouseClick(review_screen.reject_button, Qt.MouseButton.LeftButton)
    assert review_screen.message_label.text() == t("review_rejected")
    assert review_screen.item.status == "REJECTED"
    assert review_screen.update_button.isEnabled() is False
    assert context.review.get_review_item(operator_actor, job.document_id).status == "REJECTED"


def test_review_screen_switches_the_chosen_ocr_text(qtbot, supervisor_window, tmp_path):
    window, context, actor, _archive_root = supervisor_window
    review_screen, job = _import_and_open_review(qtbot, window, tmp_path)
    page = review_screen.item.pages[0]
    assert page.selected_ocr in ("original", "enhanced")
    if page.selected_ocr == "enhanced":
        qtbot.mouseClick(review_screen.use_original_button, Qt.MouseButton.LeftButton)
        expected = "original"
    else:
        qtbot.mouseClick(review_screen.use_cleaned_button, Qt.MouseButton.LeftButton)
        expected = "enhanced"
    assert review_screen.error_label.isVisible() is False
    assert review_screen.item.pages[0].selected_ocr == expected
    item = context.review.get_review_item(actor, job.document_id)
    assert item.pages[0].selected_ocr == expected
    assert t("reading_selected") in review_screen.selected_label.text()


def test_duplicate_job_cannot_open_review(qtbot, context, supervisor, qapp, tmp_path):
    actor = context.users.sign_in("Ada Boss", "2468")
    window = _make_window(qtbot, context, qapp, tmp_path, actor)
    screen = window.scan
    pdf = make_pdf(tmp_path / "dup.pdf", pages=1)
    context.ingest.import_file(actor, str(pdf))
    context.ingest.import_file(actor, str(pdf))
    screen.refresh_jobs()
    assert screen.jobs_list.count() == 2
    screen.jobs_list.setCurrentRow(0)  # newest job is the duplicate
    assert screen.review_button.isEnabled() is False
    screen.jobs_list.setCurrentRow(1)  # first copy can be reviewed
    assert screen.review_button.isEnabled() is True
    assert strings.t("scan_review_document") == t("scan_review_document")
