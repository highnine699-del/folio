"""Gemini provider using the installed ``google-genai`` package.

The model name and the API key come from settings and the keyring. The key is
never put in a prompt, a log line, the database or a file. Every error is
mapped to a plain message.
"""

from __future__ import annotations

from typing import Any

from app import strings
from app.ai.prompting import build_provider_prompt
from app.errors import FolioError

TIMEOUT_MS = 30_000


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str = "",
        model: str = "",
        *,
        client: Any = None,
        timeout_ms: int = TIMEOUT_MS,
    ) -> None:
        self.api_key = str(api_key or "")
        self.model = str(model or "").strip()
        self._client_obj = client
        self.timeout_ms = int(timeout_ms)

    def _require_config(self) -> None:
        if not self.api_key:
            raise FolioError(strings.t("error_ai_gemini_key_missing"))
        if not self.model:
            raise FolioError(strings.t("error_ai_gemini_model_missing"))

    def _client(self) -> Any:
        if self._client_obj is None:
            from google import genai
            from google.genai import types

            self._client_obj = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(timeout=self.timeout_ms),
            )
        return self._client_obj

    def suggest(self, text: str, rule_suggestion: object = None) -> str:
        """Send one request and return the raw strict-JSON reply text."""
        self._require_config()
        prompt = build_provider_prompt(str(text or ""), rule_suggestion)
        try:
            from google.genai import types

            response = self._client().models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
        except FolioError:
            raise
        except Exception as exc:
            raise map_gemini_error(exc) from exc
        reply = getattr(response, "text", None)
        return "" if reply is None else str(reply)

    def test_connection(self) -> bool:
        """Make one small call to check the key and model."""
        self.suggest('Reply with {"ok": true}', {"task": "connection_test"})
        return True


def map_gemini_error(exc: Exception) -> FolioError:
    """Map a google-genai or network error to a plain FolioError."""
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", "") or "")
    message = str(getattr(exc, "message", "") or "")
    text = f"{status} {message}".upper()

    timeout_types: tuple[type[BaseException], ...] = (TimeoutError,)
    network_types: tuple[type[BaseException], ...] = (ConnectionError, OSError)
    api_error = False
    try:
        import httpx

        timeout_types = timeout_types + (httpx.TimeoutException,)
        network_types = network_types + (httpx.NetworkError, httpx.ConnectError)
    except ImportError:  # pragma: no cover - optional dependency
        pass
    try:
        from google.genai import errors as genai_errors

        api_error = isinstance(exc, genai_errors.APIError)
    except ImportError:  # pragma: no cover - optional dependency
        pass

    if isinstance(exc, timeout_types):
        return FolioError(strings.t("error_ai_timeout"), retryable=True)
    if code in (401, 403):
        return FolioError(strings.t("error_ai_bad_key"))
    if code == 400 and "API KEY" in text:
        return FolioError(strings.t("error_ai_bad_key"))
    if "API_KEY_INVALID" in text or "API KEY NOT VALID" in text:
        return FolioError(strings.t("error_ai_bad_key"))
    if code == 429 or "RESOURCE_EXHAUSTED" in text or "RATE LIMIT" in text:
        return FolioError(strings.t("error_ai_quota"), retryable=True)
    if api_error:
        if code in (408, 504):
            return FolioError(strings.t("error_ai_timeout"), retryable=True)
        return FolioError(strings.t("error_ai_service"), retryable=True)
    if isinstance(exc, network_types):
        return FolioError(strings.t("error_ai_no_internet"), retryable=True)
    return FolioError(strings.t("error_ai_service"), retryable=True)
