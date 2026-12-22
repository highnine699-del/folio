"""Pydantic workflow schema for Folio automations (Phase 7).

A workflow is trigger + optional conditions + actions. Unknown extra keys are
kept so older/newer workflow JSON still loads, but the trigger type and action
types are checked against the registry before a run.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

TRIGGER_TYPES = (
    "schedule",
    "new_file",
    "new_email_attachment",
    "new_form_response",
)

# Triggers that need a capability Folio does not have yet.
UNAVAILABLE_TRIGGERS: frozenset[str] = frozenset({"new_form_response"})
AVAILABLE_TRIGGER_TYPES = tuple(t for t in TRIGGER_TYPES if t not in UNAVAILABLE_TRIGGERS)


class TriggerSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str
    interval_minutes: int | None = None
    interval_hours: int | None = None
    folder: str | None = None
    query: str | None = None
    since: str | None = None
    cron: str | None = None

    @field_validator("type")
    @classmethod
    def _known_trigger(cls, value: str) -> str:
        if value not in TRIGGER_TYPES:
            raise ValueError(f"Unknown trigger type: {value!r}")
        return value


class ActionSpec(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str
    retry: str = "never"
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def _named_action(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("An action needs a type")
        return value.strip()


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    trigger: TriggerSpec
    conditions: list[dict[str, Any]] | dict[str, Any] | None = None
    actions: list[ActionSpec] = Field(default_factory=list)
    schedule: str | None = None
    enabled: bool = False

    @field_validator("actions")
    @classmethod
    def _at_least_one_action(cls, value: list[ActionSpec]) -> list[ActionSpec]:
        if not value:
            raise ValueError("An automation needs at least one action")
        return value


def parse_workflow(raw: Any) -> WorkflowDefinition:
    """Validate workflow JSON (dict or JSON text) into a WorkflowDefinition."""
    import json

    if isinstance(raw, str):
        raw = json.loads(raw)
    if isinstance(raw, WorkflowDefinition):
        return raw
    return WorkflowDefinition.model_validate(raw or {})
