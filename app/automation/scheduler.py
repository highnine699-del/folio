"""APScheduler wiring for automations (Phase 7).

Enabled schedule automations are loaded at startup. After startup one missed
run is caught up when the last run is older than the schedule interval.
Disabling an automation removes its job on the next sync.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session, sessionmaker

from app.automation.runner import AutomationRunner, RunResult
from app.db.models import Automation
from app.security.permissions import SYSTEM_ACTOR

logger = logging.getLogger("folio.automation")

DEFAULT_INTERVAL_SECONDS = 3600


def _parse_json(value: Any) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


class AutomationScheduler:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        runner: AutomationRunner,
        *,
        actor: Any = SYSTEM_ACTOR,
        scheduler: Any = None,
        clock=None,
        default_interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._runner = runner
        self._actor = actor
        self._scheduler = scheduler
        self._clock = clock or (lambda: datetime.now(UTC))
        self._default_interval = default_interval_seconds
        self._loaded: dict[int, dict[str, Any]] = {}
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    def _ensure_scheduler(self):
        if self._scheduler is None:
            self._scheduler = BackgroundScheduler()
        return self._scheduler

    def _is_enabled(self, row: Automation) -> bool:
        return bool(row.enabled if row.enabled is not None else row.is_enabled)

    def _trigger_info(self, row: Automation) -> dict[str, Any]:
        raw = _parse_json(row.trigger_json)
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            return {"type": raw}
        return {"type": row.trigger or row.trigger_type or "schedule"}

    def interval_seconds(self, row: Automation) -> int:
        trigger = self._trigger_info(row)
        if trigger.get("interval_minutes"):
            return max(1, int(trigger["interval_minutes"]) * 60)
        if trigger.get("interval_hours"):
            return max(1, int(trigger["interval_hours"]) * 3600)
        if trigger.get("interval_seconds"):
            return max(1, int(trigger["interval_seconds"]))
        if row.interval_seconds:
            return max(1, int(row.interval_seconds))
        return self._default_interval

    def trigger_type(self, row: Automation) -> str:
        trigger = self._trigger_info(row)
        return str(trigger.get("type") or row.trigger or row.trigger_type or "schedule")

    def load(self) -> list[int]:
        """Load enabled automations and add APScheduler jobs for schedules."""
        scheduler = self._ensure_scheduler()
        scheduler.remove_all_jobs()
        self._loaded.clear()
        loaded: list[int] = []
        with self._session_factory() as session:
            rows = session.query(Automation).order_by(Automation.id).all()
            for row in rows:
                if not self._is_enabled(row):
                    continue
                kind = self.trigger_type(row)
                if kind == "schedule":
                    seconds = self.interval_seconds(row)
                    scheduler.add_job(
                        self._run_job,
                        "interval",
                        seconds=seconds,
                        id=f"automation:{row.id}",
                        args=[row.id],
                        replace_existing=True,
                        max_instances=1,
                        coalesce=True,
                    )
                    self._loaded[row.id] = {"trigger": kind, "interval_seconds": seconds}
                else:
                    # Event triggers run through dispatch_trigger, not a timer.
                    self._loaded[row.id] = {"trigger": kind}
                loaded.append(row.id)
        return loaded

    def start(self) -> list[RunResult]:
        scheduler = self._ensure_scheduler()
        self.load()
        if not scheduler.running:
            scheduler.start()
        self._started = True
        return self.catch_up()

    def shutdown(self) -> None:
        if self._scheduler is not None and getattr(self._scheduler, "running", False):
            self._scheduler.shutdown(wait=False)
        self._started = False

    def sync(self) -> list[int]:
        """Reload jobs after enable/disable changes."""
        if not self._started and self._scheduler is None:
            return []
        return self.load()

    def _run_job(self, automation_id: int) -> RunResult:
        return self._runner.run(automation_id, self._actor, trigger_source="schedule")

    def dispatch_trigger(
        self,
        trigger_type: str,
        *,
        event_key: str | None = None,
        connector: str = "automation",
        payload: dict[str, Any] | None = None,
        document_id: int | None = None,
    ) -> list[RunResult]:
        """Run enabled automations for a non-schedule trigger type."""
        return self._runner.dispatch_trigger(
            trigger_type,
            actor=self._actor,
            event_key=event_key,
            connector=connector,
            payload=payload,
            document_id=document_id,
        )

    def catch_up(self) -> list[RunResult]:
        """Run at most one missed schedule per enabled automation."""
        results: list[RunResult] = []
        now = self._clock()
        with self._session_factory() as session:
            rows = session.query(Automation).order_by(Automation.id).all()
            for row in rows:
                if not self._is_enabled(row):
                    continue
                trigger = self._trigger_info(row)
                kind = trigger.get("type") or row.trigger or row.trigger_type
                if kind != "schedule":
                    continue
                if not row.last_run_at:
                    continue
                try:
                    last = datetime.fromisoformat(row.last_run_at)
                except (TypeError, ValueError):
                    continue
                if last.tzinfo is None:
                    last = last.replace(tzinfo=UTC)
                seconds = self.interval_seconds(row)
                if (now - last).total_seconds() < seconds:
                    continue
                result = self._runner.run(
                    row.id, self._actor, trigger_source="catch_up"
                )
                results.append(result)
        return results
