"""UI tests for Phase 10/11 hardening: split panel, retention, settings, scan."""

from __future__ import annotations

import pytest
from file_factory import make_pdf
from PySide6.QtCore import Qt

from app.ui.main_window import MainWindow
from app.ui.screens.review import ReviewScreen
from app.ui.screens.settings import SettingsScreen
from app.ui.screens.viewer import DocumentViewerScreen


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _mixed(context, actor, tmp_path):
    import pymupdf

    doc = pymupdf.open()
    for text in ("Fee Payment Receipt Accounts 12/03/2026", "", "Letter Registrar 15/03/2026"):
        page = doc.new_page(width=300, height=200)
        if text:
            page.insert_text((20, 70), text, fontsize=12)
    path = tmp_path / "pile.pdf"
    doc.save(str(path))
    doc.close()
    job = context.ingest.import_file(actor, str(path))
    assert job.status == "done"
    return job


def test_review_screen_suggests_and_applies_split(qtbot, context, boss, tmp_path):
    job = _mixed(context, boss, tmp_path)
    screen = ReviewScreen(
        context.review, boss, job.document_id, split=context.split
    )
    qtbot.addWidget(screen)
    screen.show()
    assert screen.split_button.isEnabled()
    qtbot.mouseClick(screen.split_button, Qt.MouseButton.LeftButton)
    assert screen.split_panel.isVisible()
    assert screen.split_ranges_input.text() == "1-2, 3-3"
    qtbot.mouseClick(screen.split_apply_button, Qt.MouseButton.LeftButton)
    assert "2" in screen.message_label.text()


def test_viewer_shows_remove_button_only_for_supervisor(qtbot, context, boss, tmp_path):
    pdf = make_pdf(tmp_path / "fees.pdf", text="Fee Payment Receipt Accounts 12/03/2026")
    job = context.ingest.import_file(boss, str(pdf))
    context.review.approve(boss, job.document_id)
    supervisor_view = DocumentViewerScreen(
        context.search, boss, job.document_id, retention=context.retention
    )
    qtbot.addWidget(supervisor_view)
    assert not supervisor_view.remove_button.isHidden()

    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    operator = context.users.sign_in("Olu Operator", "1357")
    operator_view = DocumentViewerScreen(
        context.search, operator, job.document_id, retention=context.retention
    )
    qtbot.addWidget(operator_view)
    assert operator_view.remove_button.isHidden()


def test_settings_screen_adds_user_and_saves_display(qtbot, context, boss):
    screen = SettingsScreen(
        ai_settings=context.ai_settings,
        actor=boss,
        settings=context.settings,
        theme=context.theme,
        users=context.users,
    )
    qtbot.addWidget(screen)
    screen.refresh()
    screen.user_name_input.setText("Olu Operator")
    screen.user_pin_input.setText("1357")
    screen.add_user()
    assert "User added" in screen.users_message.text()
    names = [screen.users_list.item(i).text() for i in range(screen.users_list.count())]
    assert any("Olu Operator" in line for line in names)
    screen.lock_spin.setValue(20)
    screen.save_lock()
    assert context.settings.get_int(boss, "lock_after_minutes") == 20


def test_settings_display_controls_disabled_for_operator(qtbot, context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    operator = context.users.sign_in("Olu Operator", "1357")
    screen = SettingsScreen(
        ai_settings=context.ai_settings,
        actor=operator,
        settings=context.settings,
        theme=context.theme,
        users=context.users,
    )
    qtbot.addWidget(screen)
    assert not screen.add_user_button.isEnabled()
    assert not screen.save_lock_button.isEnabled()
    assert screen.save_display_button.isEnabled()


def test_main_window_with_reorganise(qtbot, context, boss, tmp_path):
    folder = tmp_path / "messy"
    folder.mkdir()
    make_pdf(folder / "Fee payment receipt Accounts.pdf", text="Fee Payment Receipt Accounts")
    window = MainWindow(
        ingest=context.ingest,
        tasks=context.tasks.submit,
        actor=boss,
        reorganise=context.reorganise,
        retention=context.retention,
        split=context.split,
        settings=context.settings,
        theme=context.theme,
        users=context.users,
    )
    qtbot.addWidget(window)
    assert window.scan.reorganise_button.isEnabled()
    plan = window.scan.reorganise.preview_folder(boss, str(folder))
    assert len(plan.items) == 1
    assert isinstance(plan.items[0].target_file_name, str)
