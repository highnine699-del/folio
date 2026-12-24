"""AI suggestion provider interface and factory.

Providers: ``none`` (rules only), ``gemini`` (google-genai, cloud) and
``ollama`` (httpx, local at http://localhost:11434). The provider name, model
names and the Gemini API key are settings and keyring values; nothing is
hardcoded in a prompt or a file.
"""

from __future__ import annotations

from typing import Any, Protocol

from app import strings
from app.ai.gemini import TIMEOUT_MS as GEMINI_TIMEOUT_MS
from app.ai.gemini import GeminiProvider
from app.ai.key_store import get_gemini_api_key
from app.ai.ollama import BASE_URL as OLLAMA_BASE_URL
from app.ai.ollama import OllamaProvider
from app.errors import FolioError
from app.security.permissions import SYSTEM_ACTOR

VALID_PROVIDERS = ("none", "gemini", "ollama")


class SuggestionProvider(Protocol):
    name: str

    def suggest(self, text: str, rule_suggestion: object) -> str | dict | None:
        """Return raw JSON text or a dict, or None to keep the rule suggestions."""
        ...


class NoneProvider:
    name = "none"

    def suggest(self, text: str, rule_suggestion: object = None) -> None:
        return None

    def test_connection(self) -> bool:
        return True


class UnavailableProvider:
    def __init__(self, name: str):
        self.name = name

    def suggest(self, text: str, rule_suggestion: object = None) -> None:
        raise FolioError(
            strings.t("error_ai_provider_not_ready"),
            retryable=False,
            detail=f"provider {self.name!r} is not known",
        )

    def test_connection(self) -> bool:
        raise FolioError(strings.t("error_ai_provider_not_ready"))


def create_provider(
    name: str | None,
    *,
    api_key: str | None = None,
    model: str | None = None,
    client: Any = None,
    base_url: str | None = None,
    timeout_ms: int = GEMINI_TIMEOUT_MS,
    timeout: float | None = None,
) -> SuggestionProvider:
    """Return the provider object for a setting name. This makes no network call."""
    cleaned = (name or "none").strip().lower()
    if cleaned in ("", "none"):
        return NoneProvider()
    if cleaned == "gemini":
        return GeminiProvider(
            api_key=api_key or "",
            model=model or "",
            client=client,
            timeout_ms=timeout_ms,
        )
    if cleaned == "ollama":
        kwargs: dict[str, Any] = {
            "model": model or "",
            "base_url": base_url or OLLAMA_BASE_URL,
            "client": client,
        }
        if timeout is not None:
            kwargs["timeout"] = timeout
        return OllamaProvider(**kwargs)
    return UnavailableProvider(cleaned)


def _setting(settings: Any, key: str, default: str = "") -> str:
    if settings is None:
        return default
    try:
        value = settings.get(SYSTEM_ACTOR, key)
    except Exception:  # noqa: BLE001
        return default
    return str(value if value is not None else default)


def provider_from_settings(
    settings: Any,
    *,
    keyring_module: Any = None,
    client: Any = None,
) -> SuggestionProvider:
    """Build the provider from app_settings and the keyring. Makes no network call."""
    name = (_setting(settings, "ai_provider", "none") or "none").strip().lower()
    if name in ("", "none"):
        return NoneProvider()
    if name == "gemini":
        return create_provider(
            "gemini",
            api_key=get_gemini_api_key(keyring_module=keyring_module),
            model=_setting(settings, "gemini_model", ""),
            client=client,
        )
    if name == "ollama":
        return create_provider(
            "ollama",
            model=_setting(settings, "ollama_model", ""),
            client=client,
        )
    return UnavailableProvider(name)
