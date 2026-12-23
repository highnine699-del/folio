"""Google connection helpers for Folio (Phase 6).

Secrets are stored through ``keyring`` only. The Google client wrapper is an
allowlist: it exposes read and upload calls and never implements a send call.
The Gmail intake step requests only the ``gmail.readonly`` scope.
"""

from __future__ import annotations

import base64
import json
import re
import time
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from app import strings
from app.errors import FolioError

try:
    import keyring as _keyring
except ImportError:  # pragma: no cover - keyring may be unavailable in tests
    _keyring = None

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
GMAIL_INTAKE_SCOPES = [GMAIL_READONLY_SCOPE]
# Phase 8: requested only when a supervisor turns on Email Assist.
EMAIL_ASSIST_SCOPES = [GMAIL_MODIFY_SCOPE]
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GMAIL_MAX_LIST_PAGES = 50
GMAIL_PAGE_SIZE = 100
GMAIL_DEFAULT_SINCE_DAYS = 30
FOLIO_LABELS = ("Folio/High", "Folio/Normal", "Folio/Low")
FOLIO_LABEL_PREFIX = "Folio/"
SUPPORTED_ATTACHMENT_EXTENSIONS = frozenset({".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff"})
IMAGE_ATTACHMENT_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".tif", ".tiff"})
MIN_IMAGE_ATTACHMENT_BYTES = 20 * 1024
_HAS_ATTACHMENT_RE = re.compile(r"(?:^|\s)has:attachment(?=\s|$)", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}/\d{2}/\d{2}$")
_EPOCH_RE = re.compile(r"^\d+$")

ALLOWED_GOOGLE_METHODS = frozenset(
    {
        "get_profile",
        "list_files",
        "upload_file",
        "download_file",
        "list_messages",
        "get_message",
        "download_attachment",
        "list_folders",
        # Phase 8 additions: labels.list, labels.create, messages.modify,
        # drafts.create. No send method exists anywhere in the wrapper.
        "list_labels",
        "create_label",
        "modify_message",
        "create_draft",
    }
)


class GoogleClientError(FolioError):
    """A plain-language error from a Google call."""


def is_token_expired(exc: BaseException) -> bool:
    """True when Google says the OAuth token can no longer be used."""
    text = str(exc).lower()
    markers = ("invalid_grant", "token has been expired", "token expired", "401", "unauthorized")
    return any(marker in text for marker in markers)


def is_rate_limited(exc: BaseException) -> bool:
    """True when Google says the request hit a rate limit or quota."""
    text = str(exc).lower()
    markers = ("rate limit", "ratelimit", "quota", "429", "userratelimit", "too many requests")
    return any(marker in text for marker in markers)


def call_with_backoff(
    fn,
    *args: Any,
    max_attempts: int = 4,
    base_delay: float = 0.5,
    sleep=time.sleep,
    **kwargs: Any,
):
    """Call fn and retry with growing delays when Google rate limits us."""
    last_exc: BaseException | None = None
    for attempt in range(max_attempts):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            last_exc = exc
            if not is_rate_limited(exc) or attempt == max_attempts - 1:
                raise
            sleep(base_delay * (2**attempt))
    assert last_exc is not None
    raise last_exc


def _decode_body(data: str | None) -> bytes:
    """Decode Gmail base64url attachment data (tolerant of missing padding)."""
    if not data:
        return b""
    if isinstance(data, bytes):
        data = data.decode("ascii")
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _collect_parts(part: dict[str, Any]):
    """Yield a MIME part and all nested parts."""
    if not isinstance(part, dict):
        return
    yield part
    for child in part.get("parts") or []:
        yield from _collect_parts(child)


def _part_headers(part: dict[str, Any]) -> dict[str, str]:
    """Return lower-case header names mapped to their value."""
    headers: dict[str, str] = {}
    for header in part.get("headers") or []:
        if isinstance(header, dict):
            name = str(header.get("name", "")).lower()
            if name:
                headers[name] = str(header.get("value", ""))
    return headers


def attachment_skip_reason(attachment: dict[str, Any]) -> str | None:
    """Return why an attachment must be skipped, or None to import it.

    Skips inline images, files outside PDF, JPG, PNG and TIFF, and images
    smaller than 20 KB. A PDF is never skipped because of a Content-ID.
    """
    content_id = str(attachment.get("content_id") or "").strip()
    disposition = str(attachment.get("disposition") or "").lower()
    suffix = Path(str(attachment.get("filename") or "")).suffix.lower()
    # The inline rules apply to images only. A PDF is never skipped because
    # it is marked inline or because it has a Content-ID.
    if suffix in IMAGE_ATTACHMENT_EXTENSIONS:
        if "inline" in disposition:
            return "inline"
        if content_id and "attachment" not in disposition:
            return "inline"
    if suffix not in SUPPORTED_ATTACHMENT_EXTENSIONS:
        return "type"
    data = attachment.get("data")
    if data is None or len(data) == 0:
        return "empty"
    size = int(attachment.get("size") or len(data))
    if suffix in IMAGE_ATTACHMENT_EXTENSIONS and size < MIN_IMAGE_ATTACHMENT_BYTES:
        return "small_image"
    return None


def normalize_gmail_since(value: Any) -> str | None:
    """Return a Gmail ``after:`` value as YYYY/MM/DD or epoch seconds."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise GoogleClientError(strings.t("error_gmail_since_invalid"))
    if isinstance(value, datetime):
        return value.date().strftime("%Y/%m/%d")
    if isinstance(value, date):
        return value.strftime("%Y/%m/%d")
    text = str(value).strip()
    if not text:
        return None
    if _EPOCH_RE.fullmatch(text):
        return text
    if _DATE_RE.fullmatch(text):
        try:
            datetime.strptime(text, "%Y/%m/%d")
        except ValueError as exc:
            raise GoogleClientError(strings.t("error_gmail_since_invalid")) from exc
        return text
    raise GoogleClientError(strings.t("error_gmail_since_invalid"))


def normalize_gmail_query(query: Any, since: Any = None) -> tuple[str, str | None]:
    """Ensure the query has ``has:attachment`` and a valid ``since`` value."""
    q = str(query or "").strip()
    if not _HAS_ATTACHMENT_RE.search(q):
        q = f"has:attachment {q}".strip()
    return q, normalize_gmail_since(since)


def build_gmail_query(query: Any, since: Any = None) -> str:
    """Return the exact Gmail ``q`` string for a message list call."""
    q, normalized_since = normalize_gmail_query(query, since)
    if normalized_since:
        q = f"{q} after:{normalized_since}".strip()
    return q

class GoogleClient:
    """Small allowlist wrapper around the Google API clients.

    The raw Google service object stays inside this class. Any method that is
    not in ``ALLOWED_GOOGLE_METHODS`` raises ``AttributeError``. Names that
    start with ``send`` are always refused.
    """

    def __init__(self, credentials: Any = None, service: Any = None) -> None:
        # ``service`` is a raw Gmail API resource for read-only calls. It is
        # kept private and never returned to callers.
        self.credentials = credentials
        self._service = service

    def __getattr__(self, name: str) -> Any:
        if name.startswith("send"):
            raise AttributeError(f"GoogleClient does not allow {name!r}")
        if name not in ALLOWED_GOOGLE_METHODS:
            raise AttributeError(f"GoogleClient does not allow {name!r}")
        raise AttributeError(f"GoogleClient method {name!r} is not implemented")

    # -- Gmail read-only operations -------------------------------------
    def list_messages(
        self,
        query: str = "",
        since: Any = None,
        max_results: int = GMAIL_PAGE_SIZE,
        max_pages: int = GMAIL_MAX_LIST_PAGES,
        page_token: str | None = None,
        stop_when_seen: Any = None,
        ensure_attachment: bool = True,
    ) -> list[dict[str, Any]]:
        """List Gmail messages, page by page, up to a safety cap.

        When the page cap is hit, the messages collected so far are returned
        and ``last_partial`` is set with ``last_page_token`` for the next run.
        A page where every message is already seen stops listing early.
        """
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        if ensure_attachment:
            q, normalized_since = normalize_gmail_query(query, since)
            q_string = build_gmail_query(q, normalized_since)
        else:
            normalized_since = normalize_gmail_since(since)
            q_string = str(query or "").strip()
            if normalized_since:
                q_string = f"{q_string} after:{normalized_since}".strip()
        page_size = min(max(int(max_results or GMAIL_PAGE_SIZE), 1), 500)
        messages: list[dict[str, Any]] = []
        token: str | None = page_token or None
        pages = 0
        self.last_partial = False
        self.last_page_token = None
        while True:
            pages += 1
            request: dict[str, Any] = {
                "userId": "me",
                "q": q_string,
                "maxResults": page_size,
            }
            if token:
                request["pageToken"] = token
            result = call_with_backoff(
                self._service.users().messages().list(**request).execute
            )
            page_messages = list(result.get("messages", []) or [])
            next_token = result.get("nextPageToken")
            if stop_when_seen is not None and page_messages and all(
                bool(str(m.get("id") or m.get("message_id") or ""))
                and bool(stop_when_seen(str(m.get("id") or m.get("message_id") or "")))
                for m in page_messages
            ):
                break
            messages.extend(page_messages)
            token = next_token
            if not token:
                break
            if pages >= max_pages:
                self.last_partial = True
                self.last_page_token = token
                break
        return messages

    def get_message(self, message_id: str) -> dict[str, Any]:
        """Read one Gmail message, headers, body text and attachments."""
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        raw = call_with_backoff(
            self._service.users()
            .messages()
            .get(userId="me", id=message_id, format="full")
            .execute
        )
        attachments: list[dict[str, Any]] = []
        payload = raw.get("payload") or {}
        headers = _part_headers(payload)
        subject = headers.get("subject", "")
        body_text = ""
        for part in _collect_parts(payload):
            filename = part.get("filename") or ""
            part_body = part.get("body", {}) or {}
            attachment_id = part_body.get("attachmentId")
            mime_type = str(part.get("mimeType", ""))
            if not filename and mime_type == "text/plain" and not attachment_id:
                body_text = body_text or _decode_body(part_body.get("data")).decode(
                    "utf-8", errors="replace"
                )
            if not filename or not attachment_id:
                continue
            attachment = call_with_backoff(
                self._service.users()
                .messages()
                .attachments()
                .get(userId="me", messageId=message_id, id=attachment_id)
                .execute
            )
            part_headers = _part_headers(part)
            content_id = (
                part_headers.get("content-id")
                or str(part.get("contentId") or "")
            )
            disposition = (
                part_headers.get("content-disposition")
                or str(part.get("disposition") or "")
            )
            data = _decode_body(attachment.get("data"))
            attachments.append(
                {
                    "filename": filename,
                    "mime_type": mime_type,
                    "data": data,
                    "content_id": content_id,
                    "disposition": disposition,
                    "size": int(part_body.get("size") or len(data)),
                }
            )
        return {
            "id": message_id,
            "thread_id": raw.get("threadId"),
            "subject": subject,
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "message_id_header": headers.get("message-id", ""),
            "headers": headers,
            "body": body_text or raw.get("snippet", ""),
            "snippet": raw.get("snippet", ""),
            "attachments": attachments,
        }

    # -- Gmail label and draft operations (Phase 8) ----------------------
    def list_labels(self) -> list[dict[str, Any]]:
        """List Gmail labels (labels.list)."""
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        result = call_with_backoff(
            self._service.users().labels().list(userId="me").execute
        )
        return list(result.get("labels", []) or [])

    def create_label(self, name: str) -> dict[str, Any]:
        """Find or create one Folio/* label (labels.create)."""
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        label_name = str(name or "").strip()
        if not label_name.startswith(FOLIO_LABEL_PREFIX):
            raise GoogleClientError(strings.t("error_label_not_folio"))
        for label in self.list_labels():
            if label.get("name") == label_name:
                return label
        return call_with_backoff(
            self._service.users()
            .labels()
            .create(userId="me", body={"name": label_name})
            .execute
        )

    def _resolve_folio_label_id(self, value: str) -> str:
        """Resolve a Folio/* label name or id. Other labels are refused."""
        token = str(value or "").strip()
        if token.startswith(FOLIO_LABEL_PREFIX):
            label = self.create_label(token)
            label_id = label.get("id")
            if not label_id:
                raise GoogleClientError(strings.t("error_label_not_folio"))
            return str(label_id)
        for label in self.list_labels():
            if str(label.get("id")) == token:
                if str(label.get("name", "")).startswith(FOLIO_LABEL_PREFIX):
                    return token
                break
        raise GoogleClientError(strings.t("error_label_not_folio"))

    def modify_message(
        self,
        message_id: str,
        add_labels: list[str] | tuple[str, ...] | None = None,
        remove_labels: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Add or remove Folio/* labels on a message (messages.modify)."""
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        add_ids = [self._resolve_folio_label_id(value) for value in (add_labels or ())]
        remove_ids = [self._resolve_folio_label_id(value) for value in (remove_labels or ())]
        return call_with_backoff(
            self._service.users()
            .messages()
            .modify(
                userId="me",
                id=message_id,
                body={"addLabelIds": add_ids, "removeLabelIds": remove_ids},
            )
            .execute
        )

    def create_draft(
        self,
        thread_id: str | None = None,
        to: str = "",
        subject: str = "",
        body: str = "",
        in_reply_to: str | None = None,
        references: str | None = None,
    ) -> dict[str, Any]:
        """Create a reply draft in the same thread (drafts.create). Never sends."""
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        message = EmailMessage()
        if to:
            message["To"] = to
        if subject:
            message["Subject"] = subject
        if in_reply_to:
            message["In-Reply-To"] = in_reply_to
        if references:
            message["References"] = references
        message.set_content(body or "")
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
        draft_message: dict[str, Any] = {"raw": raw}
        if thread_id:
            draft_message["threadId"] = str(thread_id)
        return call_with_backoff(
            self._service.users()
            .drafts()
            .create(userId="me", body={"message": draft_message})
            .execute
        )

    def download_attachment(self, message_id: str, attachment_id: str) -> bytes:
        if self._service is None:
            raise GoogleClientError(strings.t("error_google_not_connected"))
        raw = call_with_backoff(
            self._service.users()
            .messages()
            .attachments()
            .get(userId="me", messageId=message_id, id=attachment_id)
            .execute
        )
        return _decode_body(raw.get("data"))

    # -- Drive ----------------------------------------------------------
    def get_profile(self) -> dict[str, Any]:
        return {}

    def list_files(self, folder_id: str | None = None, page_size: int = 100) -> list[dict[str, Any]]:
        return []

    def list_folders(self) -> list[dict[str, Any]]:
        return self.list_files()

    def upload_file(self, path: str, name: str | None = None, folder_id: str | None = None) -> dict[str, Any]:
        return {"id": None, "name": name or path}

    def download_file(self, file_id: str, destination: str) -> str:
        return destination


def _client_info(client_config: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the installed-app client block from a Google client config."""
    if not isinstance(client_config, dict):
        return None
    for key in ("installed", "web"):
        block = client_config.get(key)
        if isinstance(block, dict) and block.get("client_id"):
            return block
    if client_config.get("client_id"):
        return client_config
    return None


def build_credentials(
    refresh_token: str | None,
    client_config: dict[str, Any] | None = None,
    scopes: list[str] | None = None,
):
    """Build Google credentials from the stored refresh token and client config."""
    if not refresh_token:
        raise GoogleClientError(strings.t("error_google_no_token"))
    info = _client_info(client_config)
    if info is None:
        raise GoogleClientError(strings.t("error_google_config_missing"))
    try:
        from google.oauth2.credentials import Credentials
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise GoogleClientError(strings.t("error_google_config_missing")) from exc
    return Credentials(
        token=None,
        refresh_token=str(refresh_token),
        token_uri=str(info.get("token_uri") or GOOGLE_TOKEN_URI),
        client_id=str(info.get("client_id")),
        client_secret=str(info.get("client_secret") or ""),
        scopes=list(scopes or GMAIL_INTAKE_SCOPES),
    )


def build_gmail_service(credentials: Any):
    """Build a read-only Gmail API service from Google credentials."""
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise GoogleClientError(strings.t("error_google_config_missing")) from exc
    return build("gmail", "v1", credentials=credentials, cache_discovery=False)


def build_flow(client_config: dict[str, Any] | None = None, scopes: list[str] | None = None):
    """Build an installed-app OAuth flow when google-auth-oauthlib is present."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except (ImportError, ValueError):
        return None
    if not client_config:
        return None
    return InstalledAppFlow.from_client_config(
        client_config,
        scopes=scopes or GMAIL_INTAKE_SCOPES,
    )


def run_installed_app_flow(
    client_config: dict[str, Any] | None = None,
    scopes: list[str] | None = None,
    flow: Any = None,
    *,
    port: int = 0,
    open_browser: bool = True,
):
    """Run the Google installed-app OAuth flow and return the credentials."""
    if flow is None:
        flow = build_flow(client_config, scopes)
    if flow is None:
        raise GoogleClientError(strings.t("error_google_config_missing"))
    try:
        return flow.run_local_server(port=port, open_browser=open_browser)
    except Exception as exc:
        raise GoogleClientError(strings.t("error_google_sign_in_failed")) from exc


def keyring_get(service_name: str, key: str) -> str | None:
    if _keyring is None:
        return None
    try:
        return _keyring.get_password(service_name, key)
    except (RuntimeError, OSError, ValueError, KeyError):
        return None


def keyring_set(service_name: str, key: str, value: str) -> None:
    """Store a secret. Raise a plain-language error when storage fails."""
    if _keyring is None:
        raise GoogleClientError(strings.t("error_keyring_store_failed"))
    try:
        _keyring.set_password(service_name, key, value)
    except Exception as exc:
        raise GoogleClientError(strings.t("error_keyring_store_failed")) from exc


def keyring_delete(service_name: str, key: str) -> None:
    if _keyring is None:
        return
    try:
        _keyring.delete_password(service_name, key)
    except (RuntimeError, OSError, ValueError, KeyError):
        return


def parse_scopes(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        except (ValueError, TypeError):
            pass
        return [part.strip() for part in value.split() if part.strip()]
    return [str(value)]
