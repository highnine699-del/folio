"""Automation engine for Folio (Phase 7).

Workflow schema, action registry, runner and APScheduler wiring.
"""

from __future__ import annotations

from app.automation.actions import ActionContext, get_action, list_actions, register_action
from app.automation.runner import AutomationRunner, RunResult
from app.automation.scheduler import AutomationScheduler
from app.automation.schema import WorkflowDefinition, parse_workflow

__all__ = [
    "ActionContext",
    "AutomationRunner",
    "AutomationScheduler",
    "RunResult",
    "WorkflowDefinition",
    "get_action",
    "list_actions",
    "parse_workflow",
    "register_action",
]
