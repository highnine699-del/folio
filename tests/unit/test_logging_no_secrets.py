"""Logging safety test: no document text, email body or token in the logs."""

from __future__ import annotations

import io
import logging

import pytest
from file_factory import make_pdf

from app.connectors import google as google_module
from app.errors import FolioError


class _FakeKeyring:
    @staticmethod
    def set_password(service, key, value):
        return None

    @staticmethod
    def get_password(service, key):
        return "SECRET-TOKEN-987654"

    @staticmethod
    def delete_password(service, key):
        return None


class _FakeGmail:
    def __init__(self, message_id: str, attachment: bytes):
        self.message_id = message_id
        self.attachment = attachment

    def list_messages(self, query="", since=None, max_results=20):
        return [{"id": self.message_id}]

    def get_message(self, message_id):
        return {
            "id": message_id,
            "subject": "SECRET-EMAIL-BODY-SUBJECT",
            "body": "SECRET-EMAIL-BODY-TEXT",
            "attachments": [
                {"filename": "letter.pdf", "data": self.attachment}
            ],
        }


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def test_logs_never_contain_document_text_email_body_or_tokens(
    context, actor, tmp_path, monkeypatch
):
    monkeypatch.setattr(google_module, "_keyring", _FakeKeyring)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    folio_logger = logging.getLogger("folio")
    folio_logger.addHandler(handler)
    try:
        # Document text is read and stored, but must not reach the log.
        pdf = make_pdf(tmp_path / "secret.pdf", pages=1, text="SECRET-DOCUMENT-TEXT-XYZ")
        context.ingest.import_file(actor, str(pdf))

        # A token is stored and an email body is fetched, but must not be logged.
        context.connectors.connect_google(
            actor, refresh_token="SECRET-TOKEN-987654", account_email="ada@example.com"
        )
        client = _FakeGmail("msg-secret", pdf.read_bytes())
        context.connectors.fetch_gmail_attachments(actor, client=client)

        # An error path must not log a token either.
        broken = _FakeGmail("msg-broken", b"")
        broken.list_messages = lambda **_kwargs: (_ for _ in ()).throw(
            Exception("invalid_grant SECRET-TOKEN-987654")
        )
        with pytest.raises(FolioError):
            context.connectors.fetch_gmail_attachments(actor, client=broken)
    finally:
        folio_logger.removeHandler(handler)

    output = stream.getvalue()
    for handler_ in folio_logger.handlers:
        handler_.flush()
    log_file = context.config.log_path
    if log_file.exists():
        output += log_file.read_text(encoding="utf-8", errors="replace")

    for sentinel in (
        "SECRET-DOCUMENT-TEXT-XYZ",
        "SECRET-EMAIL-BODY-SUBJECT",
        "SECRET-EMAIL-BODY-TEXT",
        "SECRET-TOKEN-987654",
    ):
        assert sentinel not in output, f"secret leaked to logs: {sentinel}"
