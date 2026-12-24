"""Supervisor settings for the AI helper (provider, model names, key test).

The Gemini API key is written to the keyring only. It is never returned by
these methods, never put in the database or a file, and never logged.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.ai import key_store
from app.ai.providers import provider_from_settings, provider_names
from app.errors import FolioError, ValidationError
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.audit_service import AuditService
from app.services.settings_service import SettingsService
from app.services.usage_service import (
    GEMINI_CALLS_FEATURE,
    usage_today,
    usage_total,
)


class AiSettingsService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: SettingsService | None = None,
        audit: AuditService | None = None,
        keyring_module: Any = None,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings or SettingsService(session_factory)
        self._audit = audit
        self._keyring_module = keyring_module

    def _get(self, key: str, default: str = "") -> str:
        try:
            return str(self._settings.get(SYSTEM_ACTOR, key) or default)
        except Exception:  # noqa: BLE001
            return default

    def _audit_safe(self, actor: ActorContext, action: str, target: str | None) -> None:
        if self._audit is None:
            return
        try:
            self._audit.record(actor, "admin", action, target)
        except Exception:  # noqa: BLE001
            return

    @authorize("read_settings")
    def status(self, actor: ActorContext, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Return AI settings and whether a key is saved. Never returns the key."""
        return {
            "provider": self._get("ai_provider", "none") or "none",
            "gemini_model": self._get("gemini_model", ""),
            "ollama_model": self._get("ollama_model", ""),
            "has_gemini_key": key_store.has_gemini_api_key(
                keyring_module=self._keyring_module
            ),
            "keyring_available": key_store.keyring_available(
                keyring_module=self._keyring_module
            ),
            "gemini_calls_today": usage_today(
                self._session_factory, GEMINI_CALLS_FEATURE
            ),
            "gemini_calls_total": usage_total(
                self._session_factory, GEMINI_CALLS_FEATURE
            ),
        }

    @authorize("manage_ai_settings")
    def save_settings(
        self,
        actor: ActorContext,
        provider: str | None = None,
        gemini_model: str | None = None,
        ollama_model: str | None = None,
        gemini_api_key: str | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Save the provider and model names. Save a new key only in the keyring."""
        if provider is None:
            provider = kwargs.get("provider", self._get("ai_provider", "none"))
        cleaned = str(provider or "none").strip().lower()
        if cleaned not in provider_names():
            raise ValidationError(strings.t("error_ai_provider_invalid"))
        if gemini_model is None:
            gemini_model = kwargs.get("gemini_model", self._get("gemini_model", ""))
        if ollama_model is None:
            ollama_model = kwargs.get("ollama_model", self._get("ollama_model", ""))
        if gemini_api_key is None:
            gemini_api_key = kwargs.get("gemini_api_key")
        new_key = str(gemini_api_key or "").strip()
        if new_key and not key_store.keyring_available(
            keyring_module=self._keyring_module
        ):
            raise ValidationError(strings.t("error_ai_keyring_unavailable"))

        self._settings.set(SYSTEM_ACTOR, "ai_provider", cleaned)
        self._settings.set(SYSTEM_ACTOR, "gemini_model", str(gemini_model or "").strip())
        self._settings.set(SYSTEM_ACTOR, "ollama_model", str(ollama_model or "").strip())
        if new_key:
            key_store.set_gemini_api_key(
                new_key, keyring_module=self._keyring_module
            )
            self._audit_safe(actor, "set_ai_api_key", "provider:gemini")
        self._audit_safe(actor, "save_ai_settings", f"provider:{cleaned}")
        return self.status(actor)

    @authorize("manage_ai_settings")
    def set_gemini_api_key(
        self, actor: ActorContext, api_key: str = "", *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Save a new Gemini API key in the keyring only."""
        if not api_key:
            api_key = kwargs.get("api_key", "")
        value = str(api_key or "").strip()
        if not value:
            raise ValidationError(strings.t("error_ai_key_required"))
        if not key_store.keyring_available(keyring_module=self._keyring_module):
            raise ValidationError(strings.t("error_ai_keyring_unavailable"))
        key_store.set_gemini_api_key(value, keyring_module=self._keyring_module)
        self._audit_safe(actor, "set_ai_api_key", "provider:gemini")
        return self.status(actor)

    @authorize("manage_ai_settings")
    def clear_gemini_api_key(
        self, actor: ActorContext, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Remove the saved Gemini API key from the keyring."""
        key_store.delete_gemini_api_key(keyring_module=self._keyring_module)
        self._audit_safe(actor, "clear_ai_api_key", "provider:gemini")
        return self.status(actor)

    @authorize("manage_ai_settings")
    def test_connection(
        self, actor: ActorContext, provider: str | None = None, *args: Any, **kwargs: Any
    ) -> dict[str, Any]:
        """Test the saved provider settings. Returns a plain message."""
        name = str(provider or self._get("ai_provider", "none") or "none").strip().lower()
        if name == "none" or name not in provider_names():
            return {"ok": False, "message": strings.t("error_ai_provider_invalid")}
        provider_obj = provider_from_settings(
            self._settings,
            keyring_module=self._keyring_module,
            session_factory=self._session_factory,
        )
        try:
            provider_obj.test_connection()
        except FolioError as exc:
            return {"ok": False, "message": exc.message}
        except Exception:  # noqa: BLE001
            return {"ok": False, "message": strings.t("error_ai_service")}
        return {"ok": True, "message": strings.t("settings_test_ok")}
