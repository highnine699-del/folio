"""Phase 0 UI tests: home shell, placeholders, theme, first-run setup."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from app.security.permissions import SYSTEM_ACTOR
from app.ui.main_window import MainWindow
from app.ui.screens.first_run import FirstRunWizard
from app.ui.strings import t
from app.ui.theme import ThemeManager


@pytest.fixture
def themed_app(context, qapp):
    context.theme.apply(qapp)
    return context


# -- home shell ----------------------------------------------------------
def test_home_screen_has_four_plain_buttons(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    buttons = window.home.buttons
    assert list(buttons) == ["scan", "find", "letters", "ask"]
    assert buttons["scan"].text() == t("home_scan")
    assert buttons["find"].text() == t("home_find")
    assert buttons["letters"].text() == t("home_letters")
    assert buttons["ask"].text() == t("home_ask")
    assert all(b.objectName() == "homeButton" for b in buttons.values())


def test_scan_button_opens_the_scan_screen_and_returns_home(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.buttons["scan"], Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.scan
    assert window.scan.ready is False
    assert window.scan.add_button.isEnabled() is False
    qtbot.mouseClick(window.scan.back_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.home


def test_each_other_home_button_opens_a_placeholder_and_returns_home(qtbot):
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    for key in ("find", "letters", "ask"):
        qtbot.mouseClick(window.home.buttons[key], Qt.MouseButton.LeftButton)
        placeholder = window.placeholders[key]
        assert window.current_screen() is placeholder
        assert placeholder.title_label.text() == t(f"placeholder_{key}_title")
        assert t("placeholder_body") in placeholder.body_label.text()
        qtbot.mouseClick(placeholder.back_button, Qt.MouseButton.LeftButton)
        assert window.current_screen() is window.home


# -- theme and font size -------------------------------------------------
def test_font_size_changes_apply_to_the_application(themed_app, qapp):
    theme = themed_app.theme
    theme.set_font_scale(1.0)
    assert theme.font_point_size == 16
    assert qapp.font().pointSize() == 16
    theme.set_font_scale(1.5)
    assert theme.font_point_size == 24
    assert qapp.font().pointSize() == 24
    theme.set_font_scale(1.25)
    assert theme.font_point_size == 20
    assert qapp.font().pointSize() == 20


def test_font_scale_is_clamped_and_persisted(themed_app, qapp):
    theme = themed_app.theme
    theme.set_font_scale(0.2)
    assert themed_app.settings.get_float(SYSTEM_ACTOR, "font_scale") == 1.0
    assert theme.font_point_size == 16
    theme.set_font_scale(9.0)
    assert themed_app.settings.get_float(SYSTEM_ACTOR, "font_scale") == 1.5
    assert theme.font_point_size == 24
    # A new theme manager reads the saved setting.
    assert ThemeManager(themed_app.settings, SYSTEM_ACTOR).font_point_size == 24


def test_high_contrast_theme_changes_stylesheet(themed_app, qapp):
    theme = themed_app.theme
    theme.set_high_contrast(False)
    normal = qapp.styleSheet()
    assert "#f4f1ea" in normal
    theme.set_high_contrast(True)
    contrast = qapp.styleSheet()
    assert contrast != normal
    assert "#000000" in contrast
    assert themed_app.settings.get_bool(SYSTEM_ACTOR, "high_contrast") is True
    theme.set_high_contrast(False)
    assert qapp.styleSheet() == normal


def test_home_button_styling_scales_with_font_size(themed_app, qapp):
    theme = themed_app.theme
    theme.set_font_scale(1.0)
    assert "font-size: 18pt" in qapp.styleSheet()  # home buttons are base + 2
    theme.set_font_scale(1.5)
    assert "font-size: 26pt" in qapp.styleSheet()


# -- first-run setup -----------------------------------------------------
def test_first_run_wizard_creates_supervisor_and_folders(qtbot, context, qapp, tmp_path):
    context.theme.apply(qapp)
    app = qapp
    assert context.users.needs_setup() is True

    wizard = FirstRunWizard(context.config, context.users, context.settings, context.theme)
    qtbot.addWidget(wizard)
    wizard.show()
    assert wizard.step1_label.text() == t("setup_step_1")

    # The slider visibly resizes the interface (application font follows it).
    wizard.size_slider.setValue(150)
    assert context.theme.font_point_size == 24
    assert app.font().pointSize() == 24
    wizard.size_slider.setValue(125)
    assert app.font().pointSize() == 20

    qtbot.mouseClick(wizard.next_button, Qt.MouseButton.LeftButton)
    assert wizard.stack.currentIndex() == 1
    assert wizard.step2_label.text() == t("setup_step_2")

    archive_dir = tmp_path / "chosen archive"
    incoming_dir = tmp_path / "chosen scans"
    wizard.name_input.setText("Grace Supervisor")
    wizard.pin_input.setText("2468")
    wizard.confirm_input.setText("2468")
    wizard.archive_input.setText(str(archive_dir))
    wizard.incoming_input.setText(str(incoming_dir))

    with qtbot.waitSignal(wizard.finished, timeout=2000):
        qtbot.mouseClick(wizard.finish_button, Qt.MouseButton.LeftButton)

    assert archive_dir.is_dir()
    assert incoming_dir.is_dir()
    assert context.users.needs_setup() is False
    # The new supervisor can sign in with the chosen PIN.
    actor = context.users.sign_in("Grace Supervisor", "2468")
    assert actor.role == "supervisor"
    users = context.users.list_users(actor)
    assert [(u.name, u.role) for u in users] == [("Grace Supervisor", "supervisor")]
    assert context.settings.get(actor, "archive_root") == str(archive_dir)
    assert context.settings.get(actor, "incoming_folder") == str(incoming_dir)
    events = context.audit.list_events(actor)
    assert "create_user" in [e.action for e in events]


def test_first_run_wizard_rejects_bad_input_without_creating_a_user(qtbot, context, qapp):
    context.theme.apply(qapp)
    wizard = FirstRunWizard(context.config, context.users, context.settings, context.theme)
    qtbot.addWidget(wizard)
    wizard.show()
    qtbot.mouseClick(wizard.next_button, Qt.MouseButton.LeftButton)

    wizard.name_input.setText("Grace")
    wizard.pin_input.setText("12")
    wizard.confirm_input.setText("12")
    qtbot.mouseClick(wizard.finish_button, Qt.MouseButton.LeftButton)
    assert wizard.error_label.isVisible()
    assert wizard.error_label.text() == t("error_pin_format")
    assert context.users.needs_setup() is True

    wizard.pin_input.setText("2468")
    wizard.confirm_input.setText("1357")
    qtbot.mouseClick(wizard.finish_button, Qt.MouseButton.LeftButton)
    assert wizard.error_label.text() == t("error_pin_mismatch")
    assert context.users.needs_setup() is True


def test_no_first_run_when_a_user_exists(context, supervisor, qapp):
    context.theme.apply(qapp)
    assert context.users.needs_setup() is False
