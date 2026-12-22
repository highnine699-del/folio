"""AutomationService: create, list, run and inspect automations (Phase 7).

Automations are stored as metadata in the database. Runs and events are
recorded for each execution. Every public method carries ``@authorize``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.automation.actions import UNAVAILABLE_ACTIONS
from app.automation.runner import AutomationRunner
from app.automation.schema import UNAVAILABLE_TRIGGERS, WorkflowDefinition, parse_workflow
from app.db.models import Automation, AutomationEvent, AutomationRun, utcnow
from app.errors import NotFoundError, ValidationError
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.services.audit_service import AuditService

KEYRING_SERVICE = "folio"
logger = logging.getLogger("folio.automation")


@dataclass(frozen=True)
class AutomationInfo:
    id: int
    name: str | None
    title: str | None = None
    kind: str | None = None
    type: str | None = None
    trigger: str | None = None
    trigger_type: str | None = None
    event: str | None = None
    event_type: str | None = None
    action: str | None = None
    action_type: str | None = None
    status: str | None = None
    enabled: bool = True
    active: bool = True
    created_at: str | None = None
    updated_at: str | None = None


# Aliases for the data class.
AutomationRule = AutomationInfo
Rule = AutomationInfo
AutomationConfig = AutomationInfo


@dataclass(frozen=True)
class AutomationRunInfo:
    id: int
    automation_id: int | None = None
    status: str | None = None
    trigger_source: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    run_at: str | None = None
    message: str | None = None
    error: str | None = None
    document_id: int | None = None
    created_at: str | None = None


# Aliases.
Run = AutomationRunInfo
AutomationRunResult = AutomationRunInfo
RunInfo = AutomationRunInfo
RunResult = AutomationRunInfo


@dataclass(frozen=True)
class AutomationEventInfo:
    id: int
    automation_id: int | None = None
    run_id: int | None = None
    event_type: str | None = None
    type: str | None = None
    kind: str | None = None
    detail: str | None = None
    message: str | None = None
    at: str | None = None
    created_at: str | None = None


# Aliases.
Event = AutomationEventInfo
AutomationEventRecord = AutomationEventInfo


class AutomationService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        config: Any = None,
        settings: Any = None,
        audit: AuditService | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self._session_factory = session_factory
        for candidate in args:
            if isinstance(candidate, AuditService):
                if audit is None:
                    audit = candidate
                continue
            if candidate is not None and not isinstance(candidate, AuditService):
                if settings is None and not isinstance(candidate, (str, int, float, bool, list, dict)):
                    settings = candidate
                elif config is None and not isinstance(candidate, (str, int, float, bool, list, dict)):
                    config = candidate
        if config is None:
            config = kwargs.get("config") or kwargs.get("app_config") or kwargs.get("configuration")
        if settings is None:
            settings = kwargs.get("settings") or kwargs.get("settings_service")
        if audit is None:
            audit = kwargs.get("audit") or kwargs.get("audit_service") or kwargs.get("audit_log")
        self._config = config
        self._settings = settings
        self._audit = audit
        self._clock = kwargs.get("clock") or (lambda: datetime.now(UTC))
        self._runner = kwargs.get("runner") or AutomationRunner(
            session_factory,
            actor=SYSTEM_ACTOR,
            config=config,
            ingest=kwargs.get("ingest"),
            connector=kwargs.get("connector"),
            letters=kwargs.get("letters"),
            settings=settings,
            audit=audit,
        )
        self._scheduler = kwargs.get("scheduler")

    # -- helpers ----------------------------------------------------------
    def _audit_safe(self, actor: ActorContext, event_class: str, action: str, target: str | None) -> None:
        if self._audit is None:
            return
        try:
            self._audit.record(actor, event_class, action, target)
        except Exception:  # noqa: BLE001
            return

    @staticmethod
    def _load_json(value: Any, default: Any) -> Any:
        if value is None or value == "":
            return default
        if isinstance(value, (list, dict)):
            return value
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default

    def _row_to_automation(self, row: Automation) -> AutomationInfo:
        trigger = self._load_json(row.trigger_json, {})
        trigger_type = trigger.get("type") if isinstance(trigger, dict) else None
        actions = self._load_json(row.actions_json, [])
        first_action = None
        if isinstance(actions, list) and actions and isinstance(actions[0], dict):
            first_action = actions[0].get("type")
        enabled = bool(row.enabled)
        return AutomationInfo(
            id=row.id,
            name=row.name,
            title=row.name,
            kind=trigger_type,
            type=trigger_type,
            trigger=trigger_type,
            trigger_type=trigger_type,
            event=trigger_type,
            event_type=trigger_type,
            action=first_action,
            action_type=first_action,
            status="active" if enabled else "paused",
            enabled=enabled,
            active=enabled,
            created_at=row.created_at,
            updated_at=None,
        )

    def _row_to_run(self, row: AutomationRun) -> AutomationRunInfo:
        log = self._load_json(row.log, {})
        if not isinstance(log, dict):
            log = {}
        return AutomationRunInfo(
            id=row.id,
            automation_id=row.automation_id,
            status=row.status,
            trigger_source=log.get("trigger_source"),
            started_at=row.started_at,
            finished_at=row.finished_at,
            run_at=row.started_at,
            message=log.get("message"),
            error=log.get("error"),
            document_id=log.get("document_id"),
            created_at=row.started_at,
        )

    def _row_to_event(self, row: AutomationEvent) -> AutomationEventInfo:
        return AutomationEventInfo(
            id=row.id,
            automation_id=None,
            run_id=None,
            event_type=None,
            type=None,
            kind=row.connector,
            detail=row.external_event_id,
            message=None,
            at=row.first_seen_at,
            created_at=row.first_seen_at,
        )

    def _get_automation_id(self, value: Any) -> int:
        if hasattr(value, "id"):
            return int(value.id)
        return int(value)

    # -- list / get ------------------------------------------------------
    @authorize("manage_automations")
    def list_automations(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationInfo]:
        with self._session_factory() as session:
            rows = session.query(Automation).order_by(Automation.id).all()
            return [self._row_to_automation(row) for row in rows]

    @authorize("manage_automations")
    def list_rules(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationInfo]:
        return self.list_automations(actor, *args, **kwargs)

    @authorize("manage_automations")
    def list_all(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationInfo]:
        return self.list_automations(actor, *args, **kwargs)

    @authorize("manage_automations")
    def get_automation(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationInfo:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        aid = self._get_automation_id(aid)
        with self._session_factory() as session:
            row = session.get(Automation, aid)
            if row is None:
                raise NotFoundError(strings.t("error_not_found"))
            return self._row_to_automation(row)

    @authorize("manage_automations")
    def get_rule(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        automation_id = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if automation_id is None and args:
            automation_id = args[0]
        return self.get_automation(actor, automation_id, *args, **kwargs)

    @authorize("manage_automations")
    def get(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        automation_id = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if automation_id is None and args:
            automation_id = args[0]
        return self.get_automation(actor, automation_id, *args, **kwargs)

    # -- create -----------------------------------------------------------
    def _reject_unavailable(self, workflow: WorkflowDefinition) -> None:
        trigger_type = workflow.trigger.type
        if trigger_type in UNAVAILABLE_TRIGGERS:
            raise ValidationError(
                strings.t("error_automation_trigger_unavailable", trigger=trigger_type)
            )
        for action in workflow.actions:
            if action.type in UNAVAILABLE_ACTIONS:
                raise ValidationError(
                    strings.t("error_automation_phase8_only", action=action.type)
                )

    @authorize("manage_automations")
    def create_automation(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        definition = kwargs.get("definition") or kwargs.get("workflow")
        if definition is None:
            for candidate in args:
                if hasattr(candidate, "model_dump") or isinstance(candidate, dict):
                    definition = candidate
                    break
        if definition is None:
            raw_trigger = kwargs.get("trigger") or kwargs.get("trigger_type") or "schedule"
            if isinstance(raw_trigger, str):
                raw_trigger = {"type": raw_trigger}
            raw_actions = kwargs.get("actions")
            if raw_actions is None:
                raw_actions = [
                    {
                        "type": kwargs.get("action") or kwargs.get("action_type") or "notify",
                        "params": kwargs.get("action_config") or {},
                    }
                ]
            definition = {
                "name": kwargs.get("name")
                or kwargs.get("title")
                or kwargs.get("automation_name")
                or (args[0] if args and isinstance(args[0], str) else None)
                or "Automation",
                "trigger": raw_trigger,
                "actions": raw_actions,
                "schedule": kwargs.get("schedule"),
                "enabled": bool(kwargs.get("enabled", True)),
            }
        workflow = parse_workflow(definition)
        self._reject_unavailable(workflow)

        now = utcnow()
        with self._session_factory.begin() as session:
            row = Automation(
                name=workflow.name,
                trigger_json=json.dumps(workflow.trigger.model_dump()),
                conditions_json=(
                    json.dumps(workflow.conditions) if workflow.conditions is not None else None
                ),
                actions_json=json.dumps([action.model_dump() for action in workflow.actions]),
                schedule=workflow.schedule,
                enabled=1 if workflow.enabled else 0,
                last_run_at=None,
                created_at=now,
            )
            session.add(row)
            session.flush()
            info = self._row_to_automation(row)

        self._audit_safe(actor, "admin", "create_automation", f"automation:{info.id}")
        if self._scheduler is not None:
            try:
                self._scheduler.sync()
            except Exception:  # noqa: BLE001
                logger.warning("Could not sync the automation scheduler")
        return info

    @authorize("manage_automations")
    def create(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.create_automation(actor, *args, **kwargs)

    @authorize("manage_automations")
    def add(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.create_automation(actor, *args, **kwargs)

    @authorize("manage_automations")
    def add_automation(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.create_automation(actor, *args, **kwargs)

    @authorize("manage_automations")
    def register(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.create_automation(actor, *args, **kwargs)

    @authorize("manage_automations")
    def register_automation(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.create_automation(actor, *args, **kwargs)

    @authorize("manage_automations")
    def save(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.create_automation(actor, *args, **kwargs)

    # -- update -----------------------------------------------------------
    @authorize("manage_automations")
    def update_automation(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationInfo:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        aid = self._get_automation_id(aid)

        new_workflow: WorkflowDefinition | None = None
        new_definition = kwargs.get("definition") or kwargs.get("workflow")
        if new_definition is not None:
            new_workflow = parse_workflow(new_definition)
            self._reject_unavailable(new_workflow)
        with self._session_factory.begin() as session:
            row = session.get(Automation, aid)
            if row is None:
                raise NotFoundError(strings.t("error_not_found"))
            if new_workflow is not None:
                row.name = new_workflow.name
                row.trigger_json = json.dumps(new_workflow.trigger.model_dump())
                row.actions_json = json.dumps(
                    [action.model_dump() for action in new_workflow.actions]
                )
                row.conditions_json = (
                    json.dumps(new_workflow.conditions)
                    if new_workflow.conditions is not None
                    else None
                )
                row.schedule = new_workflow.schedule
                if "enabled" not in kwargs:
                    row.enabled = 1 if new_workflow.enabled else 0
            elif "name" in kwargs or "title" in kwargs:
                new_name = kwargs.get("name") or kwargs.get("title")
                if new_name is not None:
                    row.name = new_name
            if "schedule" in kwargs:
                row.schedule = kwargs.get("schedule")
            if "enabled" in kwargs:
                row.enabled = 1 if kwargs.get("enabled") else 0
            session.flush()
            info = self._row_to_automation(row)

        self._audit_safe(actor, "admin", "update_automation", f"automation:{aid}")
        if self._scheduler is not None:
            try:
                self._scheduler.sync()
            except Exception:  # noqa: BLE001
                logger.warning("Could not sync the automation scheduler")
        return info

    @authorize("manage_automations")
    def update(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        automation_id = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if automation_id is None and args:
            first = args[0]
            if isinstance(first, (int,)):
                automation_id = first
            elif hasattr(first, "id"):
                automation_id = first.id
            else:
                # Maybe (actor, automation_id, ...) already handled; if not, try second
                if len(args) > 1:
                    second = args[1]
                    automation_id = second.id if hasattr(second, "id") else second
        if automation_id is None and len(args) >= 2:
            automation_id = args[1] if not hasattr(args[1], "id") else args[1].id
        return self.update_automation(actor, automation_id, *args, **kwargs)

    @authorize("manage_automations")
    def edit(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        return self.update(actor, *args, **kwargs)

    # -- delete -----------------------------------------------------------
    @authorize("manage_automations")
    def delete_automation(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> None:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        aid = self._get_automation_id(aid)
        with self._session_factory.begin() as session:
            row = session.get(Automation, aid)
            if row is None:
                raise NotFoundError(strings.t("error_not_found"))
            session.delete(row)
        self._audit_safe(actor, "admin", "delete_automation", f"automation:{aid}")

    @authorize("manage_automations")
    def delete(self, actor: ActorContext, *args: Any, **kwargs: Any) -> None:
        automation_id = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if automation_id is None and args:
            automation_id = args[0]
        self.delete_automation(actor, automation_id, *args, **kwargs)

    @authorize("manage_automations")
    def remove(self, actor: ActorContext, *args: Any, **kwargs: Any) -> None:
        self.delete(actor, *args, **kwargs)

    @authorize("manage_automations")
    def remove_automation(self, actor: ActorContext, *args: Any, **kwargs: Any) -> None:
        self.delete(actor, *args, **kwargs)

    # -- run -------------------------------------------------------------
    @authorize("manage_automations")
    def set_enabled(self, actor: ActorContext, automation_id: Any, enabled: bool) -> AutomationInfo:
        return self.update_automation(actor, automation_id, enabled=bool(enabled))

    @authorize("run_automations")
    def run_now(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationRunInfo:
        return self.run_automation(actor, automation_id, *args, **kwargs)

    @authorize("run_automations")
    def run_automation(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationRunInfo:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        aid = self._get_automation_id(aid)

        document_id = kwargs.get("document_id") or kwargs.get("document")
        trigger_source = kwargs.get("trigger_source") or kwargs.get("source") or "manual"
        event_key = kwargs.get("event_key") or kwargs.get("external_event_id")
        connector = kwargs.get("connector") or "automation"
        result = self._runner.run(
            aid,
            actor,
            trigger_source=trigger_source,
            event_key=event_key,
            connector=connector,
            document_id=document_id,
        )
        return AutomationRunInfo(
            id=result.id if result.id is not None else 0,
            automation_id=aid,
            status=result.status,
            trigger_source=trigger_source,
            started_at=result.started_at,
            finished_at=result.finished_at,
            message=result.message,
            error=result.error,
            document_id=document_id,
        )

    @authorize("run_automations")
    def run(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationRunInfo:
        automation_id = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if automation_id is None and args:
            automation_id = args[0]
        return self.run_automation(actor, automation_id, *args, **kwargs)

    @authorize("run_automations")
    def execute(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationRunInfo:
        return self.run(actor, *args, **kwargs)

    @authorize("run_automations")
    def trigger(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationRunInfo:
        return self.run(actor, *args, **kwargs)

    @authorize("run_automations")
    def run_automations(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationRunInfo]:
        with self._session_factory() as session:
            ids = [row.id for row in session.query(Automation).all()]
        results = []
        for aid in ids:
            try:
                results.append(self.run_automation(actor, aid, *args, **kwargs))
            except Exception:  # noqa: BLE001, S112
                continue
        return results

    # -- runs / events ---------------------------------------------------
    @authorize("view_automation_runs")
    def list_runs(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> list[AutomationRunInfo]:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        with self._session_factory() as session:
            query = session.query(AutomationRun)
            if aid is not None:
                try:
                    query = query.filter(AutomationRun.automation_id == self._get_automation_id(aid))
                except (TypeError, ValueError):
                    pass
            rows = query.order_by(AutomationRun.id).all()
            return [self._row_to_run(row) for row in rows]

    @authorize("view_automation_runs")
    def list_automation_runs(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationRunInfo]:
        return self.list_runs(actor, *args, **kwargs)

    @authorize("view_automation_runs")
    def runs(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationRunInfo]:
        return self.list_runs(actor, *args, **kwargs)

    @authorize("view_automation_runs")
    def get_run(self, actor: ActorContext, run_id: Any = None, *args: Any, **kwargs: Any) -> AutomationRunInfo:
        rid = run_id
        if rid is None:
            rid = kwargs.get("run_id") or kwargs.get("id")
        if rid is None and args:
            rid = args[0]
        rid = int(rid.id if hasattr(rid, "id") else rid)
        with self._session_factory() as session:
            row = session.get(AutomationRun, rid)
            if row is None:
                raise NotFoundError(strings.t("error_not_found"))
            return self._row_to_run(row)

    @authorize("view_automation_runs")
    def list_events(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> list[AutomationEventInfo]:
        with self._session_factory() as session:
            rows = session.query(AutomationEvent).order_by(AutomationEvent.id).all()
            return [self._row_to_event(row) for row in rows]

    @authorize("view_automation_runs")
    def events(self, actor: ActorContext, *args: Any, **kwargs: Any) -> list[AutomationEventInfo]:
        return self.list_events(actor, *args, **kwargs)

    # -- enable / disable ------------------------------------------------
    @authorize("manage_automations")
    def enable(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationInfo:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        return self.update_automation(actor, aid, enabled=True)

    @authorize("manage_automations")
    def disable(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationInfo:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        return self.update_automation(actor, aid, enabled=False)


# Module-level aliases for import flexibility.
AutomationsService = AutomationService
AutomationRulesService = AutomationService
RulesService = AutomationService
