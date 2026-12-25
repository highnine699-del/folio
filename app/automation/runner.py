"""Automation runner: execution lock, event keys, action execution, run log.

One automation never runs twice at once (a per-automation lock). Each external
event key is stored in automation_events under (connector, external_event_id)
with a UNIQUE index, so a key already seen is skipped. A failed action stops
that run with a plain message and does not stop later runs.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.automation.actions import ActionContext, get_action, has_action
from app.automation.schema import AVAILABLE_TRIGGER_TYPES, TRIGGER_TYPES, UNAVAILABLE_TRIGGERS
from app.db.models import Automation, AutomationEvent, AutomationRun, utcnow
from app.errors import FolioError, NotFoundError
from app.services.audit_service import AuditService

logger = logging.getLogger("folio.automation")


@dataclass(frozen=True)
class RunResult:
    id: int | None
    automation_id: int
    status: str
    started_at: str | None = None
    finished_at: str | None = None
    message: str | None = None
    error: str | None = None
    failed_action: str | None = None
    details: list[dict[str, Any]] = field(default_factory=list)


def _load_json(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


class AutomationRunner:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        actor: Any = None,
        config: Any = None,
        ingest: Any = None,
        connector: Any = None,
        letters: Any = None,
        settings: Any = None,
        audit: AuditService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._actor = actor
        self._config = config
        self._ingest = ingest
        self._connector = connector
        self._letters = letters
        self._settings = settings
        self._audit = audit
        self._locks: dict[int, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # -- lock helpers ---------------------------------------------------
    def _lock_for(self, automation_id: int) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(automation_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[automation_id] = lock
            return lock

    def is_running(self, automation_id: int) -> bool:
        return self._lock_for(automation_id).locked()

    # -- trigger types --------------------------------------------------
    def trigger_types(self) -> tuple[str, ...]:
        """Return every trigger type the runner can run today."""
        return AVAILABLE_TRIGGER_TYPES

    def _row_trigger_type(self, row: Automation) -> str:
        raw = _load_json(row.trigger_json, None)
        if isinstance(raw, dict) and raw.get("type"):
            return str(raw["type"])
        if isinstance(raw, str) and raw:
            return raw
        return "schedule"

    def dispatch_trigger(
        self,
        trigger_type: str,
        *,
        actor: Any = None,
        event_key: str | None = None,
        connector: str = "automation",
        payload: dict[str, Any] | None = None,
        document_id: int | None = None,
    ) -> list[RunResult]:
        """Run every enabled automation that listens for this trigger type."""
        if trigger_type not in TRIGGER_TYPES:
            raise FolioError(strings.t("error_automation_trigger_unknown", trigger=trigger_type))
        if trigger_type in UNAVAILABLE_TRIGGERS:
            raise FolioError(
                strings.t("error_automation_trigger_unavailable", trigger=trigger_type)
            )
        with self._session_factory() as session:
            rows = session.query(Automation).order_by(Automation.id).all()
            matches = [
                row.id
                for row in rows
                if bool(row.enabled)
                and self._row_trigger_type(row) == trigger_type
            ]
        results: list[RunResult] = []
        for automation_id in matches:
            key = None
            if event_key is not None:
                key = f"{event_key}:automation:{automation_id}"
            results.append(
                self.run(
                    automation_id,
                    actor,
                    trigger_source=trigger_type,
                    event_key=key,
                    connector=connector,
                    document_id=document_id,
                    extra=payload,
                )
            )
        return results

    # -- event keys -----------------------------------------------------
    def claim_event(self, connector: str, external_event_id: str) -> bool:
        """Return True when this key is new and claimed, False if already seen."""
        now = utcnow()
        try:
            with self._session_factory.begin() as session:
                session.add(
                    AutomationEvent(
                        connector=connector,
                        external_event_id=external_event_id,
                        first_seen_at=now,
                        processed_at=None,
                    )
                )
        except IntegrityError:
            return False
        return True

    def mark_event_processed(self, connector: str, external_event_id: str) -> None:
        with self._session_factory.begin() as session:
            row = (
                session.query(AutomationEvent)
                .filter(AutomationEvent.connector == connector)
                .filter(AutomationEvent.external_event_id == external_event_id)
                .first()
            )
            if row is not None:
                row.processed_at = utcnow()

    def event_seen(self, connector: str, external_event_id: str) -> bool:
        with self._session_factory() as session:
            row = (
                session.query(AutomationEvent)
                .filter(AutomationEvent.connector == connector)
                .filter(AutomationEvent.external_event_id == external_event_id)
                .first()
            )
            return row is not None

    # -- workflow extraction -------------------------------------------
    def _workflow_from_row(self, row: Automation) -> dict[str, Any]:
        actions_raw = _load_json(row.actions_json, [])
        if isinstance(actions_raw, dict):
            actions = actions_raw.get("actions", [])
        elif isinstance(actions_raw, list):
            actions = actions_raw
        else:
            actions = []
        trigger: Any = "schedule"
        if row.trigger_json:
            trigger_data = _load_json(row.trigger_json, None)
            if isinstance(trigger_data, (dict, str)):
                trigger = trigger_data
        return {
            "name": row.name or "Automation",
            "trigger": trigger,
            "actions": actions,
        }

    def _normalise_actions(self, workflow: dict[str, Any]) -> list[dict[str, Any]]:
        actions = workflow.get("actions") or []
        if not isinstance(actions, list):
            actions = [actions]
        normalised: list[dict[str, Any]] = []
        for action in actions:
            if isinstance(action, str):
                normalised.append({"type": action, "params": {}})
            elif isinstance(action, dict):
                kind = action.get("type") or action.get("action") or action.get("name")
                params = action.get("params")
                if params is None:
                    params = action.get("inputs") or {}
                normalised.append({"type": kind, "params": params or {}})
        return normalised

    # -- run ------------------------------------------------------------
    def run(
        self,
        automation_id: int,
        actor: Any = None,
        *,
        trigger_source: str = "manual",
        event_key: str | None = None,
        connector: str = "automation",
        document_id: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> RunResult:
        actor = actor or self._actor
        automation_id = int(automation_id)

        with self._session_factory() as session:
            row = session.get(Automation, automation_id)
            if row is None:
                raise NotFoundError(strings.t("error_not_found"))
            workflow = self._workflow_from_row(row)

        # Event key check happens before taking the lock and before running.
        if event_key is not None:
            key = str(event_key)
            if not self.claim_event(connector, key):
                return RunResult(
                    id=None,
                    automation_id=automation_id,
                    status="skipped",
                    message=strings.t("automation_event_already_seen"),
                )

        lock = self._lock_for(automation_id)
        if not lock.acquire(blocking=False):
            return RunResult(
                id=None,
                automation_id=automation_id,
                status="skipped",
                message=strings.t("automation_already_running"),
            )

        started = utcnow()
        run_id: int | None = None
        details: list[dict[str, Any]] = []
        failed_action: str | None = None
        error_message: str | None = None
        try:
            with self._session_factory.begin() as session:
                run = AutomationRun(
                    automation_id=automation_id,
                    status="running",
                    started_at=started,
                    finished_at=None,
                    log=None,
                )
                session.add(run)
                session.flush()
                run_id = run.id

            actions = self._normalise_actions(workflow)
            if not actions:
                error_message = strings.t("automation_no_actions")
                failed_action = None
            else:
                context = ActionContext(
                    actor=actor,
                    config=self._config,
                    ingest=self._ingest,
                    connector=self._connector,
                    letters=self._letters,
                    settings=self._settings,
                    extra=dict(extra or {}),
                )
                for action in actions:
                    name = str(action.get("type") or "")
                    params = action.get("params") or {}
                    try:
                        if not has_action(name):
                            raise FolioError(
                                strings.t("error_automation_action_unknown", action=name)
                            )
                        _info, handler = get_action(name)
                        result = handler(context, params)
                        details.append({"action": name, "ok": True, "result": result})
                    except Exception as exc:  # noqa: BLE001
                        failed_action = name
                        message = getattr(exc, "message", None) or strings.t(
                            "error_automation_action_failed", action=name
                        )
                        error_message = message
                        details.append({"action": name, "ok": False, "error": message})
                        logger.warning(
                            "Automation %s action %s failed: %s",
                            automation_id,
                            name,
                            message,
                        )
                        break

            finished = utcnow()
            status = "failed" if error_message else "success"
            message = (
                strings.t("automation_run_failed", action=failed_action)
                if error_message
                else strings.t("automation_run_completed")
            )
            if error_message and failed_action is None:
                message = error_message
            log_entry = {
                "trigger_source": trigger_source,
                "document_id": document_id,
                "message": message,
                "error": error_message,
                "failed_action": failed_action,
                "details": details,
            }
            with self._session_factory.begin() as session:
                run = session.get(AutomationRun, run_id)
                if run is not None:
                    run.status = status
                    run.finished_at = finished
                    run.log = json.dumps(log_entry, default=str)
                auto = session.get(Automation, automation_id)
                if auto is not None:
                    auto.last_run_at = finished
            if event_key is not None:
                self.mark_event_processed(connector, str(event_key))
            if self._audit is not None:
                try:
                    self._audit.record(actor, "admin", "run_automation", f"automation:{automation_id}")
                except Exception:  # noqa: BLE001
                    logger.warning("Could not record automation audit row")
            return RunResult(
                id=run_id,
                automation_id=automation_id,
                status=status,
                started_at=started,
                finished_at=finished,
                message=message,
                error=error_message,
                failed_action=failed_action,
                details=details,
            )
        finally:
            lock.release()


def recover_interrupted_runs(session_factory: sessionmaker[Session]) -> int:
    """Close runs left 'running' when Folio closed in the middle of a run.

    Called once at startup. The run is marked failed with a plain message so
    the run history shows what happened. Later runs are not blocked.
    """
    finished = utcnow()
    count = 0
    with session_factory.begin() as session:
        rows = (
            session.query(AutomationRun)
            .filter(AutomationRun.status == "running")
            .all()
        )
        for row in rows:
            try:
                entry = json.loads(row.log) if row.log else {}
            except (TypeError, ValueError):
                entry = {}
            if not isinstance(entry, dict):
                entry = {}
            message = strings.t("automation_run_interrupted")
            entry["message"] = message
            entry["error"] = message
            row.status = "failed"
            row.finished_at = finished
            row.log = json.dumps(entry, default=str)
            count += 1
    return count


# Common alias names used by callers.
AutomationEngine = AutomationRunner
WorkflowRunner = AutomationRunner
