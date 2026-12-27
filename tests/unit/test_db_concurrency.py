"""SQLite busy timeout and concurrent writer with the Scan 500 ms poll."""

from __future__ import annotations

import threading
import time

import pytest
from sqlalchemy import text

from app.db.session import (
    SQLITE_BUSY_TIMEOUT_MS,
    open_database,
    pragma_value,
)
from app.ui.screens.scan import ScanScreen


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def test_busy_timeout_is_set_on_every_sqlite_connection(tmp_path):
    assert SQLITE_BUSY_TIMEOUT_MS >= 5000
    database = open_database(tmp_path / "folio.db", migrate=True)
    try:
        connections = []
        for _ in range(3):
            connection = database.engine.connect()
            connections.append(connection)
            value = connection.execute(text("PRAGMA busy_timeout")).scalar_one()
            assert int(value) >= 5000
            assert int(pragma_value(database.engine, "busy_timeout") or 0) >= 5000
        for connection in connections:
            connection.close()
    finally:
        database.close()


def test_background_writer_and_scan_500ms_poll_run_together(
    qtbot, context, boss, qapp, tmp_path, monkeypatch
):
    context.theme.apply(qapp)
    screen = ScanScreen(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=boss,
        scan_folder=str(tmp_path / "incoming"),
    )
    qtbot.addWidget(screen)
    screen.show()

    polls: list[float] = []
    poll_errors: list[Exception] = []
    original_refresh = screen.refresh_jobs

    def spy_refresh():
        polls.append(time.monotonic())
        try:
            return original_refresh()
        except Exception as exc:
            poll_errors.append(exc)
            raise

    monkeypatch.setattr(screen, "refresh_jobs", spy_refresh)

    started = threading.Event()
    release = threading.Event()
    holder_errors: list[Exception] = []
    writer_errors: list[Exception] = []
    writer_waited: list[float] = []

    def holder() -> None:
        try:
            with context.db.session_factory.begin() as session:
                session.execute(
                    text(
                        "INSERT INTO app_settings (key, value) VALUES ('busy_test', 'a') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                )
                started.set()
                release.wait(5.0)
        except Exception as exc:  # noqa: BLE001 - reported by the assertion
            holder_errors.append(exc)
            started.set()

    def writer() -> None:
        if not started.wait(3.0):
            writer_errors.append(AssertionError("the lock holder did not start"))
            return
        begin = time.monotonic()
        try:
            with context.db.session_factory.begin() as session:
                session.execute(
                    text(
                        "INSERT INTO app_settings (key, value) VALUES ('busy_test', 'b') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                    )
                )
            writer_waited.append(time.monotonic() - begin)
        except Exception as exc:  # noqa: BLE001 - reported by the assertion
            writer_errors.append(exc)

    holder_thread = threading.Thread(target=holder, daemon=True)
    holder_thread.start()
    assert started.wait(3.0)
    writer_thread = threading.Thread(target=writer, daemon=True)
    writer_thread.start()
    try:
        qtbot.wait(1600)
    finally:
        release.set()
        holder_thread.join(timeout=5.0)
        writer_thread.join(timeout=8.0)

    assert holder_errors == []
    assert writer_errors == []
    assert poll_errors == []
    assert len(polls) >= 2, "the 500 ms Scan poll did not run during the write"
    assert writer_waited and writer_waited[0] >= 0.4
    assert screen.message_label.text() == ""
