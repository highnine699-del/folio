"""Sign-out and idle-lock tests (Phase 11 harden)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from app import strings
from app.security.permissions import SYSTEM_ACTOR
from app.ui.idle import IdleLocker
from app.ui.main_window import MainWindow
from app.ui.screens.signin import SignInScreen


@pytest.fixture
def boss(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


@pytest.fixture
def operator(context, boss):
    context.users.create_user(boss, "Olu Operator", "operator", "1357")
    return context.users.sign_in("Olu Operator", "1357")


def test_sign_out_writes_admin_audit_row(context, boss):
    context.users.sign_out(boss)
    events = context.audit.list_events(boss)
    assert events[0].action == "sign_out"
    assert events[0].event_class == "admin"


def test_operator_can_sign_out_but_system_cannot(context, operator):
    context.users.sign_out(operator)
    from app.errors import PermissionDenied

    with pytest.raises(PermissionDenied):
        context.users.sign_out(SYSTEM_ACTOR)


def test_idle_locker_fires_and_stops(qtbot):
    locker = IdleLocker()
    with qtbot.waitSignal(locker.locked, timeout=3000):
        locker.start(0.002)  # 120 ms
    assert not locker.active


def test_idle_locker_off_for_zero(qtbot):
    locker = IdleLocker()
    locker.start(0)
    assert not locker.active
    locker.start(0.002)
    assert locker.active
    locker.stop()
    assert not locker.active


def test_signin_screen_shows_locked_hint(context):
    locked = SignInScreen(context.users, locked=True)
    normal = SignInScreen(context.users)
    labels_locked = [w.text() for w in locked.findChildren(type(locked.error_label))]
    labels_normal = [w.text() for w in normal.findChildren(type(normal.error_label))]
    assert strings.t("signin_locked_hint") in labels_locked
    assert strings.t("signin_locked_hint") not in labels_normal


def test_main_window_sign_out_button_emits(qtbot):
    window = MainWindow()
    with qtbot.waitSignal(window.sign_out_requested, timeout=1000):
        qtbot.mouseClick(window.home.sign_out_button, Qt.MouseButton.LeftButton)
