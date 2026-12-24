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
from app.config import DEFAULT_SETTINGS
from app.db.models import AuditLog, Document, Page, PageOcrResult, SourceFile
from app.errors import FolioError, PermissionDenied
from app.pipeline import suggest
from app.security.permissions import SYSTEM_ACTOR
from app.services import search_index
from app.services.assistant_retrieval import highlight_snippet
from app.ui.main_window import MainWindow
from app.ui.strings import t

SECRET_KEY = "SECRET-GEMINI-KEY-XYZ"


@pytest.fixture(autouse=True)
def fast_retry(monkeypatch):
    monkeypatch.setattr("app.ai.providers.GEMINI_RETRY_DELAY", 0.01)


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
    def __init__(self, reply=None, error=None, calls=None, errors=None):
        self.reply = reply
        self.error = error
        self.errors = list(errors or [])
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
        if self.errors:
            raise self.errors.pop(0)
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
            "keyring_available": True,
            "gemini_calls_today": 0,
            "gemini_calls_total": 0,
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
        provider = provider_from_settings(
            context.settings, session_factory=context.db.session_factory
        )
        assert isinstance(provider, FactoryGeminiProvider)
        assert provider.api_key == SECRET_KEY
        provider.suggest("hello", {"task": "assistant"})
        assert models.calls[0]["api_key"] == SECRET_KEY
        assert models.calls[0]["model"] == "gemini-test-model"
        assert SECRET_KEY not in models.calls[0]["contents"]
        assert models.calls[0]["config"].response_mime_type == "application/json"
        assert models.calls[0]["http_options"].timeout == 30000
        # One local usage row was written for the Gemini call.
        usage = context.ai_settings.status(actor)
        assert usage["gemini_calls_today"] == 1
        assert usage["gemini_calls_total"] == 1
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


def test_gemini_429_retries_once_then_assistant_falls_back_to_pages(
    context, actor, fake_keyring, monkeypatch
):
    _doc_id, page_ids = _add_document(
        context,
        "Water Bill Invoice",
        ["Lagos Water Board invoice number WB-2041 water bill."],
    )
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    context.assistant.set_allow_documents_ai(actor, True)
    models = FakeModels(
        errors=[
            _api_error(429, "Quota exceeded", "RESOURCE_EXHAUSTED"),
            _api_error(429, "Quota exceeded", "RESOURCE_EXHAUSTED"),
        ]
    )
    patch_gemini_client(monkeypatch, models)
    # Call the service path with a mocked HTTP client: two attempts happen.
    result = context.assistant.ask(
        actor, "What is the invoice number for the water bill?"
    )
    assert len(models.calls) == 2  # first call, wait, one retry
    assert result.no_ai is True
    assert result.insufficient is False
    assert result.answer == strings.t("assistant_rate_limit_fallback")
    assert len(result.sources) == 1
    assert result.sources[0].page_id == page_ids[0]
    assert "<mark>" in result.sources[0].snippet
    # Both Gemini HTTP attempts are counted locally; there is no hard limit.
    status = context.ai_settings.status(actor)
    assert status["gemini_calls_today"] == 2
    assert status["gemini_calls_total"] == 2


def test_gemini_429_retry_succeeds_on_second_call(fake_keyring):
    sleeps: list[float] = []
    models = FakeModels(
        reply='{"priority": "Low"}',
        errors=[_api_error(429, "Quota exceeded", "RESOURCE_EXHAUSTED")],
    )
    usage_calls: list[int] = []
    provider = GeminiProvider(
        api_key=SECRET_KEY,
        model="gemini-test-model",
        client=type(
            "Client",
            (),
            {"models": models},
        )(),
        sleep=sleeps.append,
        retry_delay=2.0,
        usage_sink=lambda: usage_calls.append(1),
    )
    reply = provider.suggest("classify", {"allowed": ["High", "Normal", "Low"]})
    assert reply == '{"priority": "Low"}'
    assert len(models.calls) == 2
    assert sleeps == [2.0]
    assert len(usage_calls) == 2


def test_provider_registry_allows_a_later_provider_without_service_changes(
    context, actor, monkeypatch
):
    class FakePaidProvider:
        name = "paid_fake"

        def suggest(self, text, rule_suggestion=None):
            return None

        def test_connection(self):
            return True

    monkeypatch.setitem(
        __import__("app.ai.providers", fromlist=["PROVIDER_REGISTRY"]).PROVIDER_REGISTRY,
        "paid_fake",
        lambda _context: FakePaidProvider(),
    )
    context.ai_settings.save_settings(actor, provider="paid_fake")
    provider = provider_from_settings(context.settings)
    assert provider.name == "paid_fake"
    assert context.ai_settings.test_connection(actor)["ok"] is True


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


def test_invalid_json_from_gemini_assistant_reply_falls_back_safely(
    context, actor, fake_keyring, monkeypatch
):
    _add_document(
        context,
        "Water Bill Invoice",
        ["Lagos Water Board invoice number WB-2041 water bill."],
    )
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    context.assistant.set_allow_documents_ai(actor, True)
    models = FakeModels(reply="not valid json")
    patch_gemini_client(monkeypatch, models)
    result = context.assistant.ask(
        actor, "What is the invoice number for the water bill?"
    )
    assert result.insufficient is True
    assert result.answer == strings.t("assistant_insufficient")
    assert result.citations == ()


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


def test_settings_screen_shows_free_tier_consent_and_local_usage(
    qtbot, context, actor, fake_keyring, monkeypatch, qapp
):
    context.theme.apply(qapp)
    models = FakeModels(reply='{"ok": true}')
    patch_gemini_client(monkeypatch, models)
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-test-model",
        gemini_api_key=SECRET_KEY,
    )
    context.ai_settings.test_connection(actor)
    window = MainWindow(ai_settings=context.ai_settings, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.settings_button, Qt.MouseButton.LeftButton)
    screen = window.settings
    assert "ai.google.dev" in screen.gemini_model_hint.text()
    assert "Google may use" in screen.consent_label.text()
    assert "test documents only" in screen.consent_label.text()
    assert "today: 1" in screen.usage_label.text()
    assert "no limit" in screen.usage_label.text().lower()


def test_assistant_with_provider_none_shows_pages_and_highlighted_snippets_on_screen(
    qtbot, context, actor, qapp
):
    context.theme.apply(qapp)
    _add_document(
        context,
        "Water Bill Invoice",
        ["Lagos Water Board invoice number WB-2041 water bill."],
    )
    window = MainWindow(assistant=context.assistant, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["ask"], Qt.MouseButton.LeftButton)
    window.assistant.question_input.setText("What is the invoice number for the water bill?")
    qtbot.mouseClick(window.assistant.ask_button, Qt.MouseButton.LeftButton)
    assert window.assistant.answer_label.text() == t("assistant_no_ai")
    assert window.assistant.sources_list.count() == 1
    item = window.assistant.sources_list.item(0)
    widget = window.assistant.sources_list.itemWidget(item)
    assert widget is not None
    assert "<mark>" in widget.text()
    assert "invoice" in widget.text().lower()
    assert item.text() == t(
        "assistant_source_item", title="Water Bill Invoice", page=1
    )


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


# -- Phase 9 acceptance fix: escaping, model defaults, model not found and keyring =========
def test_snippet_escapes_html_before_mark_and_labels_never_open_links(
    qtbot, context, actor, qapp
):
    raw = "Invoice <b>x</b> <a href='http://x'>y</a> water bill"
    snippet = highlight_snippet(raw, "invoice water bill")
    assert "&lt;b&gt;x&lt;/b&gt;" in snippet
    assert "&lt;a href=" in snippet
    assert "<b>" not in snippet
    assert "<a href" not in snippet
    assert "<mark>Invoice</mark>" in snippet or "<mark>invoice</mark>" in snippet
    assert "<mark>water</mark>" in snippet
    assert "<mark>bill</mark>" in snippet

    # Service output keeps the escaped snippet too.
    _add_document(context, "Markup Page", [raw])
    result = context.assistant.ask(actor, "invoice water bill")
    assert result.sources
    assert "<b>" not in result.sources[0].snippet
    assert "&lt;b&gt;x&lt;/b&gt;" in result.sources[0].snippet

    # The screen label must show escaped text and must not open links.
    context.theme.apply(qapp)
    window = MainWindow(assistant=context.assistant, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["ask"], Qt.MouseButton.LeftButton)
    window.assistant.question_input.setText("invoice water bill")
    qtbot.mouseClick(window.assistant.ask_button, Qt.MouseButton.LeftButton)
    item = window.assistant.sources_list.item(0)
    widget = window.assistant.sources_list.itemWidget(item)
    assert widget is not None
    assert widget.openExternalLinks() is False
    assert widget.textInteractionFlags() == Qt.TextInteractionFlag.NoTextInteraction
    assert "&lt;a href=" in widget.text()
    assert "<a href" not in widget.text()
    assert window.assistant.answer_label.openExternalLinks() is False
    assert (
        window.assistant.answer_label.textFormat() == Qt.TextFormat.PlainText
    )


def test_model_name_setting_defaults_are_empty(context):
    assert DEFAULT_SETTINGS["gemini_model"] == ""
    assert DEFAULT_SETTINGS["ollama_model"] == ""
    assert context.settings.get(SYSTEM_ACTOR, "gemini_model") == ""
    assert context.settings.get(SYSTEM_ACTOR, "ollama_model") == ""


def test_gemini_model_not_found_gives_plain_message_and_points_to_ai_google_dev(
    context, actor, fake_keyring, monkeypatch
):
    context.ai_settings.save_settings(
        actor,
        provider="gemini",
        gemini_model="gemini-no-such-model",
        gemini_api_key=SECRET_KEY,
    )
    models = FakeModels(
        error=_api_error(
            404,
            "models/gemini-no-such-model is not found for API version v1beta",
            "NOT_FOUND",
        )
    )
    patch_gemini_client(monkeypatch, models)
    provider = provider_from_settings(
        context.settings, session_factory=context.db.session_factory
    )
    with pytest.raises(FolioError) as exc:
        provider.suggest("hello", {"task": "assistant"})
    assert exc.value.message == strings.t("error_ai_gemini_model_not_found")
    assert "ai.google.dev" in exc.value.message
    result = context.ai_settings.test_connection(actor)
    assert result["ok"] is False
    assert result["message"] == strings.t("error_ai_gemini_model_not_found")
    assert "ai.google.dev" in result["message"]


def test_no_os_keyring_is_plain_in_settings_and_refuses_to_store_a_key(
    qtbot, context, actor, monkeypatch, qapp
):
    class FailBackend:
        priority = 0

        def set_password(self, service, key, value):
            raise AssertionError("must not store a key without an OS keyring")

    class NoKeyringModule:
        def __init__(self):
            self.set_calls = 0
            self.backend = FailBackend()

        def get_keyring(self):
            return self.backend

        def get_password(self, service, key):
            return None

        def set_password(self, service, key, value):
            self.set_calls += 1
            raise AssertionError("must not store a key without an OS keyring")

        def delete_password(self, service, key):
            return None

    module = NoKeyringModule()
    monkeypatch.setattr(key_store, "_keyring", module)
    status = context.ai_settings.status(actor)
    assert status["keyring_available"] is False
    assert status["has_gemini_key"] is False
    with pytest.raises(FolioError) as exc:
        context.ai_settings.save_settings(
            actor,
            provider="gemini",
            gemini_model="gemini-test-model",
            gemini_api_key=SECRET_KEY,
        )
    assert exc.value.message == strings.t("error_ai_keyring_unavailable")
    assert module.set_calls == 0
    assert context.settings.get(SYSTEM_ACTOR, "ai_provider") == "none"
    with pytest.raises(FolioError) as exc:
        context.ai_settings.set_gemini_api_key(actor, SECRET_KEY)
    assert exc.value.message == strings.t("error_ai_keyring_unavailable")
    assert module.set_calls == 0

    context.theme.apply(qapp)
    window = MainWindow(ai_settings=context.ai_settings, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.settings_button, Qt.MouseButton.LeftButton)
    screen = window.settings
    assert screen.key_status_label.text() == t("settings_keyring_unavailable")
    assert "No secure storage is available" in screen.key_status_label.text()
    assert screen.gemini_key_input.isEnabled() is False
    screen.gemini_key_input.setText(SECRET_KEY)
    qtbot.mouseClick(screen.save_button, Qt.MouseButton.LeftButton)
    assert screen.message_label.text() == t("error_ai_keyring_unavailable")
    assert module.set_calls == 0
