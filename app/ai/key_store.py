"""Keyring-only storage for AI provider secrets.

The Gemini API key is written to and read from the operating system keyring
only. It is never stored in the database, in a file or in the logs. The key
ring key name is not a secret.

The OS backend is chosen by the ``keyring`` library in ``keyring.get_keyring()``.
On Windows this is the Windows Credential Locker, on macOS the Keychain, and on
Linux the Secret Service (libsecret). When no OS keyring exists, the library
returns ``keyring.backends.fail.Keyring`` (priority 0). Folio detects that and
refuses to store a key.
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


def keyring_available(keyring_module: Any = None) -> bool:
    """True when a real OS keyring backend is present.

    The ``keyring`` library picks the platform backend in
    ``keyring.get_keyring()``. Its fail backend has priority 0 and raises on
    every call, so it means no OS keyring is available.
    """
    module = _module(keyring_module)
    if module is None:
        return False
    get_keyring = getattr(module, "get_keyring", None)
    if get_keyring is None:
        # A small fake keyring object used by tests, or another backend
        # object with the two methods.
        return bool(
            hasattr(module, "get_password") and hasattr(module, "set_password")
        )
    try:
        backend = get_keyring()
    except Exception:  # noqa: BLE001
        return False
    if backend is None:
        return False
    cls = type(backend)
    module_name = str(getattr(cls, "__module__", "") or "").lower()
    class_name = str(getattr(cls, "__name__", "") or "").lower()
    if "backends.fail" in module_name or class_name in ("failkeyring",):
        return False
    try:
        priority = getattr(backend, "priority", 1)
        if priority is not None and float(priority) <= 0:
            return False
    except (TypeError, ValueError):
        pass
    return bool(
        hasattr(backend, "get_password") and hasattr(backend, "set_password")
    )


def keyring_backend_name(keyring_module: Any = None) -> str:
    """Name of the OS keyring backend class, or "" when none is chosen."""
    module = _module(keyring_module)
    if module is None:
        return ""
    try:
        get_keyring = getattr(module, "get_keyring", None)
        backend = get_keyring() if get_keyring is not None else module
    except Exception:  # noqa: BLE001
        return ""
    if backend is None:
        return ""
    return str(type(backend).__name__)


def get_gemini_api_key(keyring_module: Any = None) -> str:
    """Read the Gemini API key from the keyring. Return "" when none is set."""
    module = _module(keyring_module)
    if module is None or not keyring_available(keyring_module):
        return ""
    try:
        value = module.get_password(SERVICE_NAME, GEMINI_API_KEY_NAME)
    except Exception:  # noqa: BLE001
        return ""
    return str(value or "")


def has_gemini_api_key(keyring_module: Any = None) -> bool:
    return bool(get_gemini_api_key(keyring_module))


def set_gemini_api_key(value: str, keyring_module: Any = None) -> None:
    """Save the Gemini API key in the keyring only. Refuse when none exists."""
    module = _module(keyring_module)
    if module is None or not keyring_available(keyring_module):
        raise FolioError(strings.t("error_ai_keyring_unavailable"))
    try:
        module.set_password(SERVICE_NAME, GEMINI_API_KEY_NAME, str(value))
    except Exception as exc:
        raise FolioError(strings.t("error_keyring_store_failed")) from exc


def delete_gemini_api_key(keyring_module: Any = None) -> None:
    """Remove the Gemini API key from the keyring if it is there."""
    module = _module(keyring_module)
    if module is None or not keyring_available(keyring_module):
        return
    try:
        module.delete_password(SERVICE_NAME, GEMINI_API_KEY_NAME)
    except Exception:  # noqa: BLE001
        return
