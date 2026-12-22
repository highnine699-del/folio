"""Phase 7 automation tests: schema, registry, lock, events, scheduler, UI."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from file_factory import make_pdf
from pydantic import ValidationError as PydanticValidationError
from PySide6.QtCore import Qt

from app.automation.actions import register_action
from app.automation.runner import AutomationRunner
from app.automation.scheduler import AutomationScheduler
from app.automation.schema import WorkflowDefinition, parse_workflow
from app.db.models import Automation
from app.errors import FolioError
from app.ui.main_window import MainWindow
from app.ui.strings import t

_TEST_EVENTS: dict[str, threading.Event] = {}


class FakeScheduler:
    def __init__(self):
        self.jobs: dict[str, tuple] = {}
        self.running = False

    def remove_all_jobs(self):
        self.jobs.clear()

    def add_job(self, func, trigger, **kwargs):
        self.jobs[kwargs["id"]] = (func, trigger, kwargs)

    def start(self):
        self.running = True

    def shutdown(self, wait=False):
        self.running = False


@pytest.fixture
def actor(context, supervisor):
    return context.users.sign_in("Ada Boss", "2468")


def _definition(name="Save attachments", action="notify", trigger=None, enabled=True):
    return {
        "name": name,
        "trigger": trigger or {"type": "schedule", "interval_minutes": 60},
        "actions": [{"type": action, "params": {}}],
        "enabled": enabled,
    }


def test_workflow_schema_accepts_valid_and_rejects_unknown_trigger():
    schema = parse_workflow(_definition())
    assert isinstance(schema, WorkflowDefinition)
    assert schema.trigger.type == "schedule"
    assert schema.actions[0].type == "notify"
    with pytest.raises(PydanticValidationError):
        parse_workflow(
            {"name": "Bad", "trigger": {"type": "every_full_moon"}, "actions": [{"type": "notify"}]}
        )
    with pytest.raises(PydanticValidationError):
        parse_workflow({"name": "No actions", "trigger": {"type": "schedule"}, "actions": []})


def test_service_creates_automation_from_workflow_and_stores_json(context, actor):
    info = context.automations.create_automation(actor, _definition())
    assert info.name == "Save attachments"
    assert info.trigger_type == "schedule"
    with context.db.session() as session:
        row = session.get(Automation, info.id)
        assert "interval_minutes" in row.trigger_json
        assert "notify" in row.actions_json


def test_overlapping_runs_never_happen(context, actor):
    started = threading.Event()
    release = threading.Event()
    _TEST_EVENTS["started"] = started
    _TEST_EVENTS["release"] = release

    def slow(ctx, params):
        started.set()
        release.wait(timeout=5)
        return {"ok": True}

    register_action("test_wait", slow)
    info = context.automations.create_automation(actor, _definition(action="test_wait"))
    runner: AutomationRunner = context.automation_runner
    results: list = []

    def first():
        results.append(runner.run(info.id, actor, trigger_source="test"))

    thread = threading.Thread(target=first)
    thread.start()
    assert started.wait(timeout=5)
    second = runner.run(info.id, actor, trigger_source="test")
    assert second.status == "skipped"
    assert second.message == t("automation_already_running")
    release.set()
    thread.join(timeout=5)
    assert results and results[0].status == "success"


def test_failing_action_is_logged_and_does_not_block_next_run(context, actor):
    def boom(ctx, params):
        raise FolioError("The test action broke.")

    register_action("test_boom", boom)
    info = context.automations.create_automation(actor, _definition(action="test_boom"))
    first = context.automations.run_automation(actor, info.id)
    assert first.status == "failed"
    assert first.error == "The test action broke."
    runs = context.automations.list_runs(actor, info.id)
    assert len(runs) == 1
    assert runs[0].status == "failed"
    assert runs[0].error == "The test action broke."

    # The next run still happens (not skipped) even after a failed run.
    second = context.automations.run_automation(actor, info.id)
    assert second.id != first.id
    assert len(context.automations.list_runs(actor, info.id)) == 2


def test_disabling_removes_the_scheduled_job(context, actor):
    info = context.automations.create_automation(actor, _definition())
    fake = FakeScheduler()
    scheduler = AutomationScheduler(context.db.session_factory, context.automation_runner, scheduler=fake)
    assert scheduler.load() == [info.id]
    assert f"automation:{info.id}" in fake.jobs

    context.automations.disable(actor, info.id)
    assert scheduler.load() == []
    assert fake.jobs == {}


def test_startup_loads_enabled_automations_and_catches_up_one_missed_run(context, actor):
    info = context.automations.create_automation(actor, _definition())
    old = (datetime.now(UTC) - timedelta(hours=3)).isoformat(timespec="seconds")
    with context.db.session_factory.begin() as session:
        row = session.get(Automation, info.id)
        row.last_run_at = old
    fake = FakeScheduler()
    scheduler = AutomationScheduler(
        context.db.session_factory,
        context.automation_runner,
        scheduler=fake,
        clock=lambda: datetime.now(UTC),
    )
    results = scheduler.start()
    assert scheduler.started is True
    assert f"automation:{info.id}" in fake.jobs
    assert len(results) == 1
    assert results[0].automation_id == info.id
    runs = context.automations.list_runs(actor, info.id)
    assert len(runs) == 1


def test_same_event_key_is_processed_once(context, actor):
    info = context.automations.create_automation(actor, _definition())
    runner = context.automation_runner
    first = runner.run(info.id, actor, event_key="gmail:msg-9")
    assert first.status == "success"
    second = runner.run(info.id, actor, event_key="gmail:msg-9")
    assert second.status == "skipped"
    assert second.message == t("automation_event_already_seen")
    assert len(context.automations.list_runs(actor, info.id)) == 1


def test_runner_supports_available_trigger_types_and_dispatches_events(context, actor):
    runner = context.automation_runner
    assert set(runner.trigger_types()) == {
        "schedule",
        "new_file",
        "new_email_attachment",
    }
    created = {}
    for trigger_type in ("new_file", "new_email_attachment"):
        created[trigger_type] = context.automations.create_automation(
            actor,
            _definition(
                name=f"On {trigger_type}",
                trigger={"type": trigger_type},
                action="notify",
            ),
        ).id

    for trigger_type, automation_id in created.items():
        results = runner.dispatch_trigger(
            trigger_type, actor=actor, event_key=f"event:{trigger_type}"
        )
        assert [r.automation_id for r in results] == [automation_id]
        assert results[0].status == "success"
        again = runner.dispatch_trigger(
            trigger_type, actor=actor, event_key=f"event:{trigger_type}"
        )
        assert [r.status for r in again] == ["skipped"]
        assert len(context.automations.list_runs(actor, automation_id)) == 1

    # new_form_response is marked unavailable until the Forms capability exists.
    with pytest.raises(FolioError) as exc:
        context.automations.create_automation(
            actor,
            _definition(
                name="On form",
                trigger={"type": "new_form_response"},
                action="notify",
            ),
        )
    assert exc.value.message == t(
        "error_automation_trigger_unavailable", trigger="new_form_response"
    )
    with pytest.raises(FolioError) as exc2:
        runner.dispatch_trigger("new_form_response", actor=actor, event_key="form:1")
    assert exc2.value.message == t(
        "error_automation_trigger_unavailable", trigger="new_form_response"
    )


def test_event_trigger_automations_are_loaded_without_timer_jobs(context, actor):
    info = context.automations.create_automation(
        actor, _definition(trigger={"type": "new_file"}, action="notify")
    )
    fake = FakeScheduler()
    scheduler = AutomationScheduler(context.db.session_factory, context.automation_runner, scheduler=fake)
    assert scheduler.load() == [info.id]
    assert fake.jobs == {}


def test_scheduler_dispatches_event_triggers(context, actor):
    info = context.automations.create_automation(
        actor, _definition(trigger={"type": "new_email_attachment"}, action="notify")
    )
    fake = FakeScheduler()
    scheduler = AutomationScheduler(context.db.session_factory, context.automation_runner, scheduler=fake)
    results = scheduler.dispatch_trigger("new_email_attachment", event_key="gmail:msg-1")
    assert [r.automation_id for r in results] == [info.id]
    assert results[0].status == "success"


@pytest.mark.parametrize("action", ["add_label", "create_draft"])
def test_label_and_draft_actions_are_rejected_at_creation(context, actor, action):
    with pytest.raises(FolioError) as exc:
        context.automations.create_automation(actor, _definition(action=action))
    assert exc.value.message == t("error_automation_phase8_only", action=action)
    assert context.automations.list_automations(actor) == []


def test_real_apscheduler_job_fires_once(context, actor):
    fired = threading.Event()

    def mark(ctx, params):
        fired.set()
        return {"ok": True}

    register_action("test_mark", mark)
    info = context.automations.create_automation(
        actor,
        {
            "name": "Timer",
            "trigger": {"type": "schedule", "interval_seconds": 1},
            "actions": [{"type": "test_mark", "params": {}}],
            "enabled": True,
        },
    )
    real = BackgroundScheduler()
    scheduler = AutomationScheduler(
        context.db.session_factory, context.automation_runner, scheduler=real
    )
    try:
        scheduler.start()
        assert fired.wait(timeout=5)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            runs = context.automations.list_runs(actor, info.id)
            if runs and runs[0].status == "success":
                break
            time.sleep(0.01)
    finally:
        scheduler.shutdown()
    runs = context.automations.list_runs(actor, info.id)
    assert len(runs) == 1
    assert runs[0].status == "success"


def test_watcher_dispatches_new_file_trigger(context, actor, tmp_path):
    from app.workers.watcher import IncomingWatcher

    incoming = tmp_path / "watch"
    incoming.mkdir()
    make_pdf(incoming / "new.pdf", pages=1)
    seen = threading.Event()
    calls: list[tuple] = []

    class FakeDispatcher:
        def dispatch_trigger(self, trigger_type, **kwargs):
            calls.append((trigger_type, kwargs))
            seen.set()
            return []

    watcher = IncomingWatcher(
        incoming,
        context.ingest,
        settle_seconds=0,
        poll_interval=0.02,
        dispatcher=FakeDispatcher(),
    )
    try:
        watcher.start()
        assert seen.wait(timeout=10)
    finally:
        watcher.stop()
    assert calls and calls[0][0] == "new_file"
    assert calls[0][1]["connector"] == "folder"
    assert calls[0][1]["event_key"].startswith("file:")


def test_automations_screen_is_wired_into_main_window(qtbot, context, actor, qapp):
    context.theme.apply(qapp)
    window = MainWindow(automations=context.automations, actor=actor)
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home.automations_button, Qt.MouseButton.LeftButton)
    assert window.current_screen() is window.automations
    assert window.automations.heading.text() == t("automations_heading")
    assert window.automations.tabs.count() == 3
    assert window.automations.message_label.text() == t("automations_empty")

    context.automations.create_automation(actor, _definition())
    window.automations.refresh()
    assert window.automations.list_widget.count() == 1
    assert t("automations_status_on") in window.automations.list_widget.item(0).text()

    window.automations.list_widget.setCurrentRow(0)
    window.automations.toggle_selected()
    assert t("automations_status_off") in window.automations.list_widget.item(0).text()
