"""Command line commands for Folio.

Commands: ``folio rebuild-index --user NAME``, ``folio backup [--user NAME]
[--dest FOLDER]`` and ``folio restore --source BACKUP_FILE [--target FOLDER]
[--user NAME]``. Each one signs a supervisor in with their PIN. No PIN is ever
taken from the command line arguments.
"""

from __future__ import annotations

import getpass
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app import strings
from app.config import get_config
from app.db.session import open_database
from app.errors import FolioError
from app.main import build_context
from app.security.permissions import ActorContext
from app.services.audit_service import AuditService
from app.services.backup_service import restore_backup_files, verify_backup_archive
from app.services.settings_service import SettingsService
from app.services.user_service import UserService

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


def _parse_options(
    argv: list[str], flags: dict[str, str]
) -> tuple[dict[str, str] | None, bool]:
    """Parse ``--name VALUE`` and ``--name=VALUE`` pairs. Return (values, ok)."""
    values: dict[str, str] = {}
    index = 0
    while index < len(argv):
        arg = argv[index]
        matched = False
        for flag, key in flags.items():
            if arg == flag:
                if index + 1 >= len(argv):
                    return None, False
                values[key] = argv[index + 1]
                index += 2
                matched = True
                break
            if arg.startswith(flag + "="):
                values[key] = arg.split("=", 1)[1]
                index += 1
                matched = True
                break
        if not matched:
            return None, False
    return values, True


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


def run_backup(
    argv: list[str],
    *,
    data_root: Path | str | None = None,
    pin_reader: Callable[[str], str] = getpass.getpass,
    input_fn: Callable[[str], str] = input,
    out: Callable[[str], Any] = print,
) -> int:
    """Make one verified backup zip. Returns 0 on success."""
    options, ok = _parse_options(
        list(argv),
        {"--user": "user", "-u": "user", "--dest": "dest", "-d": "dest"},
    )
    if not ok or options is None:
        out(strings.t("cli_backup_usage"))
        return 2
    user = options.get("user", "").strip()
    if not user:
        user = input_fn(strings.t("cli_user_prompt")).strip()
    if not user:
        out(strings.t("cli_backup_usage"))
        return 2
    destination = Path(
        options.get("dest") or (Path.home() / "Folio Backups")
    ).expanduser()

    context = build_context(data_root)
    try:
        pin = pin_reader(strings.t("cli_pin_prompt"))
        try:
            actor = context.users.sign_in(user, pin)
        except FolioError as exc:
            out(exc.message)
            return 1
        if actor.role != "supervisor":
            out(strings.t("cli_backup_supervisor_only"))
            return 1
        try:
            info = context.backup.create_backup(actor, destination)
        except FolioError as exc:
            out(exc.message)
            return 1
        out(strings.t("cli_backup_done", path=info.path, files=info.file_count))
        return 0
    finally:
        context.close()


def _backup_supervisor(staging: Path, user: str, pin: str) -> ActorContext:
    """Sign in against the database inside a verified backup copy."""
    db = open_database(staging / "db" / "folio.db", migrate=False)
    try:
        factory = db.session_factory
        settings = SettingsService(factory)
        audit = AuditService(factory)
        users = UserService(factory, settings, audit)
        return users.sign_in(user, pin)
    finally:
        db.close()


def run_restore(
    argv: list[str],
    *,
    data_root: Path | str | None = None,
    pin_reader: Callable[[str], str] = getpass.getpass,
    input_fn: Callable[[str], str] = input,
    out: Callable[[str], Any] = print,
) -> int:
    """Restore one backup into an empty data folder. Returns 0 on success."""
    options, ok = _parse_options(
        list(argv),
        {
            "--user": "user",
            "-u": "user",
            "--source": "source",
            "-s": "source",
            "--target": "target",
            "-t": "target",
        },
    )
    if not ok or options is None:
        out(strings.t("cli_restore_usage"))
        return 2
    source_text = options.get("source", "").strip()
    if not source_text:
        out(strings.t("cli_restore_usage"))
        return 2
    source = Path(source_text).expanduser()
    if options.get("target"):
        target = Path(options["target"]).expanduser()
    else:
        target = get_config(data_root).data_root
    if not source.is_file():
        out(strings.t("error_backup_missing"))
        return 1

    staging = Path(tempfile.mkdtemp(prefix="folio-restore-check-"))
    try:
        try:
            verify_backup_archive(source, staging)
        except FolioError as exc:
            out(exc.message)
            return 1
        user = options.get("user", "").strip()
        if not user:
            user = input_fn(strings.t("cli_user_prompt")).strip()
        if not user:
            out(strings.t("cli_restore_usage"))
            return 2
        pin = pin_reader(strings.t("cli_pin_prompt"))
        try:
            actor = _backup_supervisor(staging, user, pin)
        except FolioError as exc:
            out(exc.message)
            return 1
        if actor.role != "supervisor":
            out(strings.t("cli_restore_supervisor_only"))
            return 1
        try:
            info = restore_backup_files(source, target, restored_by=actor.name)
        except FolioError as exc:
            out(exc.message)
            return 1
        out(
            strings.t(
                "cli_restore_done",
                path=str(target),
                documents=info.documents,
                files=info.file_count,
            )
        )
        return 0
    finally:
        shutil.rmtree(staging, ignore_errors=True)
