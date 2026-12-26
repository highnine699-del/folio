"""Run screen service calls off the UI thread and collect their results.

Screens receive a ``tasks`` callable from the composition root (the same one
the Scan screen uses). Workers put results on a thread-safe queue; a Qt timer
drains the queue on the UI thread. When no ``tasks`` callable is available
(for simple tests), the worker runs inline and the queue is drained at once.
"""

from __future__ import annotations

import queue
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer


class UiTaskQueue(QObject):
    """Thread-safe result queue drained on the UI thread by a timer."""

    def __init__(
        self,
        parent: QObject | None,
        handler: Callable[[str, Any], None],
        *,
        interval_ms: int = 100,
    ) -> None:
        super().__init__(parent)
        self._handler = handler
        self._results: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.drain)
        self._timer.start()

    def put(self, kind: str, payload: Any = None) -> None:
        self._results.put((kind, payload))

    def drain(self) -> None:
        while True:
            try:
                kind, payload = self._results.get_nowait()
            except queue.Empty:
                break
            self._handler(kind, payload)


def submit(
    tasks: Callable[..., Any] | None, worker: Callable[..., Any], *args: Any
) -> None:
    """Start ``worker`` in the background, or inline when no tasks are wired."""
    if tasks is None:
        worker(*args)
    else:
        tasks(worker, *args)
