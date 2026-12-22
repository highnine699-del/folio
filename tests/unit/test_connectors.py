"""Phase 6 connector tests with a mocked Google client."""

from __future__ import annotations

import pytest
from file_factory import make_pdf
from PySide6.QtCore import Qt

from app import strings
from app.connectors import google as google_module
from app.connectors.google import (
    GMAIL_INTAKE_SCOPES,
    GMAIL_READONLY_SCOPE,
    GoogleClient,
    build_credentials,
    run_installed_app_flow,
)
from app.db.models import AutomationEvent, Connector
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


class FakeKeyring:
    def __init__(self):
        self.values = {}

    def keyring_get(self, service, key):
        return self.values.get((service, key))

    def keyring_set(self, service, key, value):
        self.values[(service, key)] = value

    def keyring_delete(self, service, key):
        self.values.pop((service, key), None)


class FakeFlow:
    def __init__(self, credentials):
        self.credentials = credentials
        self.calls = []

    def run_local_server(self, port=0, open_browser=True):
        self.calls.append((port, open_browser))
        return self.credentials


class FakeCredentials:
    refresh_token = "refresh-token-123"
    token = "access-token-456"
    scopes = ("https://www.googleapis.com/auth/gmail.readonly",)


def test_installed_app_oauth_flow_stores_token_only_in_keyring(context, actor):
    keyring = FakeKeyring()
    service = ConnectorService(
        context.db.session_factory,
        context.config,
        context.settings,
        context.audit,
        keyring_module=keyring,
        ingest=context.ingest,
    )
    flow = FakeFlow(FakeCredentials())
    info = service.connect_google_interactive(actor, flow=flow, account_email="ada@example.com")
    assert flow.calls == [(0, True)]
    assert keyring.values[("folio", f"connector:{info.id}")] == "refresh-token-123"
    with context.db.session() as session:
        row = session.get(Connector, info.id)
        for column in ("secret_ref", "token_ref", "keyring_key"):
            assert getattr(row, column) == f"connector:{info.id}"
        assert "refresh-token-123" not in repr(row.__dict__)


def test_run_installed_app_flow_uses_build_flow(monkeypatch):
    flow = FakeFlow(FakeCredentials())
    monkeypatch.setattr(google_module, "build_flow", lambda config, scopes: flow)
    credentials = run_installed_app_flow(client_config={"installed": {}})
    assert credentials is flow.credentials
    assert flow.calls == [(0, True)]


def test_gmail_intake_scope_list_is_exactly_gmail_readonly():
    assert GMAIL_INTAKE_SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]
    assert GMAIL_READONLY_SCOPE == GMAIL_INTAKE_SCOPES[0]


class FailingKeyring:
    def keyring_set(self, service, key, value):
        raise RuntimeError("secure storage is locked")


def test_keyring_set_failure_raises_plain_error(context, actor):
    service = ConnectorService(
        context.db.session_factory,
        context.config,
        context.settings,
        context.audit,
        keyring_module=FailingKeyring(),
        ingest=context.ingest,
    )
    with pytest.raises(FolioError) as exc:
        service.connect_google(
            actor, refresh_token="secret-token", account_email="ada@example.com"
        )
    assert exc.value.message == strings.t("error_keyring_store_failed")
    assert service.list_connectors(actor) == []


def test_module_keyring_set_raises_plain_error(monkeypatch):
    class BrokenKeyring:
        @staticmethod
        def set_password(service, key, value):
            raise RuntimeError("no backend")

    monkeypatch.setattr(google_module, "_keyring", BrokenKeyring())
    with pytest.raises(FolioError) as exc:
        google_module.keyring_set("folio", "connector:1", "secret")
    assert exc.value.message == strings.t("error_keyring_store_failed")


def test_real_gmail_client_lists_reads_and_decodes_attachment():
    calls: list[tuple] = []

    class Execute:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return self.data

    class Attachments:
        def get(self, **kwargs):
            calls.append(("attachments.get", kwargs))
            # base64url without padding decodes to b"hello".
            return Execute({"data": "aGVsbG8"})

    class Messages:
        def list(self, **kwargs):
            calls.append(("messages.list", kwargs))
            return Execute({"messages": [{"id": "m1"}]})

        def get(self, **kwargs):
            calls.append(("messages.get", kwargs))
            return Execute(
                {
                    "payload": {
                        "headers": [{"name": "Subject", "value": "Hi"}],
                        "parts": [
                            {
                                "mimeType": "multipart/mixed",
                                "parts": [
                                    {
                                        "filename": "a.pdf",
                                        "mimeType": "application/pdf",
                                        "body": {"attachmentId": "att1"},
                                    }
                                ],
                            }
                        ],
                    }
                }
            )

        def attachments(self):
            return Attachments()

    class Users:
        def messages(self):
            return Messages()

    class Service:
        def users(self):
            return Users()

    client = GoogleClient(credentials=object(), service=Service())
    assert client.list_messages(query="has:attachment", max_results=5) == [{"id": "m1"}]
    message = client.get_message("m1")
    assert message["subject"] == "Hi"
    assert message["attachments"][0]["filename"] == "a.pdf"
    assert message["attachments"][0]["data"] == b"hello"
    assert [name for name, _ in calls] == [
        "messages.list",
        "messages.get",
        "attachments.get",
    ]
    assert calls[0][1]["userId"] == "me"
    assert calls[1][1]["format"] == "full"
    assert calls[2][1]["messageId"] == "m1"
    assert calls[2][1]["id"] == "att1"


def test_credentials_are_built_from_stored_refresh_token(monkeypatch, context, actor):
    config = {
        "installed": {
            "client_id": "cid",
            "client_secret": "csecret",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }
    credentials = build_credentials(
        "refresh-xyz", client_config=config, scopes=GMAIL_INTAKE_SCOPES
    )
    assert credentials.refresh_token == "refresh-xyz"
    assert credentials.client_id == "cid"
    assert credentials.client_secret == "csecret"
    assert list(credentials.scopes) == GMAIL_INTAKE_SCOPES

    keyring = FakeKeyring()
    service = ConnectorService(
        context.db.session_factory,
        context.config,
        context.settings,
        context.audit,
        keyring_module=keyring,
        ingest=context.ingest,
    )
    info = service.connect_google(
        actor, refresh_token="refresh-xyz", account_email="ada@example.com"
    )
    monkeypatch.setattr(service, "_google_client_config", lambda explicit=None: config)
    captured = {}

    def fake_service(creds):
        captured["credentials"] = creds
        captured["scopes"] = list(creds.scopes)
        return object()

    monkeypatch.setattr(
        "app.services.connector_service.build_gmail_service", fake_service
    )
    client = service._client_for(info.id)
    assert client._service is not None
    assert captured["credentials"].refresh_token == "refresh-xyz"
    assert captured["scopes"] == GMAIL_INTAKE_SCOPES


def test_gmail_fetch_dispatches_new_email_attachment(context, actor, tmp_path):
    info = context.automations.create_automation(
        actor,
        {
            "name": "On mail",
            "trigger": {"type": "new_email_attachment"},
            "actions": [{"type": "notify", "params": {}}],
            "enabled": True,
        },
    )
    context.connectors._set_dispatcher(context.scheduler)
    source = make_pdf(tmp_path / "source.pdf", pages=1)
    client = FakeGmailClient(
        [{"id": "msg-trigger"}],
        {
            "msg-trigger": {
                "attachments": [
                    {"filename": "trigger.pdf", "data": source.read_bytes()}
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(actor, client=client)
    assert len(results) == 1
    runs = context.automations.list_runs(actor, info.id)
    assert len(runs) == 1
    assert runs[0].status == "success"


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
