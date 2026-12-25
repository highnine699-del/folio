"""Phase 10 reorganiser tests: preview, source folder untouched, filing."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from file_factory import make_pdf

from app.errors import PermissionDenied


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def _folder_snapshot(folder: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for entry in sorted(folder.iterdir()):
        if entry.is_file():
            snapshot[entry.name] = hashlib.sha256(entry.read_bytes()).hexdigest()
    return snapshot


def _messy_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "messy"
    folder.mkdir()
    make_pdf(folder / "Fee payment receipt Accounts.pdf", text="Fee Payment Receipt Accounts 12/03/2026")
    make_pdf(folder / "Registrar letter admission.pdf", text="Letter to Registrar admission 15/03/2026")
    (folder / "notes.txt").write_text("not a paper", encoding="utf-8")
    return folder


def test_preview_proposes_tree_and_never_changes_folder(context, boss, tmp_path):
    folder = _messy_folder(tmp_path)
    before = _folder_snapshot(folder)
    plan = context.reorganise.preview_folder(boss, str(folder))
    after = _folder_snapshot(folder)
    assert before == after
    names = [item.name for item in plan.items]
    assert names == ["Fee payment receipt Accounts.pdf", "Registrar letter admission.pdf"]
    for item in plan.items:
        assert item.target_folder
        assert item.target_file_name.endswith(".pdf")
    receipt = next(item for item in plan.items if item.name.startswith("Fee"))
    assert receipt.doc_type == "Receipt"
    assert receipt.department == "Accounts"


def test_file_folder_imports_and_archives_without_touching_source(context, boss, tmp_path):
    folder = _messy_folder(tmp_path)
    before = _folder_snapshot(folder)
    results = context.reorganise.file_folder(boss, str(folder))
    assert len(results) == 2
    assert all(item.archive_path for item in results)
    assert all(item.job_id is not None for item in results)
    after = _folder_snapshot(folder)
    assert before == after
    # The archived copies exist and search finds them.
    hits = context.search.search(boss, "receipt", None)
    assert hits
    from app.security.permissions import SYSTEM_ACTOR

    value = context.settings.get(SYSTEM_ACTOR, "archive_root")
    archive_root = Path(value) if value else context.config.archive_dir
    for item in results:
        assert (archive_root / item.archive_path).is_file()


def test_operator_cannot_file_but_can_preview(context, boss, operator, tmp_path):
    folder = _messy_folder(tmp_path)
    plan = context.reorganise.preview_folder(operator, str(folder))
    assert len(plan.items) == 2
    with pytest.raises(PermissionDenied):
        context.reorganise.file_folder(operator, str(folder))
