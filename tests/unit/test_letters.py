"""Phase 5 letter service tests: templates, fields, output, dates, PDF fallback."""

from __future__ import annotations

import datetime
from pathlib import Path

import pytest
from docx import Document

from app import strings
from app.errors import PermissionDenied, ValidationError
from app.services.letter_service import FieldSpec, Template


def _make_template_docx(path: Path, placeholders) -> Path:
    doc = Document()
    doc.add_paragraph("Dear {{ recipient_name }},")
    doc.add_paragraph("Date: {{ letter_date }}. Amount: {{ amount }}.")
    if "extra" in placeholders:
        doc.add_paragraph("Extra: {{ extra }}.")
    doc.save(str(path))
    return path


@pytest.fixture
def supervisor_actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator_actor(context, supervisor):
    sup = context.users.sign_in("Ada Boss", "2468")
    context.users.create_user(sup, "Op", "operator", "1357")
    return context.users.sign_in("Op", "1357")


@pytest.fixture
def letter_service(context):
    return context.letters


def _register(context, actor, tmp_path, placeholders=("recipient_name", "letter_date", "amount")):
    src = tmp_path / "template.docx"
    _make_template_docx(src, placeholders)
    return context.letters.register_template(actor, str(src), "Offer Letter")


def test_register_detects_placeholders_and_stores_file(context, supervisor_actor, tmp_path):
    src = tmp_path / "template.docx"
    _make_template_docx(src, ("recipient_name", "letter_date", "amount"))
    template = context.letters.register_template(supervisor_actor, str(src), "Offer Letter")
    assert isinstance(template, Template)
    assert template.name == "Offer Letter"
    assert template.kind == "letter"
    assert {f.name for f in template.fields} == {
        "recipient_name",
        "letter_date",
        "amount",
    }
    for field in template.fields:
        assert field.type == "text"
    # default labels are humanised
    labels = {f.name: f.label for f in template.fields}
    assert labels["recipient_name"] == "Recipient name"
    # file copied into templates dir
    stored = context.config.data_root / template.file_path
    assert stored.is_file()
    assert stored.parent == context.config.templates_dir
    assert template.file_path.startswith("templates/")
    # audit row
    events = context.audit.list_events(supervisor_actor)
    assert "register_letter_template" in [e.action for e in events]


def test_register_is_supervisor_only(context, supervisor_actor, operator_actor, tmp_path):
    src = tmp_path / "template.docx"
    _make_template_docx(src, ("recipient_name", "letter_date", "amount"))
    with pytest.raises(PermissionDenied):
        context.letters.register_template(operator_actor, str(src), "X")


def test_register_rejects_no_placeholders(context, supervisor_actor, tmp_path):
    src = tmp_path / "empty.docx"
    Document().save(str(src))
    with pytest.raises(ValidationError) as exc:
        context.letters.register_template(supervisor_actor, str(src), "Empty")
    assert "placeholders" in exc.value.message.lower()


def test_register_rejects_non_docx_and_missing_file(context, supervisor_actor, tmp_path):
    with pytest.raises(ValidationError) as exc:
        context.letters.register_template(supervisor_actor, str(tmp_path / "nope.docx"), "X")
    assert "not there" in exc.value.message.lower() or "not there" in exc.value.message
    bad = tmp_path / "bad.txt"
    bad.write_text("hello")
    with pytest.raises(ValidationError) as exc:
        context.letters.register_template(supervisor_actor, str(bad), "X")
    assert ".docx" in exc.value.message or "Word" in exc.value.message


def test_list_and_get_fields(context, supervisor_actor, operator_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    # operator may list and read fields
    templates = context.letters.list_templates(operator_actor)
    assert [t.id for t in templates] == [template.id]
    fields = context.letters.get_fields(operator_actor, template.id)
    assert {f.name for f in fields} == {"recipient_name", "letter_date", "amount"}


def test_save_fields_updates_types_and_labels(context, supervisor_actor, operator_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    new_fields = [
        FieldSpec("recipient_name", "text", "Recipient Name"),
        FieldSpec("letter_date", "date", "Letter Date"),
        FieldSpec("amount", "number", "Amount"),
    ]
    with pytest.raises(PermissionDenied):
        context.letters.save_fields(operator_actor, template.id, new_fields)
    result = context.letters.save_fields(supervisor_actor, template.id, new_fields)
    assert [(f.name, f.type, f.label) for f in result] == [
        ("amount", "number", "Amount"),
        ("letter_date", "date", "Letter Date"),
        ("recipient_name", "text", "Recipient Name"),
    ]
    fields = context.letters.get_fields(supervisor_actor, template.id)
    by_name = {f.name: f for f in fields}
    assert by_name["letter_date"].type == "date"
    assert by_name["amount"].type == "number"
    assert by_name["recipient_name"].label == "Recipient Name"
    # audit
    events = context.audit.list_events(supervisor_actor)
    assert "update_letter_template" in [e.action for e in events]


def test_save_fields_rejects_mismatch(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    with pytest.raises(ValidationError) as exc:
        context.letters.save_fields(
            supervisor_actor,
            template.id,
            [FieldSpec("recipient_name", "text", "Name")],
        )
    assert "do not match" in exc.value.message.lower() or "placeholders" in exc.value.message.lower()
    # bad type
    with pytest.raises(ValidationError) as exc:
        context.letters.save_fields(
            supervisor_actor,
            template.id,
            [
                FieldSpec("recipient_name", "bogus", "Name"),
                FieldSpec("letter_date", "date", "Date"),
                FieldSpec("amount", "number", "Amount"),
            ],
        )
    assert "choose" in exc.value.message.lower() or "text" in exc.value.message.lower()


def test_generate_fills_every_placeholder(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    letter = context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": "Ada & Co <x>", "letter_date": "12/03/2026", "amount": "1,500"},
        False,
    )
    assert letter.docx_path.endswith(".docx")
    assert Path(letter.docx_path).is_file()
    assert letter.pdf_requested is False
    assert letter.pdf_path is None
    assert letter.pdf_message is None
    # docx opens and contains the filled values
    doc = Document(letter.docx_path)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Ada & Co <x>" in text
    assert "12 March 2026" in text
    assert "1,500" in text
    assert "{{" not in text
    # audit
    events = context.audit.list_events(supervisor_actor)
    assert "generate_letter" in [e.action for e in events]


def test_generate_reports_missing_value_by_label(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    with pytest.raises(ValidationError) as exc:
        context.letters.generate(
            supervisor_actor,
            template.id,
            {"recipient_name": "   ", "letter_date": "2026-03-12", "amount": "10"},
            False,
        )
    assert "Recipient Name" in exc.value.message
    # single missing uses field-required message
    with pytest.raises(ValidationError) as exc:
        context.letters.generate(
            supervisor_actor,
            template.id,
            {"recipient_name": "Ada", "letter_date": "", "amount": "10"},
            False,
        )
    assert "Letter Date" in exc.value.message


def test_generate_bad_number_and_date(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    with pytest.raises(ValidationError) as exc:
        context.letters.generate(
            supervisor_actor,
            template.id,
            {"recipient_name": "Ada", "letter_date": "2026-03-12", "amount": "abc"},
            False,
        )
    assert "Amount" in exc.value.message
    with pytest.raises(ValidationError) as exc:
        context.letters.generate(
            supervisor_actor,
            template.id,
            {"recipient_name": "Ada", "letter_date": "not a date", "amount": "10"},
            False,
        )
    assert "Letter Date" in exc.value.message


def test_generate_date_formats(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    for typed, expected in (
        ("2026-03-12", "12 March 2026"),
        ("12/03/2026", "12 March 2026"),
        ("12 March 2026", "12 March 2026"),
        ("12 Mar 2026", "12 March 2026"),
    ):
        letter = context.letters.generate(
            supervisor_actor,
            template.id,
            {"recipient_name": "Ada", "letter_date": typed, "amount": "10"},
            False,
        )
        doc = Document(letter.docx_path)
        text = "\n".join(p.text for p in doc.paragraphs)
        assert expected in text


def test_generate_pdf_success_and_failure(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    # success
    def converter(docx_path, pdf_path):
        Path(pdf_path).write_bytes(b"%PDF-1.4\n")
        return pdf_path

    context.letters._pdf_converter = converter
    letter = context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": "Ada", "letter_date": "2026-03-12", "amount": "10"},
        True,
    )
    assert letter.pdf_path is not None
    assert Path(letter.pdf_path).is_file()
    assert letter.pdf_message is None

    # failure
    def failing(docx_path, pdf_path):
        return None

    context.letters._pdf_converter = failing
    letter2 = context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": "Ada", "letter_date": "2026-03-12", "amount": "10"},
        True,
    )
    assert letter2.pdf_path is None
    assert letter2.pdf_message == strings.t("error_letter_pdf_unavailable")

    # make_pdf False does not call the converter
    calls = {"n": 0}

    def counter(docx_path, pdf_path):
        calls["n"] += 1

    context.letters._pdf_converter = counter
    letter3 = context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": "Ada", "letter_date": "2026-03-12", "amount": "10"},
        False,
    )
    assert calls["n"] == 0
    assert letter3.pdf_requested is False


def test_generate_name_clash(context, supervisor_actor, tmp_path):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    fixed = datetime.datetime(2026, 3, 12, 10, 0, 0, tzinfo=datetime.timezone.utc)
    context.letters._clock = lambda: fixed
    first = context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": "Ada", "letter_date": "2026-03-12", "amount": "10"},
        False,
    )
    # force same stamp by overriding clock again
    context.letters._clock = lambda: fixed
    second = context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": "Ada", "letter_date": "2026-03-12", "amount": "10"},
        False,
    )
    assert first.file_name != second.file_name
    assert Path(first.docx_path).is_file()
    assert Path(second.docx_path).is_file()


def test_generate_missing_template(context, supervisor_actor, tmp_path):
    from app.errors import NotFoundError

    with pytest.raises(NotFoundError) as exc:
        context.letters.generate(supervisor_actor, 9999, {}, False)
    assert "not in Folio" in exc.value.message or "not there" in exc.value.message


def test_convert_to_pdf_none_when_no_converter(monkeypatch):
    from app.letters import filler

    monkeypatch.setattr(filler, "_word_to_pdf", lambda docx_path, pdf_path: False)
    monkeypatch.setattr(filler, "_libreoffice_to_pdf", lambda docx_path, pdf_path: False)
    result = filler.convert_to_pdf("/tmp/x.docx", "/tmp/x.pdf")
    assert result is None


def test_values_not_logged(context, supervisor_actor, tmp_path, caplog):
    template = _register(context, supervisor_actor, tmp_path)
    context.letters.save_fields(
        supervisor_actor,
        template.id,
        [
            FieldSpec("recipient_name", "text", "Recipient Name"),
            FieldSpec("letter_date", "date", "Letter Date"),
            FieldSpec("amount", "number", "Amount"),
        ],
    )
    secret = "SECRET-VALUE-123"
    import logging

    caplog.set_level(logging.DEBUG)
    context.letters.generate(
        supervisor_actor,
        template.id,
        {"recipient_name": secret, "letter_date": "2026-03-12", "amount": "10"},
        False,
    )
    assert secret not in caplog.text
