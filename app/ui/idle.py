"""Idle lock: ask for the PIN again after a period with no use.

The screen timer restarts on a mouse click, a key press or a wheel scroll.
When the timer runs out the ``locked`` signal fires once and the window is
put back on the sign-in screen. A lock time of 0 (or less) turns it off.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

IDLE_EVENTS = frozenset(
    {
        QEvent.Type.MouseButtonPress,
        QEvent.Type.KeyPress,
        QEvent.Type.Wheel,
        QEvent.Type.TouchBegin,
    }
)


class IdleLocker(QObject):
    locked = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_timeout)
        self._active = False
        self._installed = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self, minutes: float) -> None:
        """Start watching for idle time. Zero or less turns the lock off."""
        self.stop()
        try:
            interval_ms = int(float(minutes) * 60_000)
        except (TypeError, ValueError):
            interval_ms = 0
        if interval_ms <= 0:
            return
        app = QApplication.instance()
        if app is not None and not self._installed:
            app.installEventFilter(self)
            self._installed = True
        self._active = True
        self._timer.start(interval_ms)

    def stop(self) -> None:
        self._active = False
        self._timer.stop()

    def reset(self) -> None:
        if self._active and self._timer.isActive():
            self._timer.start()

    def eventFilter(self, watched, event) -> bool:
        if self._active and event.type() in IDLE_EVENTS:
            self.reset()
        return False

    def _on_timeout(self) -> None:
        if not self._active:
            return
        self._active = False
        self.locked.emit()
