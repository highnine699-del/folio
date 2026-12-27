"""Phase 12 backup and restore tests: verified backup, clean restore, safety."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from sqlalchemy import text

from app import strings
from app.cli import run_backup, run_restore
from app.errors import FolioError, PermissionDenied, ValidationError
from app.main import build_context
from app.security.permissions import SYSTEM_ACTOR
from app.ui.screens.settings import SettingsScreen


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _make_pdf(path: Path, page_text: str) -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((24, 70), page_text, fontsize=14)
    doc.save(str(path))
    doc.close()
    return path


def _archived(context, actor, tmp_path) -> int:
    pdf = _make_pdf(tmp_path / "fees.pdf", "Mango payment 12/03/2026")
    job = context.ingest.import_file(actor, str(pdf))
    assert job.status == "done"
    context.review.update_suggestions(
        actor,
        job.document_id,
        {
            "title": "Mango Payment",
            "doc_type": "Receipt",
            "department": "Accounts",
            "doc_date": "2026-03-12",
        },
    )
    context.review.approve(actor, job.document_id)
    return job.document_id


def _damaged_copy(good: Path, bad: Path) -> Path:
    """Write a zip with the same names but one changed file inside."""
    with zipfile.ZipFile(good) as src, zipfile.ZipFile(bad, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.startswith("archive/"):
                data = data + b"tampered"
            dst.writestr(name, data)
    return bad


def test_backup_writes_one_zip_without_secrets_logs_or_incoming(context, boss, tmp_path):
    _archived(context, boss, tmp_path)
    (context.config.settings_dir / "google_client.json").write_text(
        '{"client_secret": "SECRET-CLIENT-XYZ"}', encoding="utf-8"
    )
    (context.config.incoming_dir / "waiting.pdf").write_bytes(b"%PDF-1.4 pending")
    (context.config.logs_dir / "extra.log").write_text("SECRET-LOG-LINE", encoding="utf-8")

    info = context.backup.create_backup(boss, tmp_path / "backups")
    backup_path = Path(info.path)
    assert backup_path.is_file()
    assert backup_path.name.startswith("folio-backup-")
    assert backup_path.name.endswith(".zip")
    assert info.documents == 1
    assert info.pages == 1
    assert info.file_count >= 4
    assert "settings/google_client.json" in " ".join(info.skipped)

    with zipfile.ZipFile(backup_path) as archive:
        names = archive.namelist()
        assert "manifest.json" in names
        assert "db/folio.db" in names
        assert any(name.startswith("originals/") for name in names)
        assert any(name.startswith("derivatives/") for name in names)
        assert any(name.startswith("archive/") for name in names)
        assert "settings/doc_types.json" in names
        assert "settings/google_client.json" not in names
        assert not any(
            name.startswith(("logs/", "incoming/", "recycle/", "cache/"))
            for name in names
        )
        for name in names:
            assert b"SECRET-CLIENT-XYZ" not in archive.read(name)
            assert b"SECRET-LOG-LINE" not in archive.read(name)
        assert all(".part" not in name for name in names)

    actions = [event.action for event in context.audit.list_events(boss)]
    assert "create_backup" in actions


def test_verify_backup_accepts_good_file_and_refuses_damaged_files(context, boss, tmp_path):
    _archived(context, boss, tmp_path)
    info = context.backup.create_backup(boss, tmp_path / "backups")
    checked = context.backup.verify_backup(boss, info.path)
    assert checked.documents == 1
    assert checked.pages == 1

    bad = _damaged_copy(Path(info.path), tmp_path / "bad.zip")
    with pytest.raises(FolioError) as exc:
        context.backup.verify_backup(boss, bad)
    assert exc.value.message == strings.t("error_backup_invalid")

    junk = tmp_path / "not-a-backup.zip"
    junk.write_text("plain text", encoding="utf-8")
    with pytest.raises(FolioError) as exc:
        context.backup.verify_backup(boss, junk)
    assert exc.value.message == strings.t("error_backup_invalid")

    with pytest.raises(FolioError) as exc:
        context.backup.verify_backup(boss, tmp_path / "missing.zip")
    assert exc.value.message == strings.t("error_backup_missing")


def test_restore_into_clean_folder_keeps_history_archive_and_search(
    context, boss, tmp_path
):
    document_id = _archived(context, boss, tmp_path)
    info = context.backup.create_backup(boss, tmp_path / "backups")
    target = tmp_path / "restored"

    result = context.backup.restore_backup(boss, info.path, target)
    assert result.documents == 1
    assert result.pages == 1
    assert result.file_count == info.file_count
    assert Path(result.path) == target.resolve()
    assert (target / "db" / "folio.db").is_file()
    assert any((target / "originals").glob("*"))
    assert any((target / "archive").rglob("*.pdf"))
    assert not any(target.rglob("*.restore-part"))
    assert not (target / "settings" / "google_client.json").exists()

    live_actions = [event.action for event in context.audit.list_events(boss)]
    assert "restore_backup" in live_actions

    restored = build_context(target)
    try:
        restored_boss = restored.users.sign_in("Ada Boss", "2468")
        assert restored_boss.role == "supervisor"
        view = restored.search.get_document(restored_boss, document_id)
        assert view.title == "Mango Payment"
        assert len(view.pages) == 1
        stages = [entry.stage for entry in view.history]
        assert "archived" in stages
        assert "suggested" in stages
        archive_file = restored.config.archive_dir / view.archive_path
        assert archive_file.is_file()
        assert str(target.resolve()) in str(archive_file)
        hits = restored.search.search(restored_boss, "Mango")
        assert len(hits) == 1
        assert hits[0].document_id == document_id
        assert hits[0].page_no == 1
        actions = [event.action for event in restored.audit.list_events(restored_boss)]
        assert "create_user" in actions
        assert "approve_document" in actions
        assert "restore_backup" in actions
        assert restored.settings.get(restored_boss, "archive_root") == ""
    finally:
        restored.close()


def test_restore_refuses_live_root_and_folder_with_data(context, boss, tmp_path):
    document_id = _archived(context, boss, tmp_path)
    info = context.backup.create_backup(boss, tmp_path / "backups")

    with pytest.raises(ValidationError) as exc:
        context.backup.restore_backup(boss, info.path, context.config.data_root)
    assert exc.value.message == strings.t("error_restore_live_root")

    other_root = tmp_path / "other"
    other = build_context(other_root)
    try:
        other.users.create_first_supervisor(SYSTEM_ACTOR, "Other Boss", "1111")
        pdf = _make_pdf(tmp_path / "other.pdf", "Other payment 01/02/2026")
        other_boss = other.users.sign_in("Other Boss", "1111")
        other.ingest.import_file(other_boss, str(pdf))
    finally:
        other.close()
    before = sorted(str(path) for path in other_root.rglob("*") if path.is_file())

    with pytest.raises(ValidationError) as exc:
        context.backup.restore_backup(boss, info.path, other_root)
    assert exc.value.message == strings.t("error_restore_target_not_empty")
    after = sorted(str(path) for path in other_root.rglob("*") if path.is_file())
    assert after == before

    check = build_context(other_root)
    try:
        other_boss = check.users.sign_in("Other Boss", "1111")
        assert check.search.search(other_boss, "Other") == []
        with check.db.session() as session:
            ids = [row[0] for row in session.execute(text("SELECT id FROM documents")).all()]
        assert ids == [document_id] or len(ids) == 1
    finally:
        check.close()


def test_restore_of_damaged_backup_leaves_target_empty(context, boss, tmp_path):
    _archived(context, boss, tmp_path)
    info = context.backup.create_backup(boss, tmp_path / "backups")
    bad = _damaged_copy(Path(info.path), tmp_path / "bad.zip")
    target = tmp_path / "fresh"

    with pytest.raises(FolioError) as exc:
        context.backup.restore_backup(boss, bad, target)
    assert exc.value.message == strings.t("error_backup_invalid")
    assert not (target / "db" / "folio.db").exists()
    assert not (target / "originals").exists()
    assert not (target / "archive").exists()

    with pytest.raises(FolioError) as exc:
        context.backup.restore_backup(boss, tmp_path / "missing.zip", target)
    assert exc.value.message == strings.t("error_backup_missing")


def test_operator_cannot_backup_verify_or_restore(context, boss, tmp_path):
    _archived(context, boss, tmp_path)
    info = context.backup.create_backup(boss, tmp_path / "backups")
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    operator = context.users.sign_in("Olu Operator", "1357")
    for call in (
        lambda: context.backup.create_backup(operator, tmp_path / "no"),
        lambda: context.backup.verify_backup(operator, info.path),
        lambda: context.backup.restore_backup(operator, info.path, tmp_path / "no2"),
    ):
        with pytest.raises(PermissionDenied):
            call()
    assert not (tmp_path / "no").exists()
    assert not (tmp_path / "no2").exists()


def test_cli_backup_and_restore_commands(context, boss, tmp_path, data_root):
    document_id = _archived(context, boss, tmp_path)
    backup_dir = tmp_path / "cli-backups"
    lines: list[str] = []
    code = run_backup(
        ["--user", "Ada Boss", "--dest", str(backup_dir)],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        out=lines.append,
    )
    assert code == 0
    backup_path = Path(lines[0].removeprefix("Backup saved: ").rsplit(" (", 1)[0])
    assert backup_path.is_file()
    assert lines[0] == strings.t(
        "cli_backup_done",
        path=str(backup_path),
        files=context.backup.verify_backup(boss, backup_path).file_count,
    )

    target = tmp_path / "cli-restored"
    lines = []
    code = run_restore(
        [
            "--source",
            str(backup_path),
            "--target",
            str(target),
            "--user",
            "Ada Boss",
        ],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        out=lines.append,
    )
    assert code == 0
    assert lines[0].startswith(f"Backup restored to {target}")
    assert "1 documents" in lines[0]
    restored = build_context(target)
    try:
        restored_boss = restored.users.sign_in("Ada Boss", "2468")
        assert len(restored.search.search(restored_boss, "Mango")) == 1
        view = restored.search.get_document(restored_boss, document_id)
        assert view.title == "Mango Payment"
    finally:
        restored.close()


def test_cli_backup_and_restore_refuse_bad_input(context, boss, tmp_path, data_root):
    _archived(context, boss, tmp_path)
    backup_dir = tmp_path / "cli-backups"
    lines: list[str] = []
    code = run_backup(
        ["--user", "Ada Boss", "--dest", str(backup_dir)],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        out=lines.append,
    )
    assert code == 0
    backup_path = Path(lines[0].removeprefix("Backup saved: ").rsplit(" (", 1)[0])

    lines = []
    assert run_backup(["--pin", "2468"], data_root=data_root, out=lines.append) == 2
    assert lines == [strings.t("cli_backup_usage")]

    lines = []
    assert run_restore([], data_root=data_root, out=lines.append) == 2
    assert lines == [strings.t("cli_restore_usage")]

    lines = []
    code = run_restore(
        ["--source", str(tmp_path / "missing.zip"), "--target", str(tmp_path / "x")],
        data_root=data_root,
        out=lines.append,
    )
    assert code == 1
    assert lines == [strings.t("error_backup_missing")]

    # Wrong PIN against the backup copy leaves the target empty.
    target = tmp_path / "wrong-pin"
    lines = []
    code = run_restore(
        [
            "--source",
            str(backup_path),
            "--target",
            str(target),
            "--user",
            "Ada Boss",
        ],
        data_root=data_root,
        pin_reader=lambda _prompt: "0000",
        out=lines.append,
    )
    assert code == 1
    assert "not correct" in lines[0]
    assert not target.exists()

    # The live data folder is not restored over.
    lines = []
    code = run_restore(
        ["--source", str(backup_path), "--user", "Ada Boss"],
        data_root=data_root,
        pin_reader=lambda _prompt: "2468",
        out=lines.append,
    )
    assert code == 1
    assert lines == [strings.t("error_restore_target_not_empty")]

    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    lines = []
    code = run_backup(
        ["--user", "Olu Operator", "--dest", str(backup_dir)],
        data_root=data_root,
        pin_reader=lambda _prompt: "1357",
        out=lines.append,
    )
    assert code == 1
    assert lines == [strings.t("cli_backup_supervisor_only")]


def test_restore_move_failure_rolls_back_and_retry_works(
    context, boss, tmp_path, monkeypatch
):
    import app.services.backup_service as backup_module

    _archived(context, boss, tmp_path)
    info = context.backup.create_backup(boss, tmp_path / "backups")
    target = tmp_path / "rollback"
    real_move = backup_module.shutil.move
    calls = {"count": 0}

    def flaky_move(src, dst, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("disk full")
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(backup_module.shutil, "move", flaky_move)
    with pytest.raises(FolioError) as exc:
        context.backup.restore_backup(boss, info.path, target)
    assert exc.value.message == strings.t("error_restore_failed")
    assert not (target / "db" / "folio.db").exists()
    assert not any(path.is_file() for path in target.rglob("*"))

    monkeypatch.undo()
    result = context.backup.restore_backup(boss, info.path, target)
    assert result.documents == 1
    assert (target / "db" / "folio.db").is_file()
    assert any((target / "archive").rglob("*.pdf"))


def test_main_dispatches_backup_and_restore_commands(capsys):
    from app.main import main

    assert main(["backup", "--pin", "2468"]) == 2
    assert strings.t("cli_backup_usage") in capsys.readouterr().out
    assert main(["restore"]) == 2
    assert strings.t("cli_restore_usage") in capsys.readouterr().out


def test_settings_backup_button_runs_in_background_and_operators_cannot_use_it(
    qtbot, context, boss, tmp_path, qapp
):
    context.theme.apply(qapp)
    screen = SettingsScreen(
        ai_settings=context.ai_settings,
        actor=boss,
        settings=context.settings,
        theme=context.theme,
        users=context.users,
        config=context.config,
        backup=context.backup,
        tasks=context.tasks.submit,
    )
    qtbot.addWidget(screen)
    screen.show()
    folder = tmp_path / "ui-backups"
    screen.backup_folder_input.setText(str(folder))
    assert screen.backup_button.isEnabled()
    qtbot.mouseClick(screen.backup_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: screen._busy is False and "Backup saved" in screen.backup_message.text(),
        timeout=5000,
    )
    assert screen.backup_button.isEnabled()
    files = list(folder.glob("folio-backup-*.zip"))
    assert len(files) == 1
    assert str(files[0]) in screen.backup_message.text()

    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    operator = context.users.sign_in("Olu Operator", "1357")
    operator_screen = SettingsScreen(
        ai_settings=context.ai_settings,
        actor=operator,
        settings=context.settings,
        theme=context.theme,
        users=context.users,
        config=context.config,
        backup=context.backup,
    )
    qtbot.addWidget(operator_screen)
    assert not operator_screen.backup_button.isEnabled()
    assert not operator_screen.backup_folder_input.isEnabled()
