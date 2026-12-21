"""AI suggestion provider interface.

Phase 3 builds the interface and the strict JSON check. With provider "none"
(the default) only the rule suggestions are used. Gemini and Ollama providers
come later; asking for them now gives the plain not-ready message and the
rules are used instead.
"""

from __future__ import annotations

from typing import Protocol

from app import strings
from app.errors import FolioError


class SuggestionProvider(Protocol):
    name: str

    def suggest(self, text: str, rule_suggestion: object) -> str | dict | None:
        """Return raw JSON text or a dict, or None to keep the rule suggestions."""
        ...


class NoneProvider:
    name = "none"

    def suggest(self, text: str, rule_suggestion: object) -> None:
        return None


class UnavailableProvider:
    def __init__(self, name: str):
        self.name = name

    def suggest(self, text: str, rule_suggestion: object) -> None:
        raise FolioError(
            strings.t("error_ai_provider_not_ready"),
            retryable=False,
            detail=f"provider {self.name!r} is not built yet",
        )


def create_provider(name: str | None) -> SuggestionProvider:
    """Return the provider for the ai_provider setting."""
    cleaned = (name or "none").strip().lower()
    if cleaned in ("", "none"):
        return NoneProvider()
    return UnavailableProvider(cleaned)
