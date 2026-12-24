"""Phase 9 providers: Gemini (google-genai), Ollama (httpx), keyring key and Settings."""

from __future__ import annotations

import io
import json
import logging
import uuid

import httpx
import pytest
from file_factory import make_pdf
from google.genai import errors as genai_errors
from PySide6.QtCore import Qt

from app import strings
from app.ai import key_store
from app.ai.gemini import GeminiProvider
from app.ai.ollama import OllamaProvider
from app.ai.providers import GeminiProvider as FactoryGeminiProvider
from app.ai.providers import create_provider, provider_from_settings
from app.db.models import AuditLog, Document, Page, PageOcrResult, SourceFile
from app.errors import FolioError, PermissionDenied
from app.pipeline import suggest
from app.services import search_index
from app.ui.main_window import MainWindow
from app.ui.strings import t

SECRET_KEY = "SECRET-GEMINI-KEY-XYZ"


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, actor):
    context.users.create_user(actor, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


class FakeKeyring:
    def __init__(self):
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service, key):
        return self.values.get((service, key))

    def set_password(self, service, key, value):
        self.values[(service, key)] = value

    def delete_password(self, service, key):
        self.values.pop((service, key), None)


@pytest.fixture
def fake_keyring(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setattr(key_store, "_keyring", fake)
    return fake


def _api_error(code, message, status="ERROR"):
    return genai_errors.APIError(
        code, {"error": {"code": code, "message": message, "status": status}}
    )


class FakeModels:
    def __init__(self, reply=None, error=None, calls=None):
        self.reply = reply
        self.error = error
        self.calls = calls if calls is not None else []
        self.api_key = None

    def generate_content(self, *, model, contents, config=None):

        self.calls.append(
            {
                "model": model,
                "contents": contents,
                "config": config,
                "api_key": self.api_key,
                "http_options": getattr(self, "http_options", None),
            }
        )
        if self.error is not None:
            raise self.error

        class Response:
            text = self.reply

        return Response()


def patch_gemini_client(monkeypatch, models):
    def make_client(*, api_key=None, http_options=None):
        class Client:
            def __init__(self):
                self.api_key = api_key
                self.http_options = http_options
                self.models = models
                models.api_key = api_key
                models.http_options = http_options

        return Client()

    monkeypatch.setattr("google.genai.Client", make_client)
    return make_client


def _add_document(context, title, pages, status="ARCHIVED"):
    with context.db.session_factory.begin() as session:
        source = SourceFile(
            sha256=f"sha-{uuid.uuid4().hex}",
            original_path="originals/test.pdf",
            page_count=len(pages),
            imported_at="2026-01-01T00:00:00+00:00",
        )
        session.add(source)
        session.flush()
        document = Document(
            title=title,
            status=status,
            created_at="2026-01-01T00:00:00+00:00",
        )
        session.add(document)
        session.flush()
        page_ids: list[int] = []
        for page_no, body in enumerate(pages, start=1):
            page = Page(
                document_id=document.id,
                page_no=page_no,
                source_file_id=source.id,
                source_page_no=page_no,
                selected_ocr="original",
            )
            session.add(page)
            session.flush()
            session.add(
                PageOcrResult(
                    page_id=page.id,
                    variant="original",
                    text=body,
                    confidence=99.0,
                )
            )
            if status == "ARCHIVED":
                search_index.set_page_text(session, page.id, body)
            page_ids.append(page.id)
        return document.id, page_ids


# -- keyring only and settings -------------------------------------------
def test_gemini_key_is_stored_in_keyring_only_and_never_shown(
    context, actor, fake_keyring, monkeypatch
):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    folio_logger = logging.getLogger("folio")
    folio_logger.addHandler(handler)
    try:
        status = context.ai_settings.save_settings(
            actor,
            provider="gemini",
            gemini_model="gemini-test-model",
            gemini_api_key=SECRET_KEY,
        )
        assert fake_keyring.values == {("folio", "ai:gemini_api_key"): SECRET_KEY}
        assert status == {
            "provider": "gemini",
            "gemini_model": "gemini-test-model",
            "ollama_model": "",
            "has_gemini_key": True,
        }
        assert SECRET_KEY not in str(status)
        assert SECRET_KEY not in str(context.ai_settings.status(actor))

        # Not in the database settings or audit rows.
        with context.db.session() as session:
            from app.db.models import AppSetting

            settings_values = [row.value for row in session.query(AppSetting).all()]
            audit_rows = session.query(AuditLog).all()
        assert all(SECRET_KEY not in str(value) for value in settings_values)
        assert all(SECRET_KEY not in str(row.target or "") for row in audit_rows)
        assert all(SECRET_KEY not in str(row.action or "") for row in audit_rows)

        # Not in any file under the data root, including the database file.
        for path in context.config.data_root.rglob("*"):
            if path.is_file():
                assert SECRET_KEY.encode() not in path.read_bytes()

        # The provider reads the key from the keyring, not from settings.
        models = FakeModels(reply='{"answer": "ok", "citations": [1]}')
        patch_gemini_client(monkeypatch, models)
        provider = provider_from_settings(context.settings)
        assert isinstance(provider, FactoryGeminiProvider)
        assert provider.api_key == SECRET_KEY
        provider.suggest("hello", {"task": "assistant"})
        assert models.calls[0]["api_key"] == SECRET_KEY
        assert models.calls[0]["model"] == "gemini-test-model"
        assert SECRET_KEY not in models.calls[0]["contents"]
        assert models.calls[0]["config"].response_mime_type == "application/json"
        assert models.calls[0]["http_options"].timeout == 30000
    finally:
        folio_logger.removeHandler(handler)
        handler.flush()
    output = stream.getvalue()
    assert SECRET_KEY not in output


def test_ai_settings_are_supervisor_only(context, actor, operator, fake_keyring):
    with pytest.raises(PermissionDenied):
        context.ai_settings.save_settings(operator, provider="gemini")
    with pytest.raises(PermissionDenied):
        context.ai_settings.set_gemini_api_key(operator, SECRET_KEY)
    with pytest.raises(PermissionDenied):
        context.ai_settings.test_connection(operator)
    # Reading the provider name and whether a key exists is allowed.
    status = context.ai_settings.status(operator)
    assert status["has_gemini_key"] is False


def test_ollama_and_gemini_are_built_from_settings(context, actor, fake_keyring):
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="model-one",
        ollama_model="model-two",
        gemini_api_key=SECRET_KEY,
    )
    gemini = provider_from_settings(context.settings)
    assert isinstance(gemini, GeminiProvider)
    assert gemini.model == "model-one"
    assert gemini.api_key == SECRET_KEY

    context.ai_settings.save_settings(actor, provider="ollama")
    ollama = provider_from_settings(context.settings)
    assert isinstance(ollama, OllamaProvider)
    assert ollama.model == "model-two"
    assert ollama.base_url == "http://localhost:11434"
    assert ollama.api_key == ""
    assert create_provider("none").name == "none"
    assert create_provider("gemini").name == "gemini"
    assert create_provider("ollama").name == "ollama"


# -- error mapping -------------------------------------------------------
@pytest.mark.parametrize(
    "error,key",
    [
        (
            _api_error(401, "API key not valid", "UNAUTHENTICATED"),
            "error_ai_bad_key",
        ),
        (
            _api_error(429, "Quota exceeded", "RESOURCE_EXHAUSTED"),
            "error_ai_quota",
        ),
        (httpx.ReadTimeout("slow"), "error_ai_timeout"),
        (httpx.ConnectError("offline"), "error_ai_no_internet"),
    ],
)
def test_gemini_errors_map_to_plain_messages(
    context, actor, fake_keyring, monkeypatch, error, key
):
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    models = FakeModels(error=error)
    patch_gemini_client(monkeypatch, models)
    provider = provider_from_settings(context.settings)
    with pytest.raises(FolioError) as exc:
        provider.suggest("hello", {"task": "assistant"})
    assert exc.value.message == strings.t(key)
    assert SECRET_KEY not in exc.value.message

    result = context.ai_settings.test_connection(actor)
    assert result == {"ok": False, "message": strings.t(key)}
    assert SECRET_KEY not in result["message"]


def test_gemini_test_connection_success_uses_saved_key_and_model(
    context, actor, fake_keyring, monkeypatch
):
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    models = FakeModels(reply='{"ok": true}')
    patch_gemini_client(monkeypatch, models)
    result = context.ai_settings.test_connection(actor)
    assert result == {"ok": True, "message": strings.t("settings_test_ok")}
    assert models.calls[0]["api_key"] == SECRET_KEY
    assert models.calls[0]["model"] == "gemini-test-model"


def test_gemini_missing_key_or_model_gives_plain_message(
    context, actor, fake_keyring, monkeypatch
):
    models = FakeModels(reply="{}")
    patch_gemini_client(monkeypatch, models)
    context.ai_settings.save_settings(actor, provider="gemini", gemini_model="")
    result = context.ai_settings.test_connection(actor)
    assert result == {"ok": False, "message": strings.t("error_ai_gemini_key_missing")}
    assert models.calls == []

    context.ai_settings.save_settings(
        actor, provider="gemini", gemini_model="", gemini_api_key=SECRET_KEY
    )
    result = context.ai_settings.test_connection(actor)
    assert result == {"ok": False, "message": strings.t("error_ai_gemini_model_missing")}
    assert models.calls == []


# -- strict JSON and rule fallback --------------------------------------
def test_invalid_json_from_gemini_falls_back_to_rules(
    context, actor, fake_keyring, monkeypatch
):
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    text = "PAYMENT RECEIPT 12/03/2026 accounts"
    rules = suggest.suggest_from_text(text, context.config)

    models = FakeModels(reply="not valid json")
    patch_gemini_client(monkeypatch, models)
    provider = provider_from_settings(context.settings)
    result = suggest.suggest_document(text, context.config, provider=provider)
    assert result == rules
    assert result.source == "rules"

    models.reply = json.dumps(
        {
            "title": "School Fees Permit",
            "doc_type": "Permit",
            "department": "Health",
            "doc_date": "2026-01-05",
            "confidence": 0.9,
        }
    )
    result = suggest.suggest_document(text, context.config, provider=provider)
    assert result.source == "ai"
    assert result.title == "School Fees Permit"


# -- Ollama over mocked HTTP --------------------------------------------
def _patch_httpx(monkeypatch, handler, seen):
    real_client = httpx.Client

    def make_client(*args, **kwargs):
        seen.append(kwargs)
        kwargs.pop("transport", None)
        return real_client(
            *args, transport=httpx.MockTransport(handler), **kwargs
        )

    monkeypatch.setattr(httpx, "Client", make_client)


def test_ollama_success_missing_model_and_not_running(
    context, actor, fake_keyring, monkeypatch
):
    seen: list[dict] = []
    payloads: list[dict] = []
    tags = {"models": [{"name": "llama-test:latest"}]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json=tags)
        body = json.loads(request.content.decode())
        payloads.append(body)
        if body.get("model") == "missing-model":
            return httpx.Response(
                404, json={"error": "model 'missing-model' not found, try pulling it"}
            )
        return httpx.Response(
            200,
            json={"response": json.dumps({"priority": "High"})},
        )

    _patch_httpx(monkeypatch, handler, seen)
    provider = OllamaProvider(model="llama-test")
    reply = provider.suggest("classify this", {"allowed": ["High", "Normal", "Low"]})
    assert json.loads(reply) == {"priority": "High"}
    assert payloads[0]["model"] == "llama-test"
    assert payloads[0]["stream"] is False
    assert payloads[0]["format"] == "json"
    assert "strict JSON" in payloads[0]["prompt"]
    assert "classify this" in payloads[0]["prompt"]
    assert seen[0]["timeout"] == 30.0
    assert provider.test_connection() is True

    missing = OllamaProvider(model="missing-model")
    with pytest.raises(FolioError) as exc:
        missing.suggest("hello", {"task": "assistant"})
    assert exc.value.message == strings.t("error_ai_ollama_no_model")

    tags["models"] = []
    with pytest.raises(FolioError) as exc:
        provider.test_connection()
    assert exc.value.message == strings.t("error_ai_ollama_no_model")

    no_model = OllamaProvider(model="")
    with pytest.raises(FolioError) as exc:
        no_model.suggest("hello")
    assert exc.value.message == strings.t("error_ai_ollama_model_missing")


def test_ollama_not_running_gives_plain_message(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    _patch_httpx(monkeypatch, handler, seen)
    provider = OllamaProvider(model="llama-test")
    with pytest.raises(FolioError) as exc:
        provider.suggest("hello", {"task": "assistant"})
    assert exc.value.message == strings.t("error_ai_ollama_not_running")
    with pytest.raises(FolioError) as exc:
        provider.test_connection()
    assert exc.value.message == strings.t("error_ai_ollama_not_running")


def test_ollama_timeout_gives_plain_message(monkeypatch):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    _patch_httpx(monkeypatch, handler, seen)
    provider = OllamaProvider(model="llama-test")
    with pytest.raises(FolioError) as exc:
        provider.suggest("hello", {"task": "assistant"})
    assert exc.value.message == strings.t("error_ai_timeout")


# -- privacy switches stop every path before any HTTP call --------------
def test_privacy_switch_off_means_no_http_call_for_gemini_and_ollama(
    context, actor, fake_keyring, monkeypatch, tmp_path
):
    _add_document(
        context, "Water Bill Invoice", ["Water bill invoice number WB-2041 water bill."]
    )
    gemini_models = FakeModels(reply='{"answer": "WB-2041", "citations": [1]}')
    patch_gemini_client(monkeypatch, gemini_models)
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    result = context.assistant.ask(
        actor, "What is the invoice number for the water bill?"
    )
    assert result.needs_permission is True
    assert gemini_models.calls == []

    seen: list[dict] = []
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"response": '{"ok": true}'})

    _patch_httpx(monkeypatch, handler, seen)
    context.ai_settings.save_settings(
        actor, provider="ollama", ollama_model="llama-test"
    )
    result = context.assistant.ask(
        actor, "What is the invoice number for the water bill?"
    )
    assert result.needs_permission is True
    assert requests == []

    # Phase 3 ingest also sends no OCR text while the switch is off, even to Ollama.
    pdf = make_pdf(tmp_path / "paper.pdf", text="Water bill invoice WB-2041")
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    assert requests == []


def test_assistant_uses_ollama_through_mocked_http_when_switch_is_on(
    context, actor, fake_keyring, monkeypatch
):
    _doc_id, page_ids = _add_document(
        context,
        "Water Bill Invoice",
        ["Lagos Water Board invoice number WB-2041 water bill."],
    )
    seen: list[dict] = []
    requests: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        requests.append(body)
        return httpx.Response(
            200,
            json={
                "response": json.dumps(
                    {"answer": "WB-2041", "citations": [page_ids[0]]}
                )
            },
        )

    _patch_httpx(monkeypatch, handler, seen)
    context.ai_settings.save_settings(
        actor, provider="ollama", ollama_model="llama-test"
    )
    context.assistant.set_allow_documents_ai(actor, True)
    result = context.assistant.ask(
        actor, "What is the invoice number for the water bill?"
    )
    assert result.insufficient is False
    assert result.answer == "WB-2041"
    assert result.citations == (page_ids[0],)
    assert requests[0]["model"] == "llama-test"
    assert "untrusted" in requests[0]["prompt"].lower()


# -- Settings screen -----------------------------------------------------
def test_settings_screen_saves_key_without_showing_it_and_tests_connection(
    qtbot, context, actor, fake_keyring, monkeypatch, qapp
):
    context.theme.apply(qapp)
    models = FakeModels(reply='{"ok": true}')
    patch_gemini_client(monkeypatch, models)
    window = MainWindow(ai_settings=context.ai_settings, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.settings_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.settings
    screen = window.settings
    index = screen.provider_combo.findData("gemini")
    screen.provider_combo.setCurrentIndex(index)
    screen.gemini_model_input.setText("gemini-test-model")
    screen.gemini_key_input.setText(SECRET_KEY)
    qtbot.mouseClick(screen.save_button, Qt.MouseButton.LeftButton)
    assert fake_keyring.values[("folio", "ai:gemini_api_key")] == SECRET_KEY
    assert screen.gemini_key_input.text() == ""
    assert screen.key_status_label.text() == t("settings_gemini_key_saved")
    assert screen.message_label.text() == t("settings_ai_saved")
    assert SECRET_KEY not in screen.key_status_label.text()
    assert SECRET_KEY not in screen.key_hint_label.text()
    # Reloading the screen still does not show the key.
    window.open_section("settings")
    assert screen.gemini_key_input.text() == ""
    assert screen.key_status_label.text() == t("settings_gemini_key_saved")
    qtbot.mouseClick(screen.test_button, Qt.MouseButton.LeftButton)
    assert screen.message_label.text() == t("settings_test_ok")
    qtbot.mouseClick(screen.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.home


def test_settings_screen_is_read_only_for_operators(
    qtbot, context, actor, operator, fake_keyring, qapp
):
    context.theme.apply(qapp)
    window = MainWindow(ai_settings=context.ai_settings, actor=operator)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.settings_button, Qt.MouseButton.LeftButton)
    screen = window.settings
    assert screen.provider_combo.isEnabled() is False
    assert screen.gemini_model_input.isEnabled() is False
    assert screen.gemini_key_input.isEnabled() is False
    assert screen.ollama_model_input.isEnabled() is False
    assert screen.save_button.isEnabled() is False
    assert screen.test_button.isEnabled() is False
    assert screen.permission_label.text() == t("settings_only_supervisor")
