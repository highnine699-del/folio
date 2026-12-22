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
from app.automation.runner import AutomationRunner
from app.automation.schema import WorkflowDefinition, parse_workflow
from app.db.models import Automation, AutomationEvent, AutomationRun, utcnow
from app.errors import NotFoundError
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

    def _row_to_automation(self, row: Automation) -> AutomationInfo:
        enabled = getattr(row, "enabled", None)
        if enabled is None:
            enabled = getattr(row, "is_enabled", None)
        if enabled is None:
            enabled = getattr(row, "active", None)
        if enabled is None:
            enabled = getattr(row, "is_active", None)
        if enabled is None:
            enabled = 1
        active = getattr(row, "active", None)
        if active is None:
            active = getattr(row, "is_active", None)
        if active is None:
            active = enabled
        return AutomationInfo(
            id=row.id,
            name=getattr(row, "name", None) or getattr(row, "title", None),
            title=getattr(row, "title", None),
            kind=getattr(row, "kind", None) or getattr(row, "type", None),
            type=getattr(row, "type", None),
            trigger=getattr(row, "trigger", None) or getattr(row, "trigger_type", None),
            trigger_type=getattr(row, "trigger_type", None),
            event=getattr(row, "event", None) or getattr(row, "event_type", None),
            event_type=getattr(row, "event_type", None),
            action=getattr(row, "action", None) or getattr(row, "action_type", None),
            action_type=getattr(row, "action_type", None),
            status=getattr(row, "status", None),
            enabled=bool(enabled),
            active=bool(active),
            created_at=getattr(row, "created_at", None),
            updated_at=getattr(row, "updated_at", None),
        )

    def _row_to_run(self, row: AutomationRun) -> AutomationRunInfo:
        return AutomationRunInfo(
            id=row.id,
            automation_id=getattr(row, "automation_id", None),
            status=getattr(row, "status", None),
            trigger_source=getattr(row, "trigger_source", None),
            started_at=getattr(row, "started_at", None),
            finished_at=getattr(row, "finished_at", None),
            run_at=getattr(row, "run_at", None),
            message=getattr(row, "message", None),
            error=getattr(row, "error", None),
            document_id=getattr(row, "document_id", None),
            created_at=getattr(row, "created_at", None),
        )

    def _row_to_event(self, row: AutomationEvent) -> AutomationEventInfo:
        return AutomationEventInfo(
            id=row.id,
            automation_id=getattr(row, "automation_id", None),
            run_id=getattr(row, "run_id", None),
            event_type=getattr(row, "event_type", None) or getattr(row, "type", None),
            type=getattr(row, "type", None),
            kind=getattr(row, "kind", None),
            detail=getattr(row, "detail", None),
            message=getattr(row, "message", None),
            at=getattr(row, "at", None),
            created_at=getattr(row, "created_at", None),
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
    @authorize("manage_automations")
    def create_automation(self, actor: ActorContext, *args: Any, **kwargs: Any) -> AutomationInfo:
        definition = kwargs.get("definition") or kwargs.get("workflow")
        if definition is None:
            for candidate in args:
                if hasattr(candidate, "model_dump") or isinstance(candidate, dict):
                    definition = candidate
                    break
        workflow: WorkflowDefinition | None = None
        if definition is not None:
            workflow = parse_workflow(definition)
            name = workflow.name
            trigger_json = json.dumps(workflow.trigger.model_dump())
            actions_json = json.dumps([action.model_dump() for action in workflow.actions])
            kwargs = dict(kwargs)
            kwargs.setdefault("trigger", workflow.trigger.type)
            kwargs.setdefault("trigger_type", workflow.trigger.type)
            kwargs.setdefault("action", workflow.actions[0].type)
            kwargs.setdefault("action_type", workflow.actions[0].type)
            kwargs.setdefault("enabled", workflow.enabled)
            kwargs["trigger_json"] = trigger_json
            kwargs["actions_json"] = actions_json
            if workflow.conditions is not None:
                kwargs["conditions_json"] = json.dumps(workflow.conditions)
            if workflow.schedule is not None:
                kwargs["schedule"] = workflow.schedule
        else:
            name = (
                kwargs.get("name")
                or kwargs.get("title")
                or kwargs.get("automation_name")
                or (args[0] if args and isinstance(args[0], str) else None)
                or "Automation"
            )
        kind = kwargs.get("kind") or kwargs.get("type") or kwargs.get("automation_type")
        trigger = kwargs.get("trigger") or kwargs.get("trigger_type") or kwargs.get("event") or kwargs.get("event_type")
        trigger_type = kwargs.get("trigger_type") or kwargs.get("trigger")
        event = kwargs.get("event") or kwargs.get("event_type")
        event_type = kwargs.get("event_type") or kwargs.get("event")
        action = kwargs.get("action") or kwargs.get("action_type")
        action_type = kwargs.get("action_type") or kwargs.get("action")
        status = kwargs.get("status") or "active"
        config_json = kwargs.get("config_json") or kwargs.get("config")
        if isinstance(config_json, (dict, list)):
            config_json = json.dumps(config_json)
        enabled = kwargs.get("enabled", True)
        active = kwargs.get("active", True)

        now = utcnow()
        with self._session_factory.begin() as session:
            row = Automation(
                name=name,
                title=kwargs.get("title") or name,
                kind=kind,
                type=kind,
                trigger=trigger,
                trigger_type=trigger_type,
                event=event,
                event_type=event_type,
                trigger_json=kwargs.get("trigger_json"),
                actions_json=kwargs.get("actions_json"),
                condition=kwargs.get("condition"),
                conditions=kwargs.get("conditions"),
                conditions_json=kwargs.get("conditions_json"),
                filter=kwargs.get("filter"),
                filters=kwargs.get("filters"),
                filters_json=kwargs.get("filters_json"),
                action=action,
                action_type=action_type,
                action_config=kwargs.get("action_config"),
                config=kwargs.get("config") if isinstance(kwargs.get("config"), str) else None,
                config_json=config_json,
                enabled=1 if enabled else 0,
                is_enabled=1 if enabled else 0,
                active=1 if active else 0,
                is_active=1 if active else 0,
                status=status,
                schedule=kwargs.get("schedule"),
                cron=kwargs.get("cron"),
                interval_seconds=kwargs.get("interval_seconds"),
                run_at=kwargs.get("run_at"),
                next_run_at=kwargs.get("next_run_at"),
                connector_id=kwargs.get("connector_id"),
                template_id=kwargs.get("template_id"),
                document_type=kwargs.get("document_type"),
                department=kwargs.get("department"),
                user_id=actor.user_id,
                created_at=now,
                updated_at=now,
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

        with self._session_factory.begin() as session:
            row = session.get(Automation, aid)
            if row is None:
                raise NotFoundError(strings.t("error_not_found"))
            if "name" in kwargs or "title" in kwargs:
                new_name = kwargs.get("name") or kwargs.get("title")
                if new_name is not None:
                    row.name = new_name
                    row.title = kwargs.get("title") or new_name
            if "kind" in kwargs or "type" in kwargs:
                new_kind = kwargs.get("kind") or kwargs.get("type")
                if new_kind is not None:
                    row.kind = new_kind
                    row.type = kwargs.get("type") or new_kind
            if "trigger" in kwargs or "trigger_type" in kwargs:
                new_trigger = kwargs.get("trigger") or kwargs.get("trigger_type")
                if new_trigger is not None:
                    row.trigger = new_trigger
                    row.trigger_type = kwargs.get("trigger_type") or new_trigger
            if "action" in kwargs or "action_type" in kwargs:
                new_action = kwargs.get("action") or kwargs.get("action_type")
                if new_action is not None:
                    row.action = new_action
                    row.action_type = kwargs.get("action_type") or new_action
            if "status" in kwargs:
                row.status = kwargs.get("status")
            if "enabled" in kwargs:
                row.enabled = 1 if kwargs.get("enabled") else 0
                row.is_enabled = row.enabled
            if "active" in kwargs:
                row.active = 1 if kwargs.get("active") else 0
                row.is_active = row.active
            if "config_json" in kwargs or "config" in kwargs:
                cfg = kwargs.get("config_json") or kwargs.get("config")
                if isinstance(cfg, (dict, list)):
                    cfg = json.dumps(cfg)
                if isinstance(cfg, str):
                    row.config_json = cfg
            row.updated_at = utcnow()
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
        return self.update_automation(actor, automation_id, enabled=bool(enabled), active=bool(enabled))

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
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        with self._session_factory() as session:
            query = session.query(AutomationEvent)
            if aid is not None:
                try:
                    query = query.filter(AutomationEvent.automation_id == self._get_automation_id(aid))
                except (TypeError, ValueError):
                    pass
            rows = query.order_by(AutomationEvent.id).all()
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
        return self.update_automation(actor, aid, enabled=True, active=True, status=kwargs.get("status", "active"))

    @authorize("manage_automations")
    def disable(self, actor: ActorContext, automation_id: Any = None, *args: Any, **kwargs: Any) -> AutomationInfo:
        aid = automation_id
        if aid is None:
            aid = kwargs.get("automation_id") or kwargs.get("id") or kwargs.get("rule_id")
        if aid is None and args:
            first = args[0]
            aid = first.id if hasattr(first, "id") else first
        return self.update_automation(actor, aid, enabled=False, active=False, status=kwargs.get("status", "paused"))


# Module-level aliases for import flexibility.
AutomationsService = AutomationService
AutomationRulesService = AutomationService
RulesService = AutomationService
