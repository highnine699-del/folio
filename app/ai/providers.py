"""AI provider interface, registry and factory.

Providers are looked up in one registry, so a later paid provider can be
added with ``register_provider`` without changing services. The built-in
free providers are ``none`` (no AI, pages only), ``gemini`` (google-genai
free tier) and ``ollama`` (httpx to localhost:11434). The provider name,
model names and the Gemini API key are settings and keyring values.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from app import strings
from app.ai.gemini import RETRY_DELAY_SECONDS as GEMINI_RETRY_DELAY
from app.ai.gemini import TIMEOUT_MS as GEMINI_TIMEOUT_MS
from app.ai.gemini import GeminiProvider
from app.ai.key_store import get_gemini_api_key
from app.ai.ollama import BASE_URL as OLLAMA_BASE_URL
from app.ai.ollama import OllamaProvider
from app.errors import FolioError
from app.security.permissions import SYSTEM_ACTOR
from app.services.usage_service import GEMINI_CALLS_FEATURE, record_usage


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


ProviderBuilder = Callable[[dict[str, Any]], SuggestionProvider]

# One registry for all providers. Adding a paid provider later is one
# register_provider call (in its own module); services never change.
PROVIDER_REGISTRY: dict[str, ProviderBuilder] = {}


def register_provider(name: str, builder: ProviderBuilder) -> None:
    """Add a provider builder to the registry."""
    cleaned = str(name or "").strip().lower()
    if not cleaned:
        raise ValueError("provider name must not be empty")
    PROVIDER_REGISTRY[cleaned] = builder


def provider_names() -> tuple[str, ...]:
    return tuple(PROVIDER_REGISTRY)


def _build_none(context: dict[str, Any]) -> SuggestionProvider:
    return NoneProvider()


def _build_gemini(context: dict[str, Any]) -> SuggestionProvider:
    api_key = context.get("api_key")
    if api_key is None:
        api_key = get_gemini_api_key(keyring_module=context.get("keyring_module"))
    model = context.get("model")
    if model is None and context.get("get") is not None:
        model = context["get"]("gemini_model", "")
    usage_sink = context.get("usage_sink")
    if usage_sink is None and context.get("session_factory") is not None:
        session_factory = context["session_factory"]
        usage_sink = lambda: record_usage(session_factory, GEMINI_CALLS_FEATURE)
    retry_delay = context.get("retry_delay")
    if retry_delay is None:
        retry_delay = GEMINI_RETRY_DELAY
    return GeminiProvider(
        api_key=api_key or "",
        model=model or "",
        client=context.get("client"),
        timeout_ms=context.get("timeout_ms", GEMINI_TIMEOUT_MS),
        usage_sink=usage_sink,
        sleep=context.get("sleep"),
        retry_delay=float(retry_delay),
    )


def _build_ollama(context: dict[str, Any]) -> SuggestionProvider:
    model = context.get("model")
    if model is None and context.get("get") is not None:
        model = context["get"]("ollama_model", "")
    kwargs: dict[str, Any] = {
        "model": model or "",
        "base_url": context.get("base_url") or OLLAMA_BASE_URL,
        "client": context.get("client"),
    }
    if context.get("timeout") is not None:
        kwargs["timeout"] = context["timeout"]
    return OllamaProvider(**kwargs)


register_provider("none", _build_none)
register_provider("gemini", _build_gemini)
register_provider("ollama", _build_ollama)


def create_provider(
    name: str | None,
    *,
    api_key: str | None = None,
    model: str | None = None,
    client: Any = None,
    base_url: str | None = None,
    timeout_ms: int = GEMINI_TIMEOUT_MS,
    timeout: float | None = None,
    session_factory: Any = None,
    keyring_module: Any = None,
    usage_sink: Any = None,
    sleep: Any = None,
    retry_delay: float | None = None,
) -> SuggestionProvider:
    """Return the provider object for a setting name. This makes no network call."""
    cleaned = (name or "none").strip().lower()
    if cleaned == "":
        cleaned = "none"
    builder = PROVIDER_REGISTRY.get(cleaned)
    if builder is None:
        return UnavailableProvider(cleaned)
    context: dict[str, Any] = {
        "api_key": api_key,
        "model": model,
        "client": client,
        "base_url": base_url,
        "timeout_ms": timeout_ms,
        "timeout": timeout,
        "session_factory": session_factory,
        "keyring_module": keyring_module,
        "usage_sink": usage_sink,
        "sleep": sleep,
        "retry_delay": retry_delay,
    }
    return builder(context)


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
    session_factory: Any = None,
    sleep: Any = None,
    retry_delay: float | None = None,
) -> SuggestionProvider:
    """Build the provider from app_settings and the keyring. Makes no network call."""
    name = (_setting(settings, "ai_provider", "none") or "none").strip().lower()
    if name == "":
        name = "none"
    builder = PROVIDER_REGISTRY.get(name)
    if builder is None:
        return UnavailableProvider(name)
    context: dict[str, Any] = {
        "settings": settings,
        "get": lambda key, default="": _setting(settings, key, default),
        "keyring_module": keyring_module,
        "client": client,
        "session_factory": session_factory,
        "sleep": sleep,
        "retry_delay": retry_delay,
    }
    return builder(context)


# The valid setting values are the registry keys.
VALID_PROVIDERS: tuple[str, ...] = provider_names()
