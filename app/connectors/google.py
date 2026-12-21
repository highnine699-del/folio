"""Google connection helpers for Folio (Phase 6).

Secrets are stored through ``keyring`` only. The Google client wrapper is an
allowlist: it exposes read and upload calls and never implements a send call.
"""

from __future__ import annotations

import json
from typing import Any

try:
    import keyring as _keyring
except ImportError:  # pragma: no cover - keyring may be unavailable in tests
    _keyring = None


ALLOWED_GOOGLE_METHODS = frozenset(
    {
        "get_profile",
        "list_files",
        "upload_file",
        "download_file",
        "list_messages",
        "get_message",
        "list_folders",
    }
)


class GoogleClient:
    """Small allowlist wrapper around the Google API clients."""

    def __init__(self, credentials: Any = None, service: Any = None) -> None:
        self.credentials = credentials
        self.service = service

    def __getattr__(self, name: str) -> Any:
        if name.startswith("send"):
            raise AttributeError(f"GoogleClient does not allow {name!r}")
        if name not in ALLOWED_GOOGLE_METHODS:
            raise AttributeError(f"GoogleClient does not allow {name!r}")
        raise AttributeError(f"GoogleClient method {name!r} is not implemented")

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

    def list_messages(self, query: str = "", max_results: int = 20) -> list[dict[str, Any]]:
        return []

    def get_message(self, message_id: str) -> dict[str, Any]:
        return {}


def build_flow(client_config: dict[str, Any] | None = None, scopes: list[str] | None = None):
    """Build an OAuth flow when google-auth-oauthlib is available."""
    try:
        from google_auth_oauthlib.flow import Flow
    except (ImportError, ValueError):
        return None
    if not client_config:
        return None
    return Flow.from_client_config(
        client_config,
        scopes=scopes or ["https://www.googleapis.com/auth/drive.file"],
    )


def keyring_get(service_name: str, key: str) -> str | None:
    if _keyring is None:
        return None
    try:
        return _keyring.get_password(service_name, key)
    except (RuntimeError, OSError, ValueError, KeyError):
        return None


def keyring_set(service_name: str, key: str, value: str) -> None:
    if _keyring is None:
        return
    try:
        _keyring.set_password(service_name, key, value)
    except (RuntimeError, OSError, ValueError, KeyError):
        return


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
