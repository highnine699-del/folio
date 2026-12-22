"""Phase 6 connector tests with a mocked Google client."""

from __future__ import annotations

import pytest
from file_factory import make_pdf
from PySide6.QtCore import Qt

from app import strings
from app.connectors.google import GoogleClient
from app.db.models import AutomationEvent
from app.errors import FolioError
from app.services.connector_service import ConnectorService
from app.ui.main_window import MainWindow
from app.ui.strings import t


class FakeGmailClient:
    def __init__(self, messages, details, *, error=None, fail_times=0):
        self.messages = messages
        self.details = details
        self.error = error
        self.fail_times = fail_times
        self.list_calls = 0

    def list_messages(self, query="", since=None, max_results=20):
        self.list_calls += 1
        if self.error is not None and self.list_calls <= self.fail_times:
            raise self.error
        return self.messages

    def get_message(self, message_id):
        return self.details[message_id]


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def test_allowlist_blocks_send_and_unknown_calls():
    client = GoogleClient()
    for name in ("send_email", "send_message", "delete_message", "trash_message"):
        with pytest.raises(AttributeError):
            getattr(client, name)
    # Allowlisted read calls still exist.
    assert client.list_messages() == []
    assert client.get_message("m1")["id"] == "m1"


def test_message_fetched_twice_is_processed_once(context, actor, tmp_path):
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    details = {
        "msg-1": {
            "attachments": [
                {"filename": "scan.pdf", "data": source.read_bytes()}
            ]
        }
    }
    client = FakeGmailClient([{"id": "msg-1"}], details)

    first = context.connectors.fetch_gmail_attachments(actor, client=client)
    assert len(first) == 1
    assert first[0]["job_id"] is not None
    saved_path = tmp_path / "folio-data" / "incoming" / "scan.pdf"
    assert saved_path.exists()

    second = context.connectors.fetch_gmail_attachments(actor, client=client)
    assert second == []
    with context.db.session() as session:
        rows = session.query(AutomationEvent).all()
        assert len(rows) == 1
        assert rows[0].connector == "gmail"
        assert rows[0].external_event_id == "gmail:msg-1"
        assert rows[0].processed_at is not None


def test_attachment_lands_in_incoming_and_creates_ingest_job(context, actor, tmp_path):
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    client = FakeGmailClient(
        [{"id": "msg-job"}],
        {
            "msg-job": {
                "attachments": [
                    {"filename": "incoming-letter.pdf", "data": source.read_bytes()}
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(actor, client=client)
    assert len(results) == 1
    incoming = tmp_path / "folio-data" / "incoming" / "incoming-letter.pdf"
    assert incoming.exists()
    assert results[0]["path"] == str(incoming)
    assert results[0]["job_id"] is not None
    job = context.ingest.get_job(actor, results[0]["job_id"])
    assert job.source == "gmail"
    assert job.status == "done"
    assert job.document_id is not None


def test_expired_token_gives_plain_reconnect_message(context, actor):
    client = FakeGmailClient(
        [], {},
        error=Exception("invalid_grant: Token has been expired or revoked"),
        fail_times=1,
    )
    with pytest.raises(FolioError) as exc:
        context.connectors.fetch_gmail_attachments(actor, client=client)
    assert exc.value.message == strings.t("error_google_reconnect")


def test_rate_limit_backs_off_and_retries(context, actor):
    sleeps: list[float] = []
    service = ConnectorService(
        context.db.session_factory,
        context.config,
        context.settings,
        context.audit,
        ingest=context.ingest,
        retry_sleep=sleeps.append,
    )
    client = FakeGmailClient([], {}, error=Exception("429 Rate Limit exceeded"), fail_times=2)
    result = service.fetch_gmail_attachments(actor, client=client)
    assert result == []
    assert client.list_calls == 3
    assert len(sleeps) == 2


def test_connectors_screen_is_reachable_from_home(qtbot, context, actor, qapp):
    context.theme.apply(qapp)
    window = MainWindow(connectors=context.connectors, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.connectors_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.connectors
    assert window.connectors.heading.text() == t("connectors_heading")
    qtbot.mouseClick(window.connectors.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.home
