"""Actor context, permission matrix and the ``@authorize`` decorator.

Every public service method carries ``@authorize(action)``. The decorator
looks the action up in one table, PERMISSIONS, and raises PermissionDenied
when the actor's role is not allowed. See specification section 16.6.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from app import strings
from app.errors import PermissionDenied, ValidationError

ROLES = ("operator", "supervisor", "system")


@dataclass(frozen=True)
class ActorContext:
    """Who is asking. user_id is None only for the system actor."""

    user_id: int | None
    name: str
    role: str  # 'operator', 'supervisor' or 'system'


SYSTEM_ACTOR = ActorContext(user_id=None, name="System", role="system")


def _row(operator: bool, supervisor: bool, system: bool) -> dict[str, bool]:
    return {"operator": operator, "supervisor": supervisor, "system": system}


# One row per action. Matches the permission matrix in specification 16.6.
PERMISSIONS: dict[str, dict[str, bool]] = {
    "import_documents": _row(True, True, True),
    "cancel_import_job": _row(True, True, False),
    "resume_unfinished_jobs": _row(False, True, True),
    "review_suggestions": _row(True, True, False),
    "split_document": _row(True, True, False),
    "reject_documents": _row(True, True, False),
    "approve_document": _row(False, True, False),
    "search_documents": _row(True, True, False),
    "export_documents": _row(True, True, False),
    "rebuild_search_index": _row(False, True, False),
    "register_letter_template": _row(False, True, False),
    "generate_letters": _row(True, True, True),
    "manage_connectors": _row(False, True, False),
    # Phase 8: Email Assist priority labels and draft replies.
    "prioritise_email": _row(False, True, True),
    # Phase 9: Ask for Help assistant and its document privacy switch.
    "ask_assistant": _row(True, True, False),
    "manage_ai_privacy": _row(False, True, False),
    # Phase 9 providers: provider, model names and the keyring-only API key.
    "manage_ai_settings": _row(False, True, False),
    "manage_automations": _row(False, True, False),
    "view_automation_runs": _row(True, True, False),
    "run_automations": _row(False, True, True),
    "manage_users": _row(False, True, False),
    "read_audit_log": _row(False, True, False),
    "run_retention": _row(False, True, False),
    # Phase 12: backup and restore of the database and the file store.
    "manage_backup": _row(False, True, False),
    # Phase 10: messy-folder reorganiser (part of splitting and reorganising).
    "reorganise_folder": _row(True, True, False),
    # Sign-out for a signed-in user (phase 11 harden).
    "sign_out": _row(True, True, False),
    # Phase 0 additions. The matrix in 16.6 does not name these; see
    # docs/ASSUMPTIONS.md.
    "view_jobs": _row(True, True, True),
    "read_settings": _row(True, True, True),
    "change_settings": _row(True, True, True),
    "record_audit": _row(True, True, True),
    "sign_in": _row(True, True, True),
    "check_first_run": _row(True, True, True),
    "complete_first_run": _row(True, True, True),
    # Phase 1 additions; see docs/ASSUMPTIONS.md.
    "verify_original": _row(True, True, True),
}

# Actions that may be called without an actor: sign-in and first-run setup
# happen before any user is signed in.
ANONYMOUS_ACTIONS = frozenset({"sign_in", "check_first_run", "complete_first_run"})


def check_permission(actor: ActorContext | None, action: str) -> None:
    """Raise PermissionDenied if the actor may not do the action."""
    if action not in PERMISSIONS:
        raise ValueError(f"Unknown permission action: {action!r}")
    if actor is None:
        if action in ANONYMOUS_ACTIONS:
            return
        raise PermissionDenied(strings.t("error_supervisor_required"))
    role = actor.role
    if role not in PERMISSIONS[action]:
        raise ValidationError(f"Unknown role: {role!r}")
    if role == "system" and actor.user_id is not None:
        raise PermissionDenied(strings.t("error_supervisor_required"))
    if not PERMISSIONS[action][role]:
        raise PermissionDenied(strings.t("error_supervisor_required"))


F = TypeVar("F", bound=Callable[..., Any])


def authorize(action: str) -> Callable[[F], F]:
    """Decorator: check the actor against PERMISSIONS[action] before the call."""

    def decorator(fn: F) -> F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            actor = kwargs.get("actor")
            if actor is None and len(args) > 1 and isinstance(args[1], ActorContext):
                actor = args[1]
            check_permission(actor, action)
            return fn(*args, **kwargs)

        wrapper.folio_action = action  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorator


def has_decorator(fn: Any) -> bool:
    return hasattr(fn, "folio_action")
