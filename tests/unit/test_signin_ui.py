"""Sign-in screen tests: plain errors, lockout, good sign-in emits the actor."""

from __future__ import annotations

from PySide6.QtCore import Qt

from app import strings
from app.ui.screens.signin import SignInScreen
from app.ui.strings import t


def _fill(screen, name: str, pin: str) -> None:
    screen.name_input.setText(name)
    screen.pin_input.setText(pin)


def test_sign_in_screen_has_plain_fields_and_hint(qtbot, context, supervisor):
    screen = SignInScreen(context.users)
    qtbot.addWidget(screen)
    screen.show()
    assert screen.name_input.accessibleName() == t("signin_name")
    assert screen.pin_input.accessibleName() == t("signin_pin")
    assert screen.pin_input.echoMode() == screen.pin_input.EchoMode.Password
    assert screen.sign_in_button.text() == t("signin_button")
    assert screen.error_label.isVisible() is False


def test_wrong_pin_shows_plain_message_and_clears_pin(qtbot, context, supervisor):
    screen = SignInScreen(context.users)
    qtbot.addWidget(screen)
    screen.show()
    _fill(screen, "Ada Boss", "0000")
    qtbot.mouseClick(screen.sign_in_button, Qt.MouseButton.LeftButton)
    assert screen.error_label.isVisible() is True
    assert "4 tries left" in screen.error_label.text()
    assert screen.pin_input.text() == ""


def test_five_wrong_pins_lock_the_account_with_a_plain_message(qtbot, context, supervisor):
    screen = SignInScreen(context.users)
    qtbot.addWidget(screen)
    screen.show()
    _fill(screen, "Ada Boss", "0000")
    for _ in range(4):
        qtbot.mouseClick(screen.sign_in_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(screen.sign_in_button, Qt.MouseButton.LeftButton)
    assert "locked for 10 minutes" in screen.error_label.text()
    # Even the right PIN is refused while locked.
    _fill(screen, "Ada Boss", "2468")
    qtbot.mouseClick(screen.sign_in_button, Qt.MouseButton.LeftButton)
    assert "locked" in screen.error_label.text()


def test_good_pin_emits_the_actor(qtbot, context, supervisor):
    screen = SignInScreen(context.users)
    qtbot.addWidget(screen)
    screen.show()
    _fill(screen, "Ada Boss", "2468")
    with qtbot.waitSignal(screen.signed_in, timeout=2000) as blocker:
        qtbot.keyClick(screen.pin_input, Qt.Key.Key_Return)
    actor = blocker.args[0]
    assert actor.user_id == supervisor.id
    assert actor.name == "Ada Boss"
    assert actor.role == "supervisor"
    assert screen.error_label.isVisible() is False
    events = context.audit.list_events(actor)
    assert "sign_in" in [event.action for event in events]


def test_unknown_name_gets_the_same_plain_message(qtbot, context, supervisor):
    screen = SignInScreen(context.users)
    qtbot.addWidget(screen)
    screen.show()
    _fill(screen, "Nobody", "2468")
    qtbot.mouseClick(screen.sign_in_button, Qt.MouseButton.LeftButton)
    assert screen.error_label.text() == strings.t("error_pin_incorrect")


def test_no_local_session_actor_shortcut_remains(context, supervisor):
    assert not hasattr(context.users, "start_local_session")
    assert t("signin_heading") == "Sign in to Folio"
