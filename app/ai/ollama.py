"""Local Ollama provider over HTTP with ``httpx``.

The provider talks to http://localhost:11434. The model name comes from
settings. No key is needed. Errors map to plain messages for Ollama not
running, a missing model, rate limit and timeout.
"""

from __future__ import annotations

from typing import Any

from app import strings
from app.ai.prompting import build_provider_prompt
from app.errors import FolioError

BASE_URL = "http://localhost:11434"
TIMEOUT_SECONDS = 30.0


class OllamaProvider:
    name = "ollama"

    def __init__(
        self,
        model: str = "",
        *,
        base_url: str = BASE_URL,
        client: Any = None,
        timeout: float = TIMEOUT_SECONDS,
        api_key: str = "",
    ) -> None:
        self.model = str(model or "").strip()
        self.base_url = str(base_url or BASE_URL).rstrip("/")
        self._client_obj = client
        self.timeout = float(timeout)
        # No key is needed. The argument keeps the provider interface uniform.
        self.api_key = ""

    def _require_config(self) -> None:
        if not self.model:
            raise FolioError(strings.t("error_ai_ollama_model_missing"))

    def _client(self) -> Any:
        if self._client_obj is None:
            import httpx

            self._client_obj = httpx.Client(
                base_url=self.base_url, timeout=self.timeout
            )
        return self._client_obj

    def suggest(self, text: str, rule_suggestion: object = None) -> str:
        """Send one request to /api/generate and return the JSON reply text."""
        self._require_config()
        prompt = build_provider_prompt(str(text or ""), rule_suggestion)
        try:
            response = self._client().post(
                "/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "format": "json",
                },
            )
        except Exception as exc:
            raise map_ollama_error(exc) from exc
        if response.status_code >= 400:
            raise map_ollama_status(response)
        try:
            data = response.json()
        except Exception as exc:
            raise FolioError(strings.t("error_ai_service"), retryable=True) from exc
        if not isinstance(data, dict):
            raise FolioError(strings.t("error_ai_service"), retryable=True)
        reply = data.get("response")
        return "" if reply is None else str(reply)

    def test_connection(self) -> bool:
        """Check that Ollama is running and the model is installed."""
        self._require_config()
        try:
            response = self._client().get("/api/tags")
        except Exception as exc:
            raise map_ollama_error(exc) from exc
        if response.status_code >= 400:
            raise map_ollama_status(response)
        try:
            data = response.json()
        except Exception as exc:
            raise FolioError(strings.t("error_ai_service"), retryable=True) from exc
        models = data.get("models") if isinstance(data, dict) else None
        names: list[str] = []
        if isinstance(models, list):
            for item in models:
                if isinstance(item, dict):
                    name = item.get("name") or item.get("model")
                    if name:
                        names.append(str(name))
        wanted = self.model
        found = any(
            name == wanted
            or name == f"{wanted}:latest"
            or name.split(":")[0] == wanted
            for name in names
        )
        if not found:
            raise FolioError(strings.t("error_ai_ollama_no_model"))
        return True


def map_ollama_error(exc: Exception) -> FolioError:
    try:
        import httpx

        if isinstance(exc, httpx.TimeoutException):
            return FolioError(strings.t("error_ai_timeout"), retryable=True)
        if isinstance(exc, (httpx.ConnectError, httpx.NetworkError, httpx.TransportError)):
            return FolioError(strings.t("error_ai_ollama_not_running"), retryable=True)
    except ImportError:  # pragma: no cover - optional dependency
        pass
    if isinstance(exc, TimeoutError):
        return FolioError(strings.t("error_ai_timeout"), retryable=True)
    if isinstance(exc, (ConnectionError, OSError)):
        return FolioError(strings.t("error_ai_ollama_not_running"), retryable=True)
    return FolioError(strings.t("error_ai_service"), retryable=True)


def map_ollama_status(response: Any) -> FolioError:
    status = int(getattr(response, "status_code", 0) or 0)
    if status == 429:
        return FolioError(strings.t("error_ai_quota"), retryable=True)
    if status == 404:
        return FolioError(strings.t("error_ai_ollama_no_model"))
    if status == 408 or status == 504:
        return FolioError(strings.t("error_ai_timeout"), retryable=True)
    body = ""
    try:
        body = str(response.text or "").lower()
    except Exception:  # noqa: BLE001
        body = ""
    if "not found" in body and "model" in body:
        return FolioError(strings.t("error_ai_ollama_no_model"))
    return FolioError(strings.t("error_ai_service"), retryable=True)
