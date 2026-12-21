"""Phase 4 command line tests: folio rebuild-index."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app import strings
from app.cli import _parse_user, run_rebuild_index
from app.security.permissions import SYSTEM_ACTOR


def _make_pages_pdf(path, page_texts):
    import pymupdf

    doc = pymupdf.open()
    for page_text in page_texts:
        page = doc.new_page(width=300, height=200)
        page.insert_text((24, 70), page_text, fontsize=14)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def archived_document(context, supervisor, tmp_path):
    boss = context.users.sign_in("Ada Boss", "2468")
    pdf = _make_pages_pdf(
        tmp_path / "cli.pdf", ["Accounts invoice one", "Mango payment 12/03/2026"]
    )
    job = context.ingest.import_file(boss, str(pdf))
    assert job.status == "done"
    context.review.update_suggestions(
        boss,
        job.document_id,
        {
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    context.review.approve(boss, job.document_id)
    with context.db.session_factory.begin() as session:
        session.execute(text("DELETE FROM pages_fts"))
    return boss


def test_parse_user_arguments():
    assert _parse_user(["--user", "Ada Boss"]) == ("Ada Boss", True)
    assert _parse_user(["--user=Ada"]) == ("Ada", True)
    assert _parse_user([]) == (None, True)
    assert _parse_user(["--user"]) == (None, False)
    assert _parse_user(["--pin", "2468"]) == (None, False)


def test_cli_rebuild_index_rebuilds_and_searches_again(
    context, supervisor, archived_document, data_root
):
    lines: list[str] = []
    code = run_rebuild_index(
        ["--user", "Ada Boss"],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        input_fn=lambda _prompt: "",
        out=lines.append,
    )
    assert code == 0
    assert lines == [strings.t("cli_rebuild_done", count=2)]
    # The index works again.
    hits = context.search.search(context.users.sign_in("Ada Boss", "2468"), "Mango")
    assert len(hits) == 1
    assert hits[0].page_no == 2


def test_cli_rebuild_index_asks_for_the_user_when_missing(
    context, supervisor, archived_document, data_root
):
    lines: list[str] = []
    code = run_rebuild_index(
        [],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        input_fn=lambda _prompt: "Ada Boss",
        out=lines.append,
    )
    assert code == 0
    assert lines[-1] == strings.t("cli_rebuild_done", count=2)


def test_cli_rebuild_index_wrong_pin_and_operator_are_refused(
    context, supervisor, archived_document, data_root
):
    boss = context.users.sign_in("Ada Boss", "2468")
    context.users.create_user(boss, "Olu Operator", "operator", "1357")

    lines: list[str] = []
    code = run_rebuild_index(
        ["--user", "Ada Boss"],
        data_root=data_root,
        pin_reader=lambda _prompt: "0000",
        input_fn=lambda _prompt: "",
        out=lines.append,
    )
    assert code == 1
    assert lines == [strings.t("error_pin_incorrect_left", left=4, tries=strings.t("error_try_many"))]

    lines = []
    code = run_rebuild_index(
        ["--user", "Olu Operator"],
        data_root=data_root,
        pin_reader=lambda _prompt: "1357",
        input_fn=lambda _prompt: "",
        out=lines.append,
    )
    assert code == 1
    assert lines == [strings.t("cli_rebuild_supervisor_only")]
    with context.db.session() as session:
        assert session.execute(text("SELECT COUNT(*) FROM pages_fts")).scalar_one() == 0
    assert SYSTEM_ACTOR.role == "system"


def test_cli_rebuild_index_bad_arguments_show_usage(context, data_root):
    lines: list[str] = []
    code = run_rebuild_index(
        ["--pin", "2468"],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        input_fn=lambda _prompt: "",
        out=lines.append,
    )
    assert code == 2
    assert lines == [strings.t("cli_rebuild_usage")]
    lines = []
    code = run_rebuild_index(
        [],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        input_fn=lambda _prompt: "  ",
        out=lines.append,
    )
    assert code == 2
    assert lines == [strings.t("cli_rebuild_usage")]
