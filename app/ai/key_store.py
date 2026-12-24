"""Keyring-only storage for AI provider secrets.

The Gemini API key is written to and read from the operating system keyring
only. It is never stored in the database, in a file or in the logs. The key
ring key name is not a secret.
"""

from __future__ import annotations

from typing import Any

from app import strings
from app.errors import FolioError

SERVICE_NAME = "folio"
GEMINI_API_KEY_NAME = "ai:gemini_api_key"

try:  # pragma: no cover - keyring may be unavailable in some test setups
    import keyring as _keyring
except ImportError:  # pragma: no cover
    _keyring = None


def _module(keyring_module: Any = None) -> Any:
    return keyring_module if keyring_module is not None else _keyring


def get_gemini_api_key(keyring_module: Any = None) -> str:
    """Read the Gemini API key from the keyring. Return "" when none is set."""
    module = _module(keyring_module)
    if module is None:
        return ""
    try:
        value = module.get_password(SERVICE_NAME, GEMINI_API_KEY_NAME)
    except Exception:  # noqa: BLE001
        return ""
    return str(value or "")


def has_gemini_api_key(keyring_module: Any = None) -> bool:
    return bool(get_gemini_api_key(keyring_module))


def set_gemini_api_key(value: str, keyring_module: Any = None) -> None:
    """Save the Gemini API key in the keyring only."""
    module = _module(keyring_module)
    if module is None:
        raise FolioError(strings.t("error_keyring_store_failed"))
    try:
        module.set_password(SERVICE_NAME, GEMINI_API_KEY_NAME, str(value))
    except Exception as exc:
        raise FolioError(strings.t("error_keyring_store_failed")) from exc


def delete_gemini_api_key(keyring_module: Any = None) -> None:
    """Remove the Gemini API key from the keyring if it is there."""
    module = _module(keyring_module)
    if module is None:
        return
    try:
        module.delete_password(SERVICE_NAME, GEMINI_API_KEY_NAME)
    except Exception:  # noqa: BLE001
        return
