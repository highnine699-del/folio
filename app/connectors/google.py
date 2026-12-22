"""Google connection helpers for Folio (Phase 6).

Secrets are stored through ``keyring`` only. The Google client wrapper is an
allowlist: it exposes read and upload calls and never implements a send call.
The Gmail intake step requests only the ``gmail.readonly`` scope.
"""

from __future__ import annotations

import base64
import json
import time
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
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"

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
        "create_label",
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
        self, query: str = "", since: str | None = None, max_results: int = 20
    ) -> list[dict[str, Any]]:
        """List Gmail messages that match a query and optional received date."""
        if since:
            query = f"{query} after:{since}".strip()
        if self._service is None:
            return []
        result = call_with_backoff(
            self._service.users()
            .messages()
            .list(userId="me", q=query or None, maxResults=max_results)
            .execute
        )
        return list(result.get("messages", []))

    def get_message(self, message_id: str) -> dict[str, Any]:
        """Read one Gmail message and return its attachments as bytes."""
        if self._service is None:
            return {"id": message_id, "attachments": []}
        raw = call_with_backoff(
            self._service.users()
            .messages()
            .get(userId="me", id=message_id, format="full")
            .execute
        )
        attachments: list[dict[str, Any]] = []
        subject = ""
        headers = raw.get("payload", {}).get("headers", []) or []
        for header in headers:
            if str(header.get("name", "")).lower() == "subject":
                subject = header.get("value", "")
        for part in _collect_parts(raw.get("payload") or {}):
            filename = part.get("filename") or ""
            body = part.get("body", {}) or {}
            attachment_id = body.get("attachmentId")
            if not filename or not attachment_id:
                continue
            attachment = call_with_backoff(
                self._service.users()
                .messages()
                .attachments()
                .get(userId="me", messageId=message_id, id=attachment_id)
                .execute
            )
            attachments.append(
                {
                    "filename": filename,
                    "mime_type": part.get("mimeType", ""),
                    "data": _decode_body(attachment.get("data")),
                }
            )
        return {"id": message_id, "subject": subject, "attachments": attachments}

    def download_attachment(self, message_id: str, attachment_id: str) -> bytes:
        if self._service is None:
            return b""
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
