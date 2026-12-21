"""Phase 1 watcher tests: wait for a stable file, then import."""

from __future__ import annotations

import shutil
import time

import pytest
from file_factory import make_pdf

from app import strings
from app.workers.watcher import IncomingWatcher


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _wait_for(predicate, timeout: float = 6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError("condition was not met in time")


@pytest.fixture
def watcher(context, tmp_path):
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    instance = IncomingWatcher(
        incoming, context.ingest, settle_seconds=0.25, poll_interval=0.05
    )
    yield instance
    instance.stop()


def test_file_still_being_written_is_not_imported_early(context, actor, watcher, tmp_path):
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    data = source.read_bytes()
    target = watcher.incoming_dir / "slow.pdf"

    watcher.start()
    with open(target, "wb") as handle:
        chunk = max(1, len(data) // 8)
        for index in range(0, len(data), chunk):
            handle.write(data[index : index + chunk])
            handle.flush()
            time.sleep(0.1)
            if index < len(data) // 2:
                assert context.ingest.list_jobs(actor) == []
        handle.flush()

    jobs = _wait_for(lambda: [j for j in context.ingest.list_jobs(actor) if j.status == "done"])
    assert len(jobs) == 1
    assert jobs[0].status == "done"
    assert jobs[0].source == "folder"
    assert jobs[0].source_ref == str(target.resolve())


def test_watcher_imports_dropped_file_and_reports_duplicate(context, actor, watcher, tmp_path):
    source = make_pdf(tmp_path / "source.pdf", pages=2)
    watcher.start()

    first_path = watcher.incoming_dir / "first.pdf"
    shutil.copyfile(source, first_path)
    jobs = _wait_for(lambda: [j for j in context.ingest.list_jobs(actor) if j.status == "done"])
    first = jobs[0]
    assert first.status == "done"
    assert first.message == strings.t("suggest_done_message")

    second_path = watcher.incoming_dir / "second.pdf"
    shutil.copyfile(source, second_path)
    jobs = _wait_for(
        lambda: [
            j
            for j in context.ingest.list_jobs(actor)
            if j.source_ref == str(second_path.resolve()) and j.status == "done"
        ]
    )
    second = jobs[0]
    assert second.status == "done"
    assert second.duplicate_of_document_id == first.document_id
    assert second.message == strings.t("duplicate_message", document_id=first.document_id)


def test_watcher_imports_existing_file_on_start(context, actor, watcher, tmp_path):
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    shutil.copyfile(source, watcher.incoming_dir / "already-there.pdf")
    watcher.start()
    jobs = _wait_for(lambda: [j for j in context.ingest.list_jobs(actor) if j.status == "done"])
    assert jobs[0].status == "done"


def test_watcher_ignores_unsupported_and_hidden_files(context, actor, watcher):
    watcher.start()
    (watcher.incoming_dir / "notes.txt").write_text("skip", encoding="utf-8")
    (watcher.incoming_dir / ".hidden.pdf").write_bytes(b"%PDF-1.4\n")
    time.sleep(0.6)
    assert context.ingest.list_jobs(actor) == []


def test_watcher_stop_ends_watching(context, actor, watcher, tmp_path):
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    watcher.start()
    assert watcher.running is True
    watcher.stop()
    assert watcher.running is False
    shutil.copyfile(source, watcher.incoming_dir / "late.pdf")
    time.sleep(0.6)
    assert context.ingest.list_jobs(actor) == []
