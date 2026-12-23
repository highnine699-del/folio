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
    GoogleClientError,
    build_credentials,
    build_gmail_query,
    run_installed_app_flow,
)
from app.db.models import AutomationEvent, Connector
from app.errors import FolioError
from app.services.connector_service import ConnectorService
from app.ui.main_window import MainWindow
from app.ui.strings import t


class FakeGmailClient:
    def __init__(
        self,
        messages,
        details,
        *,
        error=None,
        fail_times=0,
        page_size=None,
        draft_fail_times=0,
    ):
        self.messages = messages
        self.details = details
        self.error = error
        self.fail_times = fail_times
        self.page_size = page_size
        self.draft_fail_times = draft_fail_times
        self.list_calls = 0
        self.pages_fetched = 0
        self.list_requests: list[dict] = []
        self.drafts_created: list[dict] = []
        self.labels_created: list[str] = []
        self.label_modifications: list[dict] = []
        self.draft_failures = 0
        self.last_partial = False
        self.last_page_token = None

    def list_messages(
        self,
        query="",
        since=None,
        max_results=100,
        max_pages=50,
        page_token=None,
        stop_when_seen=None,
    ):
        self.list_calls += 1
        self.list_requests.append(
            {
                "query": query,
                "since": since,
                "max_results": max_results,
                "page_token": page_token,
            }
        )
        if self.error is not None and self.list_calls <= self.fail_times:
            raise self.error
        if self.page_size is None:
            self.last_partial = False
            self.last_page_token = None
            return self.messages
        collected = []
        offset = int(page_token or 0)
        pages = 0
        self.last_partial = False
        self.last_page_token = None
        while True:
            page = self.messages[offset : offset + self.page_size]
            pages += 1
            self.pages_fetched += 1
            if stop_when_seen is not None and page and all(
                stop_when_seen(str(m.get("id")) ) for m in page
            ):
                return collected
            collected.extend(page)
            offset += len(page)
            if not page or offset >= len(self.messages):
                break
            if pages >= max_pages:
                self.last_partial = True
                self.last_page_token = str(offset)
                break
        return collected

    def get_message(self, message_id):
        return self.details.get(message_id, {"attachments": []})


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def test_allowlist_blocks_send_and_unknown_calls():
    client = GoogleClient()
    for name in ("send_email", "send_message", "delete_message", "trash_message"):
        with pytest.raises(AttributeError):
            getattr(client, name)
    # Allowlisted read calls exist but need a real service.
    with pytest.raises(GoogleClientError) as exc:
        client.list_messages()
    assert exc.value.message == strings.t("error_google_not_connected")
    with pytest.raises(GoogleClientError) as exc:
        client.get_message("m1")
    assert exc.value.message == strings.t("error_google_not_connected")


def test_missing_service_raises_plain_error_for_gmail_calls():
    client = GoogleClient()
    for call in (
        lambda: client.list_messages(query="has:attachment"),
        lambda: client.get_message("m1"),
        lambda: client.download_attachment("m1", "att1"),
    ):
        with pytest.raises(GoogleClientError) as exc:
            call()
        assert exc.value.message == strings.t("error_google_not_connected")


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


class _Execute:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self.data


def _paged_service(responses):
    calls: list[dict] = []

    class Messages:
        def list(self, **kwargs):
            calls.append(kwargs)
            return _Execute(responses[len(calls) - 1])

    class Users:
        def messages(self):
            return Messages()

    class Service:
        def users(self):
            return Users()

    return GoogleClient(credentials=object(), service=Service()), calls


def test_list_messages_pages_through_three_pages():
    client, calls = _paged_service(
        [
            {"messages": [{"id": "m1"}, {"id": "m2"}], "nextPageToken": "p2"},
            {"messages": [{"id": "m3"}, {"id": "m4"}], "nextPageToken": "p3"},
            {"messages": [{"id": "m5"}]},
        ]
    )
    messages = client.list_messages(
        query="from:ada@example.com",
        since="2026/12/01",
        max_results=5,
    )
    assert [m["id"] for m in messages] == ["m1", "m2", "m3", "m4", "m5"]
    assert len(calls) == 3
    assert "pageToken" not in calls[0]
    assert calls[1]["pageToken"] == "p2"
    assert calls[2]["pageToken"] == "p3"
    expected_query = "has:attachment from:ada@example.com after:2026/12/01"
    assert [call["q"] for call in calls] == [expected_query] * 3
    assert [call["maxResults"] for call in calls] == [5, 5, 5]


def test_list_messages_page_cap_returns_partial_and_next_token():
    client, calls = _paged_service(
        [
            {"messages": [{"id": "m1"}], "nextPageToken": "p2"},
            {"messages": [{"id": "m2"}], "nextPageToken": "p3"},
            {"messages": [{"id": "m3"}]},
        ]
    )
    messages = client.list_messages(query="has:attachment", max_pages=2)
    assert [m["id"] for m in messages] == ["m1", "m2"]
    assert client.last_partial is True
    assert client.last_page_token == "p3"
    assert len(calls) == 2


def test_list_messages_stops_on_entire_already_seen_page():
    client, calls = _paged_service(
        [
            {"messages": [{"id": "m1"}, {"id": "m2"}], "nextPageToken": "p2"},
            {"messages": [{"id": "m3"}, {"id": "m4"}]},
        ]
    )
    messages = client.list_messages(
        query="has:attachment",
        stop_when_seen=lambda mid: mid in {"m1", "m2"},
    )
    assert messages == []
    assert len(calls) == 1
    assert client.last_partial is False


def test_service_marks_partial_and_shows_plain_message(context, actor):
    class CappedClient:
        last_partial = True
        last_page_token = "next-page"

        def __init__(self):
            self.get_calls = 0

        def list_messages(self, **_kwargs):
            return [{"id": "msg-cap"}]

        def get_message(self, message_id):
            self.get_calls += 1
            return {"attachments": []}

    capped = CappedClient()
    result = context.connectors.fetch_gmail_attachments(actor, client=capped)
    assert result == []
    assert result.partial is True
    assert result.message == strings.t("gmail_more_mail_remaining")
    assert context.connectors.last_fetch_partial is True
    assert capped.get_calls == 1


def test_gmail_query_always_has_attachment_and_valid_since():
    assert (
        build_gmail_query("from:ada@example.com", "2026/12/01")
        == "has:attachment from:ada@example.com after:2026/12/01"
    )
    assert (
        build_gmail_query("has:attachment label:inbox", 1764547200)
        == "has:attachment label:inbox after:1764547200"
    )
    assert (
        build_gmail_query("has:attachment", "1764547200")
        == "has:attachment after:1764547200"
    )
    assert build_gmail_query("") == "has:attachment"
    for bad in ("2026-12-01", "yesterday", "2026/13/40"):
        with pytest.raises(GoogleClientError) as exc:
            build_gmail_query("has:attachment", bad)
        assert exc.value.message == strings.t("error_gmail_since_invalid")


def test_gmail_service_sends_exact_query_string(context, actor):
    client = FakeGmailClient([], {})
    context.connectors.fetch_gmail_attachments(
        actor,
        client=client,
        query="from:ada@example.com",
        since="2026/12/01",
    )
    assert client.list_requests == [
        {
            "query": "has:attachment from:ada@example.com",
            "since": "2026/12/01",
            "max_results": 100,
            "page_token": None,
        }
    ]
    exact = build_gmail_query(
        client.list_requests[0]["query"], client.list_requests[0]["since"]
    )
    assert exact == "has:attachment from:ada@example.com after:2026/12/01"


def test_mailbox_larger_than_cap_makes_progress_each_run(context, actor, tmp_path):
    total = 260
    messages = [{"id": f"m{i}"} for i in range(total)]
    details = {f"m{i}": {"attachments": []} for i in range(total)}
    client = FakeGmailClient(messages, details, page_size=100)

    first = context.connectors.fetch_gmail_attachments(
        actor, client=client, since="2026/12/01", max_pages=2
    )
    assert first.partial is True
    assert first.message == strings.t("gmail_more_mail_remaining")
    with context.db.session() as session:
        seen_first = session.query(AutomationEvent).count()
    assert seen_first == 200

    second = context.connectors.fetch_gmail_attachments(
        actor, client=client, max_pages=2
    )
    assert second.partial is False
    assert second.message is None
    with context.db.session() as session:
        seen_second = session.query(AutomationEvent).count()
    assert seen_second == total
    assert client.list_requests[0]["max_results"] == 100
    assert client.list_requests[1]["page_token"] == "200"


def test_already_seen_page_stops_listing_early(context, actor):
    total = 150
    messages = [{"id": f"m{i}"} for i in range(total)]
    details = {f"m{i}": {"attachments": []} for i in range(total)}
    client = FakeGmailClient(messages, details, page_size=100)
    first = context.connectors.fetch_gmail_attachments(actor, client=client, since="2026/12/01")
    assert first.partial is False
    pages_after_first = client.pages_fetched
    assert pages_after_first == 2

    again = context.connectors.fetch_gmail_attachments(
        actor, client=FakeGmailClient(messages, details, page_size=100)
    )
    assert again == []
    # A fresh client with the same mailbox stops after the first seen page.
    fresh = FakeGmailClient(messages, details, page_size=100)
    context.connectors.fetch_gmail_attachments(actor, client=fresh)
    assert fresh.pages_fetched == 1


def test_first_run_without_start_date_defaults_to_last_30_days(context, actor):
    client = FakeGmailClient([], {})
    context.connectors.fetch_gmail_attachments(actor, client=client)
    from datetime import date, timedelta

    expected = (date.today() - timedelta(days=30)).strftime("%Y/%m/%d")
    assert client.list_requests[0]["since"] == expected


def test_attachment_filter_skips_inline_logo_and_keeps_real_pdf(context, actor, tmp_path):
    from file_factory import make_png

    source = make_pdf(tmp_path / "letter.pdf", pages=1)
    logo = make_png(tmp_path / "logo.png").read_bytes()
    assert len(logo) < 20 * 1024
    client = FakeGmailClient(
        [{"id": "msg-mix"}],
        {
            "msg-mix": {
                "attachments": [
                    {
                        "filename": "signature-logo.png",
                        "mime_type": "image/png",
                        "content_id": "<logo@example.com>",
                        "disposition": "inline; filename=signature-logo.png",
                        "size": len(logo),
                        "data": logo,
                    },
                    {
                        "filename": "real-letter.pdf",
                        "mime_type": "application/pdf",
                        "size": source.stat().st_size,
                        "data": source.read_bytes(),
                    },
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(
        actor, client=client, since="2026/12/01"
    )
    assert [item["filename"] for item in results] == ["real-letter.pdf"]
    assert results.skipped == 1
    assert results.message == strings.t("gmail_attachments_skipped", count=1)
    incoming = tmp_path / "folio-data" / "incoming"
    assert not (incoming / "signature-logo.png").exists()
    assert (incoming / "real-letter.pdf").exists()


def test_attachment_filter_never_skips_pdf_for_inline_or_content_id(context, actor, tmp_path):
    from file_factory import make_pdf

    source = make_pdf(tmp_path / "inline-letter.pdf", pages=1)
    data = source.read_bytes()
    client = FakeGmailClient(
        [{"id": "msg-pdf-inline"}],
        {
            "msg-pdf-inline": {
                "attachments": [
                    {
                        "filename": "inline-letter.pdf",
                        "mime_type": "application/pdf",
                        "content_id": "<letter@example.com>",
                        "disposition": "inline; filename=inline-letter.pdf",
                        "size": len(data),
                        "data": data,
                    },
                    {
                        "filename": "cid-letter.pdf",
                        "mime_type": "application/pdf",
                        "content_id": "<letter2@example.com>",
                        "disposition": "",
                        "size": len(data),
                        "data": data,
                    },
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(
        actor, client=client, since="2026/12/01"
    )
    assert [item["filename"] for item in results] == [
        "inline-letter.pdf",
        "cid-letter.pdf",
    ]
    assert results.skipped == 0
    incoming = tmp_path / "folio-data" / "incoming"
    assert (incoming / "inline-letter.pdf").exists()
    assert (incoming / "cid-letter.pdf").exists()


def test_attachment_filter_keeps_pdf_with_content_id_and_attachment_disposition(
    context, actor, tmp_path
):
    from file_factory import make_png

    source = make_pdf(tmp_path / "letter.pdf", pages=1)
    logo = make_png(tmp_path / "logo.png").read_bytes()
    client = FakeGmailClient(
        [{"id": "msg-pdf"}],
        {
            "msg-pdf": {
                "attachments": [
                    {
                        "filename": "real-letter.pdf",
                        "mime_type": "application/pdf",
                        "content_id": "<letter@example.com>",
                        "disposition": "attachment; filename=real-letter.pdf",
                        "size": source.stat().st_size,
                        "data": source.read_bytes(),
                    },
                    {
                        "filename": "inline-logo.png",
                        "mime_type": "image/png",
                        "content_id": "<logo@example.com>",
                        "disposition": "inline; filename=inline-logo.png",
                        "size": len(logo),
                        "data": logo,
                    },
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(
        actor, client=client, since="2026/12/01"
    )
    assert [item["filename"] for item in results] == ["real-letter.pdf"]
    assert results.skipped == 1
    assert results.message == strings.t("gmail_attachments_skipped", count=1)
    incoming = tmp_path / "folio-data" / "incoming"
    assert (incoming / "real-letter.pdf").exists()
    assert not (incoming / "inline-logo.png").exists()


def test_attachment_filter_skips_image_with_content_id_and_no_attachment_disposition(
    context, actor, tmp_path
):
    from file_factory import make_png

    logo = make_png(tmp_path / "logo.png").read_bytes()
    client = FakeGmailClient(
        [{"id": "msg-cid"}],
        {
            "msg-cid": {
                "attachments": [
                    {
                        "filename": "signature-logo.png",
                        "mime_type": "image/png",
                        "content_id": "<logo@example.com>",
                        "disposition": "",
                        "size": len(logo),
                        "data": logo,
                    }
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(
        actor, client=client, since="2026/12/01"
    )
    assert results == []
    assert results.skipped == 1


def test_page_token_is_discarded_when_query_changes(context, actor):
    total = 150
    messages = [{"id": f"m{i}"} for i in range(total)]
    details = {f"m{i}": {"attachments": []} for i in range(total)}
    first = FakeGmailClient(messages, details, page_size=100)
    partial = context.connectors.fetch_gmail_attachments(
        actor, client=first, since="2026/12/01", max_pages=1
    )
    assert partial.partial is True
    assert context.connectors._gmail_page_token() == "100"

    changed = FakeGmailClient(messages, details, page_size=100)
    context.connectors.fetch_gmail_attachments(
        actor, client=changed, query="from:ada@example.com", since="2026/12/01"
    )
    assert changed.list_requests[0]["page_token"] is None
    assert changed.list_requests[0]["query"] == "has:attachment from:ada@example.com"


def test_page_token_is_discarded_when_since_changes(context, actor):
    total = 150
    messages = [{"id": f"m{i}"} for i in range(total)]
    details = {f"m{i}": {"attachments": []} for i in range(total)}
    first = FakeGmailClient(messages, details, page_size=100)
    partial = context.connectors.fetch_gmail_attachments(
        actor, client=first, since="2026/12/01", max_pages=1
    )
    assert partial.partial is True
    assert context.connectors._gmail_page_token() == "100"

    changed = FakeGmailClient(messages, details, page_size=100)
    context.connectors.fetch_gmail_attachments(
        actor, client=changed, since="2026/12/02"
    )
    assert changed.list_requests[0]["page_token"] is None
    assert changed.list_requests[0]["since"] == "2026/12/02"


def test_attachment_filter_skips_small_images_and_unsupported_types(context, actor, tmp_path):
    import os

    from file_factory import make_png
    from PIL import Image

    small = make_png(tmp_path / "small.png").read_bytes()
    noise = Image.frombytes("RGB", (300, 300), os.urandom(300 * 300 * 3))
    large_path = tmp_path / "large.png"
    noise.save(large_path, format="PNG")
    large = large_path.read_bytes()
    assert len(large) >= 20 * 1024
    client = FakeGmailClient(
        [{"id": "msg-types"}],
        {
            "msg-types": {
                "attachments": [
                    {"filename": "small.png", "size": len(small), "data": small},
                    {"filename": "large.png", "size": len(large), "data": large},
                    {"filename": "notes.txt", "size": 10, "data": b"hello world"},
                ]
            }
        },
    )
    results = context.connectors.fetch_gmail_attachments(
        actor, client=client, since="2026/12/01"
    )
    assert [item["filename"] for item in results] == ["large.png"]
    assert results.skipped == 2
    assert strings.t("gmail_attachments_skipped", count=2) == results.message


def test_gmail_service_rejects_bad_since(context, actor):
    client = FakeGmailClient([], {})
    with pytest.raises(FolioError) as exc:
        context.connectors.fetch_gmail_attachments(
            actor, client=client, since="2026-12-01"
        )
    assert exc.value.message == strings.t("error_gmail_since_invalid")
    assert client.list_calls == 0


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
    assert calls[0][1]["q"] == "has:attachment"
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
