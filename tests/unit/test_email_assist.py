"""Phase 8 Email Assist tests with a mocked Gmail client."""

from __future__ import annotations

import io
import json
import logging

import pytest
from PySide6.QtCore import Qt

from app import strings
from app.connectors import email_rules
from app.connectors.google import (
    EMAIL_ASSIST_SCOPES,
    FOLIO_LABELS,
    GMAIL_MODIFY_SCOPE,
    GMAIL_READONLY_SCOPE,
    GoogleClient,
    GoogleClientError,
)
from app.db.models import AutomationEvent, Connector
from app.errors import FolioError, PermissionDenied, ValidationError
from app.services.connector_service import ConnectorService
from app.ui.main_window import MainWindow
from app.ui.strings import t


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
    def __init__(self, refresh_token="refresh-new", scopes=None):
        self.refresh_token = refresh_token
        self.token = "access-new"
        self.scopes = tuple(scopes or EMAIL_ASSIST_SCOPES)


class FakeGmailAssist:
    """Mocked Gmail client recording every call and allowing no send."""

    def __init__(self, details, *, messages=None):
        self.details = details
        self.messages = messages or [{"id": mid} for mid in details]
        self.drafts_created = []
        self.label_modifications = []
        self.labels_created = []
        self.calls = []
        self.last_partial = False
        self.last_page_token = None

    def list_messages(self, query="", since=None, max_results=100, **_kwargs):
        self.calls.append(("list_messages", query))
        return self.messages

    def get_message(self, message_id):
        self.calls.append(("get_message", message_id))
        return self.details[message_id]

    def modify_message(self, message_id, add_labels=None, remove_labels=None):
        self.calls.append(("modify_message", message_id))
        self.label_modifications.append(
            {"message_id": message_id, "add": list(add_labels or []), "remove": list(remove_labels or [])}
        )
        return {"id": message_id}

    def create_draft(
        self,
        thread_id=None,
        to="",
        subject="",
        body="",
        in_reply_to=None,
        references=None,
        **_kwargs,
    ):
        self.calls.append(("create_draft", thread_id))
        draft = {
            "id": f"draft-{len(self.drafts_created) + 1}",
            "thread_id": thread_id,
            "to": to,
            "subject": subject,
            "body": body,
            "in_reply_to": in_reply_to,
            "references": references,
        }
        self.drafts_created.append(draft)
        return {"id": draft["id"], "message": {"id": "msg-draft", "threadId": thread_id}}

    def send(self, *args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("send must never be called")


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _detail(
    subject="Please approve the budget",
    sender="Ada Lovelace <ada@example.com>",
    body="This is urgent and needs approval before the deadline.",
    *,
    headers=None,
    thread_id="thread-1",
    message_id_header="<msg1@example.com>",
):
    return {
        "id": "m1",
        "thread_id": thread_id,
        "subject": subject,
        "from": sender,
        "headers": headers or {},
        "body": body,
        "snippet": body[:100],
        "message_id_header": message_id_header,
        "attachments": [],
    }


def _connect_google(context, actor, scopes, keyring=None):
    keyring = keyring or FakeKeyring()
    service = ConnectorService(
        context.db.session_factory,
        context.config,
        context.settings,
        context.audit,
        keyring_module=keyring,
        ingest=context.ingest,
    )
    info = service.connect_google(
        actor,
        refresh_token="refresh-123",
        account_email="ada@example.com",
        scopes=scopes,
    )
    return service, info, keyring


def _enable(context, actor):
    return context.connectors.enable_email_assist(actor, True)


# -- allowlist -----------------------------------------------------------
def test_allowlist_has_no_send_and_refuses_other_labels():
    client = GoogleClient()
    for name in ("send_email", "send_message", "delete_message", "trash_message"):
        with pytest.raises(AttributeError):
            getattr(client, name)
    for method in ("list_labels", "create_label", "modify_message", "create_draft"):
        assert hasattr(GoogleClient, method)


def test_modify_wrapper_refuses_non_folio_labels_and_accepts_folio_labels():
    calls = []

    class Execute:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return self.data

    class Labels:
        def list(self, **kwargs):
            return Execute(
                {
                    "labels": [
                        {"id": "Label_1", "name": "Folio/High"},
                        {"id": "Label_2", "name": "Important"},
                    ]
                }
            )

        def create(self, **kwargs):
            calls.append(("labels.create", kwargs))
            return Execute({"id": "Label_9", "name": kwargs["body"]["name"]})

    class Messages:
        def modify(self, **kwargs):
            calls.append(("messages.modify", kwargs))
            return Execute({"id": kwargs["id"]})

    class Users:
        def labels(self):
            return Labels()

        def messages(self):
            return Messages()

    class Service:
        def users(self):
            return Users()

    client = GoogleClient(service=Service())
    with pytest.raises(GoogleClientError) as exc:
        client.modify_message("m1", add_labels=["Important"])
    assert exc.value.message == strings.t("error_label_not_folio")
    with pytest.raises(GoogleClientError):
        client.modify_message("m1", remove_labels=["Label_2"])
    assert calls == []

    client.modify_message("m1", add_labels=["Folio/High"])
    assert calls == [
        (
            "messages.modify",
            {"userId": "me", "id": "m1", "body": {"addLabelIds": ["Label_1"], "removeLabelIds": []}},
        )
    ]


# -- priority rules and optional AI --------------------------------------
def test_rules_file_is_editable_and_priorities_follow_sender_and_keywords(context):
    rules = email_rules.load_email_rules(context.config)
    assert "urgent" in rules["high_keywords"]
    rules["high_senders"] = ["boss@example.com"]
    rules["low_senders"] = ["promo@example.com"]
    email_rules.save_email_rules(context.config, rules)
    loaded = email_rules.load_email_rules(context.config)
    assert loaded["high_senders"] == ["boss@example.com"]

    assert (
        email_rules.classify_with_rules(
            _detail(sender="Boss <boss@example.com>", body="hello"), loaded
        )
        == "High"
    )
    assert (
        email_rules.classify_with_rules(
            _detail(sender="Promo <promo@example.com>", body="hello"), loaded
        )
        == "Low"
    )
    assert (
        email_rules.classify_with_rules(
            _detail(sender="Sam <sam@example.com>", body="Please approve this"), loaded
        )
        == "High"
    )
    assert (
                    email_rules.classify_with_rules(
                _detail(
                    subject="Hello",
                    sender="Sam <sam@example.com>",
                    body="Just a normal note",
                ),
                loaded,
            )
            == "Normal"
    )


def test_email_text_is_not_sent_to_ai_when_setting_is_off(context, actor):
    _enable(context, actor)
    calls = []

    class FakeProvider:
        name = "gemini"

        def suggest(self, text, rule_suggestion):
            calls.append(text)
            return '{"priority": "Low"}'

    client = FakeGmailAssist({"m1": _detail(body="SECRET-EMAIL-TEXT")})
    result = context.connectors.prioritise_email(
        actor, "m1", client=client, provider=FakeProvider()
    )
    assert calls == []
    assert result["priority"] == "High"
    assert result["source"] == "rules"


def test_ai_priority_uses_strict_json_and_falls_back_to_rules(context, actor):
    _enable(context, actor)
    context.connectors.set_email_assist_allow_ai(actor, True)
    seen = []

    class GoodProvider:
        name = "gemini"

        def suggest(self, text, rule_suggestion):
            seen.append(text)
            return '{"priority": "Low"}'

    class BadProvider:
        name = "gemini"

        def suggest(self, text, rule_suggestion):
            return '{"priority": "Very High", "extra": 1}'

    client = FakeGmailAssist({"m1": _detail(body="SECRET-EMAIL-TEXT")})
    good = context.connectors.prioritise_email(actor, "m1", client=client, provider=GoodProvider())
    assert good["priority"] == "Low"
    assert good["source"] == "ai"
    assert seen and "SECRET-EMAIL-TEXT" in seen[0]

    bad = context.connectors.prioritise_email(actor, "m1", client=client, provider=BadProvider())
    assert bad["priority"] == "High"
    assert bad["source"] == "rules"


def test_ai_setting_defaults_off_and_needs_supervisor(context, actor):
    assert context.connectors.email_assist_status(actor)["allow_ai"] is False
    operator = type(actor)(user_id=999, name="Op", role="operator")
    with pytest.raises(PermissionDenied):
        context.connectors.set_email_assist_allow_ai(operator, True)
    context.connectors.set_email_assist_allow_ai(actor, True)
    assert context.connectors.email_assist_status(actor)["allow_ai"] is True


# -- labels limited to Folio/* and idempotent ----------------------------
def test_labels_are_limited_to_folio_and_added_once(context, actor):
    _enable(context, actor)
    client = FakeGmailAssist({"m1": _detail()})

    with pytest.raises(ValidationError) as exc:
        context.connectors.add_label(actor, "m1", label="Important", client=client)
    assert exc.value.message == strings.t("error_label_not_folio")
    assert client.label_modifications == []

    first = context.connectors.add_label(actor, "m1", client=client)
    assert first["added"] is True
    assert first["label"] in FOLIO_LABELS
    assert client.label_modifications == [
        {"message_id": "m1", "add": [first["label"]], "remove": []}
    ]

    second = context.connectors.add_label(actor, "m1", client=client)
    assert second["added"] is False
    assert second["duplicate"] is True
    assert len(client.label_modifications) == 1
    with context.db.session() as session:
        keys = [row.external_event_id for row in session.query(AutomationEvent).all()]
    assert "gmail-label:m1" in keys


# -- drafts: skip automatic mail and newsletter, one per message ---------
@pytest.mark.parametrize(
    "detail",
    [
        _detail(headers={"Auto-Submitted": "auto-replied"}),
        _detail(headers={"Precedence": "bulk"}),
        _detail(headers={"Precedence": "junk"}),
        _detail(headers={"Precedence": "list"}),
        _detail(headers={"List-Unsubscribe": "<mailto:leave@example.com>"}),
        _detail(headers={"X-Autoreply": "yes"}),
        _detail(sender="noreply@example.com"),
        _detail(sender="MAILER-DAEMON@example.com"),
        _detail(sender="Ada <ada@example.com>"),
        _detail(sender="News <newsletter@example.com>"),
    ],
)
def test_newsletters_and_automatic_messages_get_no_draft(context, actor, detail):
    if "ada@example.com" in str(detail.get("from", "")):
        _connect_google(context, actor, [GMAIL_MODIFY_SCOPE])
    _enable(context, actor)
    client = FakeGmailAssist({"m1": detail})
    result = context.connectors.create_draft(actor, "m1", client=client)
    assert result["skipped"] is True
    assert result["draft_id"] is None
    assert result["message"] == strings.t("email_assist_draft_skipped")
    assert client.drafts_created == []
    with context.db.session() as session:
        assert session.query(AutomationEvent).count() == 0


def test_two_fetches_give_one_draft_in_the_right_thread(context, actor):
    _enable(context, actor)
    detail = _detail(subject="Question about invoice", message_id_header="<abc@example.com>")
    client = FakeGmailAssist({"m1": detail})

    first = context.connectors.create_draft(actor, "m1", client=client)
    assert first["skipped"] is False
    assert first["draft_id"] == "draft-1"
    assert len(client.drafts_created) == 1
    draft = client.drafts_created[0]
    assert draft["thread_id"] == "thread-1"
    assert draft["to"] == "ada@example.com"
    assert draft["subject"] == "Re: Question about invoice"
    assert "Thank you for your email" in draft["body"]

    second = context.connectors.create_draft(actor, "m1", client=client)
    assert second["duplicate"] is True
    assert second["skipped"] is True
    assert second["message"] == strings.t("gmail_draft_already_exists")
    assert len(client.drafts_created) == 1
    with context.db.session() as session:
        keys = [row.external_event_id for row in session.query(AutomationEvent).all()]
    assert keys == ["gmail-draft:m1"]


def test_draft_requires_email_assist_enabled(context, actor):
    client = FakeGmailAssist({"m1": _detail()})
    with pytest.raises(ValidationError) as exc:
        context.connectors.create_draft(actor, "m1", client=client)
    assert exc.value.message == strings.t("error_email_assist_disabled")


def test_reply_draft_is_short_acknowledgement_with_reply_headers(context, actor):
    _enable(context, actor)
    detail = _detail(
        subject="Question about invoice",
        body="ORIGINAL-SECRET-BODY",
        message_id_header="<abc@example.com>",
    )
    client = FakeGmailAssist({"m1": detail})
    result = context.connectors.create_draft(actor, "m1", client=client)
    assert result["skipped"] is False
    draft = client.drafts_created[0]
    assert draft["thread_id"] == "thread-1"
    assert draft["subject"] == "Re: Question about invoice"
    assert draft["in_reply_to"] == "<abc@example.com>"
    assert draft["references"] == "<abc@example.com>"
    assert "ORIGINAL-SECRET-BODY" not in draft["body"]
    assert "Thank you for your email" in draft["body"]
    assert draft["body"] == email_rules.build_reply_draft(detail)


def test_reply_draft_uses_reply_to_and_adds_message_id_to_references(context, actor):
    _enable(context, actor)
    detail = _detail(
        subject="Question about invoice",
        sender="Ada Lovelace <ada@example.com>",
        headers={
            "Reply-To": "Accounts Team <accounts@example.com>",
            "References": "<older1@example.com> <older2@example.com>",
            "Message-ID": "<abc@example.com>",
        },
        message_id_header="<abc@example.com>",
    )
    client = FakeGmailAssist({"m1": detail})
    result = context.connectors.create_draft(actor, "m1", client=client)
    assert result["skipped"] is False
    draft = client.drafts_created[0]
    assert draft["to"] == "accounts@example.com"
    assert draft["subject"] == "Re: Question about invoice"
    assert draft["in_reply_to"] == "<abc@example.com>"
    assert draft["references"] == (
        "<older1@example.com> <older2@example.com> <abc@example.com>"
    )


def test_reply_draft_falls_back_to_from_without_reply_to_and_uses_message_id(context, actor):
    _enable(context, actor)
    detail = _detail(
        sender="Ada Lovelace <ada@example.com>",
        headers={"References": "<old@example.com>"},
        message_id_header="<new@example.com>",
    )
    client = FakeGmailAssist({"m1": detail})
    context.connectors.create_draft(actor, "m1", client=client)
    draft = client.drafts_created[0]
    assert draft["to"] == "ada@example.com"
    assert draft["references"] == "<old@example.com> <new@example.com>"


def test_real_create_draft_sets_thread_id_subject_and_reply_headers():
    import base64
    from email import message_from_bytes
    from email.policy import default

    captured = {}

    class Execute:
        def __init__(self, data):
            self.data = data

        def execute(self):
            return self.data

    class Drafts:
        def create(self, **kwargs):
            captured.update(kwargs)
            return Execute({"id": "draft-1"})

    class Users:
        def drafts(self):
            return Drafts()

    class Service:
        def users(self):
            return Users()

    client = GoogleClient(service=Service())
    result = client.create_draft(
        thread_id="thread-9",
        to="ada@example.com",
        subject="Re: Hello",
        body="Short acknowledgement.\n",
        in_reply_to="<mid@example.com>",
        references="<mid@example.com>",
    )
    assert result["id"] == "draft-1"
    message = captured["body"]["message"]
    assert message["threadId"] == "thread-9"
    raw = base64.urlsafe_b64decode(message["raw"] + "==")
    parsed = message_from_bytes(raw, policy=default)
    assert parsed["To"] == "ada@example.com"
    assert parsed["Subject"] == "Re: Hello"
    assert parsed["In-Reply-To"] == "<mid@example.com>"
    assert parsed["References"] == "<mid@example.com>"
    assert "Short acknowledgement." in parsed.get_content()


# -- scope upgrade and reconnect -----------------------------------------
def test_read_only_connection_prompts_reconnect_and_never_silently_upgrades(context, actor):
    service, info, _keyring = _connect_google(
        context, actor, [GMAIL_READONLY_SCOPE]
    )
    result = service.enable_email_assist(actor, True)
    assert result["needs_reconnect"] is True
    assert result["message"] == strings.t("error_email_assist_reconnect")
    assert service.email_assist_status(actor)["needs_reconnect"] is True
    with pytest.raises(FolioError) as exc:
        service.create_draft(actor, "m1")
    assert exc.value.message == strings.t("error_email_assist_reconnect")
    # The stored scope was not changed silently.
    with context.db.session() as session:
        row = session.get(Connector, info.id)
        assert GMAIL_MODIFY_SCOPE not in json.loads(row.scopes)
        assert GMAIL_READONLY_SCOPE in json.loads(row.scopes)

    flow = FakeFlow(FakeCredentials(scopes=[GMAIL_MODIFY_SCOPE]))
    updated = service.reconnect_google(actor, info.id, flow=flow)
    assert GMAIL_MODIFY_SCOPE in updated.scopes
    assert GMAIL_MODIFY_SCOPE in service.email_assist_status(actor)["scopes"]
    assert service.email_assist_status(actor)["needs_reconnect"] is False
    assert flow.calls == [(0, True)]


def test_interactive_connect_requests_modify_only_when_assist_is_on(context, actor):
    keyring = FakeKeyring()
    service = ConnectorService(
        context.db.session_factory,
        context.config,
        context.settings,
        context.audit,
        keyring_module=keyring,
        ingest=context.ingest,
    )
    flow = FakeFlow(FakeCredentials(scopes=[GMAIL_READONLY_SCOPE]))
    flow_holder = {}

    def make_flow(config=None, scopes=None):
        flow_holder["scopes"] = list(scopes or [])
        return flow

    import app.connectors.google as google_module

    original = google_module.build_flow
    google_module.build_flow = make_flow
    try:
        service.enable_email_assist(actor, True)
        service.connect_google_interactive(
            actor, flow=None, account_email="ada@example.com"
        )
        assert flow_holder["scopes"] == EMAIL_ASSIST_SCOPES
    finally:
        google_module.build_flow = original


# -- automation actions and permission row -------------------------------
def test_automation_actions_add_label_and_create_draft_run(context, actor):
    _enable(context, actor)
    client = FakeGmailAssist({"m1": _detail(), "m2": _detail(subject="Second")})
    for action in ("add_label", "create_draft"):
        info = context.automations.create_automation(
            actor,
            {
                "name": f"Action {action}",
                "trigger": {"type": "schedule", "interval_minutes": 60},
                "actions": [{"type": action, "params": {}}],
                "enabled": True,
            },
        )
        result = context.automation_runner.run(
            info.id,
            actor,
            extra={"message_id": "m1" if action == "add_label" else "m2", "client": client},
        )
        assert result.status == "success", result.error
    assert len(client.label_modifications) == 1
    assert len(client.drafts_created) == 1


def test_prioritise_email_permission_row(context, actor, supervisor):
    operator = type(actor)(user_id=999, name="Op", role="operator")
    with pytest.raises(PermissionDenied):
        context.connectors.email_assist_status(operator)
    assert context.connectors.email_assist_status(actor)["enabled"] is False


# -- logs never contain email text or tokens ----------------------------
def test_no_email_text_or_token_in_logs(context, actor):
    _enable(context, actor)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    folio_logger = logging.getLogger("folio")
    folio_logger.addHandler(handler)
    try:
        detail = _detail(
            subject="SECRET-SUBJECT-XYZ",
            body="SECRET-EMAIL-BODY-XYZ",
        )
        detail["headers"] = {"Message-ID": "<secret@example.com>"}
        client = FakeGmailAssist({"m1": detail})

        class BadProvider:
            name = "gemini"

            def suggest(self, text, rule_suggestion):
                raise RuntimeError("SECRET-TOKEN-XYZ")

        context.connectors.set_email_assist_allow_ai(actor, True)
        context.connectors.recent_email_messages(actor, client=client)
        context.connectors.prioritise_email(actor, "m1", client=client, provider=BadProvider())
        context.connectors.create_draft(actor, "m1", client=client)
    finally:
        folio_logger.removeHandler(handler)
        handler.flush()
    output = stream.getvalue()
    for sentinel in ("SECRET-SUBJECT-XYZ", "SECRET-EMAIL-BODY-XYZ", "SECRET-TOKEN-XYZ"):
        assert sentinel not in output


# -- Email Assist screen -------------------------------------------------
def test_email_assist_screen_is_reachable_from_connections(qtbot, context, actor, qapp):
    context.theme.apply(qapp)
    window = MainWindow(connectors=context.connectors, actor=actor, email_assist=context.connectors)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.connectors_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.connectors
    qtbot.mouseClick(window.connectors.email_assist_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.email_assist
    assert window.email_assist.heading.text() == t("email_assist_heading")
    assert t("never sends") in window.email_assist.consent_label.text()
    qtbot.mouseClick(window.email_assist.enable_button, Qt.MouseButton.LeftButton)
    assert window.email_assist.message_label.text() in (
        t("email_assist_enabled"),
        t("email_assist_reconnect_needed"),
    )
    qtbot.mouseClick(window.email_assist.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.connectors
