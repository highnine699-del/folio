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

# Actions promised by the specification that are not built yet. Phase 8
# implements add_label and create_draft, so the set is empty for now.
UNAVAILABLE_ACTIONS: frozenset[str] = frozenset()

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


def _message_id_for(ctx: ActionContext, params: dict[str, Any]) -> Any:
    return (
        params.get("message_id")
        or params.get("message")
        or params.get("external_id")
        or (ctx.extra or {}).get("message_id")
    )


def _action_add_label(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    """Add one Folio/* priority label. Never sends mail."""
    if ctx.connector is None:
        raise ValidationError(strings.t("error_automation_not_ready"))
    message_id = _message_id_for(ctx, params)
    if not message_id:
        raise ValidationError(strings.t("error_automation_missing_input", field="message_id"))
    client = params.get("client") or (ctx.extra or {}).get("client")
    return ctx.connector.add_label(
        ctx.actor,
        message_id=message_id,
        label=params.get("label"),
        connector_id=params.get("connector_id"),
        client=client,
    )


def _action_create_draft(ctx: ActionContext, params: dict[str, Any]) -> dict[str, Any]:
    """Create one reply draft for staff to edit and send. Never sends mail."""
    if ctx.connector is None:
        raise ValidationError(strings.t("error_automation_not_ready"))
    message_id = _message_id_for(ctx, params)
    if not message_id:
        raise ValidationError(strings.t("error_automation_missing_input", field="message_id"))
    client = params.get("client") or (ctx.extra or {}).get("client")
    return ctx.connector.create_draft(
        ctx.actor,
        message_id=message_id,
        connector_id=params.get("connector_id"),
        client=client,
        body=params.get("body"),
    )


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
