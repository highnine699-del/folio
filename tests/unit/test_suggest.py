"""Phase 3 suggestion tests: dates, keyword map, naming, AI JSON validation."""

from __future__ import annotations

import json
from datetime import date

import pytest

from app import strings
from app.ai.providers import GeminiProvider, NoneProvider, create_provider
from app.ai.validation import parse_ai_suggestion
from app.errors import ValidationError
from app.pipeline import naming, suggest


# -- dates ---------------------------------------------------------------
@pytest.mark.parametrize(
    "text,expected",
    [
        ("Date: 12/03/2026", "2026-03-12"),
        ("Date: 12-03-2026", "2026-03-12"),
        ("Date: 12.03.2026", "2026-03-12"),
        ("Dated this 12th day of March 2026", None),
        ("12th March 2026", "2026-03-12"),
        ("24th October 2025", "2025-10-24"),
        ("Date 12 March 2026.", "2026-03-12"),
        ("March 12, 2026", "2026-03-12"),
        ("3rd Jan 2026", "2026-01-03"),
        ("2025-10-24", "2025-10-24"),
        ("Receive on 24/10/2025 before 12/03/2026", "2025-10-24"),
        ("month first only: 03/25/2026", "2026-03-25"),
        ("not a date 31/02/2026", None),
        ("no date here", None),
        ("", None),
    ],
)
def test_extract_date_common_office_formats(text, expected):
    assert suggest.extract_date(text) == expected


def test_day_month_year_is_the_default_for_numeric_dates():
    # 05/06/2026 is 5 June 2026, not 6 May 2026.
    assert suggest.extract_date("05/06/2026") == "2026-06-05"


# -- naming and folder rules --------------------------------------------
def test_folder_and_file_name_follow_section_7():
    assert naming.folder_for("Accounts", "Receipt", "2026-03-12") == "Accounts/2026/Receipt"
    assert (
        naming.file_name_for("Accounts", "Receipt", "2026-03-12", "School Fees Receipt")
        == "Accounts_Receipt_20260312_School_Fees_Receipt.pdf"
    )


def test_naming_cleans_bad_characters_and_fills_defaults():
    folder = naming.folder_for('Hea/lth: "Unit"', "Memo?", "not-a-date")
    year = str(date.today().year)
    assert folder == f'Hea lth Unit/{year}/Memo'
    file_name = naming.file_name_for("Human Resources", "ID Card", "2026-01-02", "")
    assert file_name == "Human_Resources_ID_Card_20260102_ID_Card.pdf"
    assert naming.folder_for("", "", None) == f"General/{year}/Other"
    assert naming.clean_text("a/b\\c:d*e?f\"g<h>i|j", fallback="x") == "a b c d e f g h i j"


# -- keyword map in an editable settings file ---------------------------
def test_keyword_map_is_created_and_used(context, tmp_path):
    path = suggest.ensure_keyword_map(context.config)
    assert path.is_file()
    assert path.parent == context.config.data_root / "settings"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "Receipt" in data["documents"]
    assert "Accounts" in data["departments"]

    text = (
        "INTERNAL MEMORANDUM\n"
        "From the accounts department\n"
        "Please approve the payment of school fees.\n"
        "Date 12 March 2026."
    )
    result = suggest.suggest_from_text(text, context.config)
    assert result.doc_type == "Memo"
    assert result.department == "Accounts"
    assert result.doc_date == "2026-03-12"
    assert result.title == "INTERNAL MEMORANDUM"
    assert result.folder_path == "Accounts/2026/Memo"
    assert result.file_name == "Accounts_Memo_20260312_INTERNAL_MEMORANDUM.pdf"
    assert result.source == "rules"
    assert 0.0 < result.confidence <= 1.0


def test_editing_the_keyword_map_file_changes_suggestions(context):
    path = suggest.ensure_keyword_map(context.config)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["documents"]["Permit"] = ["bizarre word"]
    data["departments"]["Works"] = ["bizarre word"]
    path.write_text(json.dumps(data), encoding="utf-8")

    result = suggest.suggest_from_text(
        "A bizarre word on 02/01/2026", context.config
    )
    assert result.doc_type == "Permit"
    assert result.department == "Works"
    assert result.folder_path == "Works/2026/Permit"
    assert result.doc_date == "2026-01-02"


def test_broken_keyword_map_falls_back_to_defaults(context):
    path = suggest.ensure_keyword_map(context.config)
    path.write_text("not json", encoding="utf-8")
    mapping = suggest.load_keyword_map(context.config)
    assert mapping == suggest.DEFAULT_KEYWORD_MAP
    result = suggest.suggest_from_text("Payment receipt dated 12/03/2026", context.config)
    assert result.doc_type == "Receipt"


def test_suggestions_handle_plain_text_with_no_keywords(context):
    result = suggest.suggest_from_text("", context.config)
    assert result.doc_type == "Other"
    assert result.department == "General"
    assert result.doc_date == date.today().isoformat()
    assert result.title == "Other"
    assert result.file_name.endswith(".pdf")


# -- AI provider interface and strict JSON -------------------------------
VALID_AI = {
    "title": "School Fees Permit",
    "doc_type": "Permit",
    "department": "Health",
    "doc_date": "2026-01-05",
    "confidence": 0.9,
}


def test_valid_ai_json_is_accepted():
    parsed = parse_ai_suggestion(json.dumps(VALID_AI))
    assert parsed.title == "School Fees Permit"
    assert parsed.confidence == 0.9
    parsed_from_dict = parse_ai_suggestion(dict(VALID_AI))
    assert parsed_from_dict == parsed


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "```json\n" + json.dumps(VALID_AI) + "\n```",
        json.dumps(["a", "list"]),
        json.dumps({key: value for key, value in VALID_AI.items() if key != "title"}),
        json.dumps({**VALID_AI, "extra_field": "not allowed"}),
        json.dumps({**VALID_AI, "confidence": 1.5}),
        json.dumps({**VALID_AI, "confidence": -0.1}),
        json.dumps({**VALID_AI, "confidence": "0.9"}),
        json.dumps({**VALID_AI, "doc_date": "05/01/2026"}),
        json.dumps({**VALID_AI, "doc_date": "2026-02-31"}),
        json.dumps({**VALID_AI, "title": "   "}),
        json.dumps({**VALID_AI, "doc_type": 5}),
    ],
)
def test_bad_ai_json_is_refused_with_a_plain_message(raw):
    with pytest.raises(ValidationError) as exc:
        parse_ai_suggestion(raw)
    assert exc.value.message == strings.t("error_ai_bad_reply")


class _FakeProvider:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply

    def suggest(self, text, rule_suggestion):
        return self.reply


def test_provider_none_returns_rule_suggestions(context):
    text = "PAYMENT RECEIPT 12/03/2026 accounts"
    rules = suggest.suggest_from_text(text, context.config)
    result = suggest.suggest_document(text, context.config, provider=NoneProvider())
    assert result == rules
    assert create_provider("none").name == "none"
    assert isinstance(create_provider(""), NoneProvider)


def test_valid_ai_reply_becomes_a_suggestion_but_only_a_suggestion(context):
    text = "PAYMENT RECEIPT 12/03/2026 accounts"
    result = suggest.suggest_document(
        text, context.config, provider=_FakeProvider(VALID_AI)
    )
    assert result.source == "ai"
    assert result.title == "School Fees Permit"
    assert result.doc_type == "Permit"
    assert result.department == "Health"
    assert result.doc_date == "2026-01-05"
    assert result.confidence == 0.9
    # Folder and file name always follow the section 7 rules.
    assert result.folder_path == "Health/2026/Permit"
    assert result.file_name == "Health_Permit_20260105_School_Fees_Permit.pdf"


def test_bad_ai_reply_keeps_rule_suggestions(context):
    text = "PAYMENT RECEIPT 12/03/2026 accounts"
    rules = suggest.suggest_from_text(text, context.config)
    result = suggest.suggest_document(
        text, context.config, provider=_FakeProvider("{not valid json")
    )
    assert result == rules
    assert result.source == "rules"


def test_gemini_provider_without_a_key_keeps_rule_suggestions(context):
    provider = create_provider("gemini")
    assert isinstance(provider, GeminiProvider)
    assert provider.name == "gemini"
    text = "PAYMENT RECEIPT 12/03/2026 accounts"
    rules = suggest.suggest_from_text(text, context.config)
    result = suggest.suggest_document(text, context.config, provider=provider)
    assert result == rules
    assert result.source == "rules"
    with pytest.raises(Exception) as exc:
        provider.suggest(text, rules)
    assert strings.t("error_ai_gemini_key_missing") == getattr(exc.value, "message", "")


def test_suggestion_fields_are_cleaned(context):
    result = suggest.build_suggestion(
        title='Fees/Receipt: "Final"?',
        doc_type="Receipt",
        department="Accounts",
        doc_date="2026-03-12",
        confidence=3.0,
        source="rules",
    )
    assert result.title == "Fees Receipt Final"
    assert result.confidence == 1.0
    assert naming.parse_doc_date(result.doc_date) is not None
