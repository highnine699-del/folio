"""Copy-safe diagnostics text for Settings and the unexpected-error dialog.

The text holds the version, the self-test result and the last 100 log lines.
It never holds document text, email text or secrets. Log lines are also
scrubbed for key-like values, tokens, emails and password fields as a second
line of defence.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app import __version__
from app.config import AppConfig, get_config

LOG_TAIL_LINES = 100

_SCRUBBERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"AIza[0-9A-Za-z_\-]{8,}"), "[removed-key]"),
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[removed-token]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1[removed-token]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|password|passwd|secret|token|pin)\b\s*[=:]\s*\S+"
        ),
        r"\1=[removed]",
    ),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[email]"),
)

logger = logging.getLogger("folio.diagnostics")


def scrub_line(line: str) -> str:
    """Remove key-like values, tokens and email addresses from one line."""
    text = str(line or "").rstrip("\r\n")
    for pattern, replacement in _SCRUBBERS:
        text = pattern.sub(replacement, text)
    return text


def read_log_tail(config: Any, limit: int = LOG_TAIL_LINES) -> list[str]:
    """Return the last ``limit`` lines of the Folio log, or an empty list."""
    path = getattr(config, "log_path", None)
    if path is None:
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return []
    clean = [scrub_line(line) for line in lines if line.strip()]
    return clean[-limit:]


def selftest_lines(config: Any) -> list[str]:
    """Run the self-test into a text list. Never raises."""
    try:
        from app.selftest import run_selftest

        lines: list[str] = []
        run_selftest([], data_root=config.data_root, out=lines.append)
        return lines
    except Exception as exc:  # noqa: BLE001 - diagnostics must never crash
        logger.debug("Self-test for diagnostics failed: %s", type(exc).__name__)
        return [f"Self-test could not run: {type(exc).__name__}"]


def build_diagnostics(config: AppConfig | None = None) -> str:
    """Build the clipboard text: version, self-test result, last log lines."""
    cfg = config if config is not None else get_config()
    parts: list[str] = [f"Folio version: {__version__}", "", "Self-test:"]
    parts.extend(selftest_lines(cfg))
    parts.extend(["", f"Last {LOG_TAIL_LINES} log lines:"])
    tail = read_log_tail(cfg, LOG_TAIL_LINES)
    if tail:
        parts.extend(tail)
    else:
        parts.append("No log file yet.")
    return "\n".join(parts) + "\n"
