"""Command line commands for Folio.

Only one command so far: ``folio rebuild-index --user NAME``. It signs the
supervisor in with their PIN and rebuilds the page search index from the
archived documents. No PIN is ever taken from the command line arguments.
"""

from __future__ import annotations

import getpass
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app import strings
from app.errors import FolioError
from app.main import build_context

USAGE_ARGS = ("--user", "-u")


def _parse_user(argv: list[str]) -> tuple[str | None, bool]:
    """Return (user, ok). ok is False when the arguments are not understood."""
    user: str | None = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in USAGE_ARGS:
            if index + 1 >= len(argv):
                return None, False
            user = argv[index + 1]
            index += 2
            continue
        if arg.startswith("--user="):
            user = arg.split("=", 1)[1]
            index += 1
            continue
        return None, False
    return user, True


def run_rebuild_index(
    argv: list[str],
    *,
    data_root: Path | str | None = None,
    pin_reader: Callable[[str], str] = getpass.getpass,
    input_fn: Callable[[str], str] = input,
    out: Callable[[str], Any] = print,
) -> int:
    """Rebuild the page search index. Returns 0 on success."""
    user, ok = _parse_user(list(argv))
    if not ok:
        out(strings.t("cli_rebuild_usage"))
        return 2
    if not user:
        user = input_fn(strings.t("cli_user_prompt")).strip()
    if not user:
        out(strings.t("cli_rebuild_usage"))
        return 2

    context = build_context(data_root)
    try:
        pin = pin_reader(strings.t("cli_pin_prompt"))
        try:
            actor = context.users.sign_in(user, pin)
        except FolioError as exc:
            out(exc.message)
            return 1
        if actor.role != "supervisor":
            out(strings.t("cli_rebuild_supervisor_only"))
            return 1
        try:
            count = context.search.rebuild_index(actor)
        except FolioError as exc:
            out(exc.message)
            return 1
        out(strings.t("cli_rebuild_done", count=count))
        return 0
    finally:
        context.close()
