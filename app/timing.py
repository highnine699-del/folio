"""Startup timing check for service calls.

``install_slow_call_logging`` wraps the public methods of the services wired
at startup. A call that takes longer than one second logs its class and
method name with the elapsed seconds. Arguments, document text, question text
and secrets are never logged.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from typing import Any

logger = logging.getLogger("folio.timing")

SLOW_CALL_SECONDS = 1.0


def _public_method_names(cls: type) -> list[str]:
    names: set[str] = set()
    for base in cls.__mro__:
        for name, value in vars(base).items():
            if name.startswith("_"):
                continue
            if callable(value):
                names.add(name)
    return sorted(names)


def _timed(
    class_name: str,
    method_name: str,
    fn: Callable[..., Any],
    threshold: float,
) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            elapsed = time.perf_counter() - started
            if elapsed > threshold:
                logger.warning(
                    "Slow service call: %s.%s took %.2f s",
                    class_name,
                    method_name,
                    elapsed,
                )

    wrapper.__name__ = method_name
    wrapper.__qualname__ = f"{class_name}.{method_name}"
    wrapper.__doc__ = getattr(fn, "__doc__", None)
    action = getattr(fn, "folio_action", None)
    if action is not None:
        wrapper.folio_action = action  # type: ignore[attr-defined]
    return wrapper


def install_slow_call_logging(
    services: Iterable[Any], *, threshold: float = SLOW_CALL_SECONDS
) -> list[str]:
    """Wrap public service methods to log calls slower than ``threshold``."""
    wrapped: list[str] = []
    for service in services:
        if service is None or getattr(service, "_folio_timed", False):
            continue
        cls = type(service)
        for name in _public_method_names(cls):
            try:
                original = getattr(service, name)
            except Exception as exc:  # noqa: BLE001 - a broken attribute must not stop startup
                logger.debug("Timing skipped %s: %s", name, type(exc).__name__)
                continue
            if not callable(original):
                continue
            setattr(service, name, _timed(cls.__name__, name, original, threshold))
            wrapped.append(f"{cls.__name__}.{name}")
        try:
            service._folio_timed = True
        except Exception as exc:  # noqa: BLE001
            logger.debug("Timing marker failed: %s", type(exc).__name__)
    return wrapped
