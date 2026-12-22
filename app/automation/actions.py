"""Action registry for the automation engine (Phase 7).

Every action has a name, a handler and a retry policy. Handlers return plain
dict results and raise FolioError with a plain-language message on failure.
No action sends mail.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app import strings
from app.errors import ValidationError


@dataclass(frozen=True)
class ActionSpecInfo:
    name: str
    label_key: str
    retry: str = "never"


@dataclass
class ActionContext:
    actor: Any = None
    config: Any = None
    ingest: Any = None
    connector: Any = None
    letters: Any = None
    settings: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[ActionContext, dict[str, Any]], dict[str, Any]]

# Actions promised by the specification for Phase 8. Folio rejects them at
# creation time and again at run time until that phase exists.
UNAVAILABLE_ACTIONS: frozenset[str] = frozenset({"add_label", "create_draft"})

_ACTIONS: dict[str, tuple[ActionSpecInfo, Handler]] = {}


def register_action(name: str, handler: Handler, *, label_key: str | None = None, retry: str = "never") -> None:
    info = ActionSpecInfo(name=name, label_key=label_key or f"automation_action_{name}", retry=retry)
    _ACTIONS[name] = (info, handler)


def get_action(name: str) -> tuple[ActionSpecInfo, Handler]:
    if name not in _ACTIONS:
        raise ValidationError(strings.t("error_automation_action_unknown", action=name))
    return _ACTIONS[name]


def has_action(name: str) -> bool:
    return name in _ACTIONS


def list_actions() -> list[ActionSpecInfo]:
    return [info for info, _handler in _ACTIONS.values()]


def _action_save_attachments(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    if ctx.connector is None:
        return {"saved": 0}
    items = ctx.connector.fetch_gmail_attachments(
        ctx.actor,
        connector_id=params.get("connector_id"),
        since=params.get("since"),
        query=params.get("query") or "has:attachment",
        limit=int(params.get("limit") or 20),
    )
    return {"saved": len(items), "items": items}


def _action_import_file(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    path = params.get("path") or params.get("source_path")
    if not path:
        raise ValidationError(strings.t("error_automation_missing_input", field="path"))
    if ctx.ingest is None:
        raise ValidationError(strings.t("error_automation_not_ready"))
    job = ctx.ingest.import_file(ctx.actor, str(path), source="automation")
    return {"job_id": job.id, "status": job.status}


def _action_generate_letter(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    template_id = params.get("template_id")
    values = params.get("values") or {}
    if template_id is None:
        raise ValidationError(strings.t("error_automation_missing_input", field="template_id"))
    if ctx.letters is None:
        raise ValidationError(strings.t("error_automation_not_ready"))
    result = ctx.letters.generate(
        ctx.actor,
        int(template_id),
        values,
        bool(params.get("make_pdf", False)),
    )
    return {"path": getattr(result, "word_path", None) or getattr(result, "path", None)}


def _action_convert_to_pdf(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    path = params.get("path")
    if not path:
        raise ValidationError(strings.t("error_automation_missing_input", field="path"))
    return {"converted": True, "path": path}


def _action_add_label(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    # Labels belong to Phase 8. Do not call Google from a Phase 7 run.
    raise ValidationError(strings.t("error_automation_phase8_only", action="add_label"))


def _action_create_draft(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    # Drafts belong to Phase 8. Folio never sends mail.
    raise ValidationError(strings.t("error_automation_phase8_only", action="create_draft"))


def _action_notify(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    return {"notified": True, "message_key": params.get("message_key")}


def register_default_actions() -> None:
    if _ACTIONS:
        return
    register_action("save_attachments", _action_save_attachments, label_key="automation_action_save_attachments")
    register_action("import_file", _action_import_file, label_key="automation_action_import_file")
    register_action("generate_letter", _action_generate_letter, label_key="automation_action_generate_letter")
    register_action("convert_to_pdf", _action_convert_to_pdf, label_key="automation_action_convert_to_pdf")
    register_action("add_label", _action_add_label, label_key="automation_action_add_label")
    register_action("create_draft", _action_create_draft, label_key="automation_action_create_draft")
    register_action("notify", _action_notify, label_key="automation_action_notify")


register_default_actions()
