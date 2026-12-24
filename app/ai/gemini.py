"""Gemini provider using the installed ``google-genai`` package (free tier).

The model name and the API key come from settings and the keyring. The key is
never put in a prompt, a log line, the database or a file. Every error is
mapped to a plain message. On a rate limit the provider waits and retries
once. Each API call is counted in the local usage_ledger with no hard limit.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from app import strings
from app.ai.prompting import build_provider_prompt
from app.errors import FolioError

TIMEOUT_MS = 30_000
RETRY_DELAY_SECONDS = 2.0


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str = "",
        model: str = "",
        *,
        client: Any = None,
        timeout_ms: int = TIMEOUT_MS,
        usage_sink: Callable[[], None] | None = None,
        sleep: Callable[[float], None] | None = None,
        retry_delay: float = RETRY_DELAY_SECONDS,
    ) -> None:
        self.api_key = str(api_key or "")
        self.model = str(model or "").strip()
        self._client_obj = client
        self.timeout_ms = int(timeout_ms)
        self._usage_sink = usage_sink
        self._sleep = sleep
        self.retry_delay = float(retry_delay)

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

    def _record_call(self) -> None:
        if self._usage_sink is None:
            return
        try:
            self._usage_sink()
        except Exception:  # noqa: BLE001
            return

    def _wait(self, seconds: float) -> None:
        if self._sleep is not None:
            self._sleep(seconds)
        else:
            time.sleep(seconds)

    def _one_call(self, prompt: str) -> str:
        from google.genai import types

        self._record_call()
        response = self._client().models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        reply = getattr(response, "text", None)
        return "" if reply is None else str(reply)

    def suggest(self, text: str, rule_suggestion: object = None) -> str:
        """Send one request and return the raw strict-JSON reply text.

        On a 429 (quota or rate limit) it waits and retries once.
        """
        self._require_config()
        prompt = build_provider_prompt(str(text or ""), rule_suggestion)
        try:
            return self._one_call(prompt)
        except FolioError:
            raise
        except Exception as exc:
            error = map_gemini_error(exc)
            if error.message != strings.t("error_ai_quota"):
                raise error from exc
        self._wait(self.retry_delay)
        try:
            return self._one_call(prompt)
        except FolioError:
            raise
        except Exception as exc:
            raise map_gemini_error(exc) from exc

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
    if code == 404 or status == "NOT_FOUND":
        return FolioError(strings.t("error_ai_gemini_model_not_found"))
    if api_error:
        if code in (408, 504):
            return FolioError(strings.t("error_ai_timeout"), retryable=True)
        return FolioError(strings.t("error_ai_service"), retryable=True)
    if isinstance(exc, network_types):
        return FolioError(strings.t("error_ai_no_internet"), retryable=True)
    return FolioError(strings.t("error_ai_service"), retryable=True)
