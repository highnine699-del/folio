"""Phase 1 Scan or Add Papers screen tests: drop, live jobs, duplicate, cancel."""

from __future__ import annotations

import pytest
from file_factory import make_pdf
from PySide6.QtCore import Qt

from app import strings
from app.errors import FolioError
from app.ui.main_window import MainWindow
from app.ui.strings import t


def _inline_tasks(fn, *args, **kwargs):
    return fn(*args, **kwargs)


@pytest.fixture
def scan_window(qtbot, context, supervisor, qapp, tmp_path):
    context.theme.apply(qapp)
    actor = context.users.sign_in("Ada Boss", "2468")
    window = MainWindow(
        ingest=context.ingest,
        tasks=_inline_tasks,
        actor=actor,
        scan_folder=str(tmp_path / "incoming"),
        watching=True,
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["scan"], Qt.MouseButton.LeftButton)
    return window, context, actor


class _FakeUrl:
    def __init__(self, path):
        self._path = str(path)

    def isLocalFile(self):
        return True

    def toLocalFile(self):
        return self._path


class _FakeMime:
    def __init__(self, path):
        self._urls = [_FakeUrl(path)]

    def hasUrls(self):
        return True

    def urls(self):
        return self._urls


class _FakeDropEvent:
    """Small stand-in for a Qt drop event; avoids constructing Qt events by hand."""

    def __init__(self, path):
        self._mime = _FakeMime(path)
        self.accepted = False

    def mimeData(self):
        return self._mime

    def acceptProposedAction(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


def test_scan_screen_shows_folder_and_watching_state(scan_window):
    window, _context, _actor = scan_window
    screen = window.scan
    assert isinstance(screen, type(window.scan))
    assert screen.ready is True
    assert screen.add_button.isEnabled() is True
    assert "incoming" in screen.folder_label.text()
    assert screen.watch_label.text() == t("scan_watching")


def test_dropped_file_is_imported_and_listed_with_duplicate_message(scan_window, tmp_path):
    window, context, actor = scan_window
    screen = window.scan
    pdf = make_pdf(tmp_path / "letter.pdf", pages=2)

    assert screen.acceptDrops() is True
    enter = _FakeDropEvent(pdf)
    screen.dragEnterEvent(enter)
    assert enter.accepted is True
    drop = _FakeDropEvent(pdf)
    screen.dropEvent(drop)
    assert drop.accepted is True
    screen.process_results()
    jobs = screen.refresh_jobs()

    assert len(jobs) == 1
    assert jobs[0].status == "done"
    assert screen.jobs_list.count() == 1
    item_text = screen.jobs_list.item(0).text()
    assert "letter.pdf" in item_text
    assert t("job_status_done") in item_text
    first_document_id = jobs[0].document_id

    drop_again = _FakeDropEvent(pdf)
    screen.dropEvent(drop_again)
    assert drop_again.accepted is True
    screen.process_results()
    jobs = screen.refresh_jobs()

    assert len(jobs) == 2
    assert screen.jobs_list.count() == 2
    expected_message = strings.t("duplicate_message", document_id=first_document_id)
    assert screen.message_label.text() == expected_message
    assert expected_message in screen.jobs_list.item(0).text()
    assert context.ingest.get_job(actor, jobs[0].id).duplicate_of_document_id == first_document_id


def test_scan_screen_shows_plain_error_for_unsupported_file(scan_window, tmp_path):
    window, _context, _actor = scan_window
    screen = window.scan
    text_file = tmp_path / "notes.txt"
    text_file.write_text("hello", encoding="utf-8")
    screen.add_files([str(text_file)])
    screen.process_results()
    assert screen.message_label.text() == t("error_unsupported_file")


def test_scan_screen_cancel_button_cancels_a_waiting_job(scan_window, qtbot):
    window, context, actor = scan_window
    screen = window.scan
    pending = context.jobs.create_job(actor, "import", "incoming/waiting.pdf")
    screen.refresh_jobs()
    assert screen.jobs_list.count() == 1
    assert t("job_status_pending") in screen.jobs_list.item(0).text()
    assert screen.cancel_button.isEnabled() is False

    screen.jobs_list.setCurrentRow(0)
    assert screen.cancel_button.isEnabled() is True
    qtbot.mouseClick(screen.cancel_button, Qt.MouseButton.LeftButton)

    assert context.ingest.get_job(actor, pending.id).status == "cancelled"
    assert screen.jobs_list.count() == 1
    assert t("job_status_cancelled") in screen.jobs_list.item(0).text()


def test_scan_screen_import_folder_button_path(scan_window, tmp_path):
    window, _context, _actor = scan_window
    screen = window.scan
    folder = tmp_path / "pile"
    folder.mkdir()
    make_pdf(folder / "one.pdf", pages=1)
    make_pdf(folder / "two.pdf", pages=1)
    screen.import_folder(str(folder))
    screen.process_results()
    jobs = screen.refresh_jobs()
    assert len(jobs) == 2
    assert all(job.status == "done" for job in jobs)


def test_scan_screen_handles_service_error(scan_window, tmp_path, monkeypatch):
    window, context, _actor = scan_window
    screen = window.scan

    def boom(*_args, **_kwargs):
        raise FolioError(strings.t("error_job_failed"))

    monkeypatch.setattr(context.ingest, "list_jobs", boom)
    assert screen.refresh_jobs() == []
    assert screen.message_label.text() == t("error_job_failed")
