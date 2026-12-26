"""Automations screen (Phase 7): list, switches, wizard, templates, run history."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app import strings
from app.errors import FolioError
from app.ui.background import UiTaskQueue, submit
from app.ui.strings import t

logger = logging.getLogger(__name__)

TEMPLATES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    (
        "automations_template_attachments",
        "save_attachments",
        {"trigger": "schedule", "interval_minutes": 180, "action": "save_attachments"},
    ),
    (
        "automations_template_weekly",
        "notify",
        {"trigger": "schedule", "interval_minutes": 10080, "action": "notify"},
    ),
)

EMAIL_ONLY_ACTIONS = ("add_label", "create_draft")
PATH_ACTIONS = ("import_file", "convert_to_pdf")


class NewAutomationWizard(QDialog):
    """Two-step wizard: choose a name and trigger, then choose an action."""

    def __init__(
        self,
        parent: QWidget | None = None,
        definition: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("automations_wizard_title"))
        self._step = 1
        layout = QVBoxLayout(self)
        self.step_label = QLabel(t("automations_wizard_step", step=1, total=2))
        layout.addWidget(self.step_label)

        self.name_label = QLabel(t("automations_wizard_name"))
        layout.addWidget(self.name_label)
        self.name_input = QLineEdit()
        layout.addWidget(self.name_input)

        self.trigger_label = QLabel(t("automations_wizard_trigger"))
        layout.addWidget(self.trigger_label)
        self.trigger_combo = QComboBox()
        self.trigger_combo.addItem(t("automations_trigger_schedule"), "schedule")
        self.trigger_combo.addItem(t("automations_trigger_new_file"), "new_file")
        self.trigger_combo.addItem(
            t("automations_trigger_new_email_attachment"), "new_email_attachment"
        )
        layout.addWidget(self.trigger_combo)

        self.interval_label = QLabel(t("automations_interval_minutes"))
        layout.addWidget(self.interval_label)
        self.interval_input = QSpinBox()
        self.interval_input.setRange(1, 10080)
        self.interval_input.setValue(60)
        layout.addWidget(self.interval_input)

        self.action_label = QLabel(t("automations_wizard_action"))
        layout.addWidget(self.action_label)
        self.action_combo = QComboBox()
        layout.addWidget(self.action_combo)

        # Action inputs. Each one is shown only for the action that needs it.
        self.path_row = QWidget()
        path_layout = QHBoxLayout(self.path_row)
        path_layout.setContentsMargins(0, 0, 0, 0)
        self.path_label = QLabel(t("automations_param_path"))
        self.path_input = QLineEdit()
        self.path_input.setObjectName("automationsPathInput")
        path_layout.addWidget(self.path_label, 1)
        path_layout.addWidget(self.path_input, 2)
        layout.addWidget(self.path_row)

        self.template_row = QWidget()
        template_layout = QHBoxLayout(self.template_row)
        template_layout.setContentsMargins(0, 0, 0, 0)
        self.template_label = QLabel(t("automations_param_template"))
        self.template_input = QSpinBox()
        self.template_input.setObjectName("automationsTemplateInput")
        self.template_input.setRange(0, 999999)
        self.template_input.setValue(0)
        template_layout.addWidget(self.template_label, 1)
        template_layout.addWidget(self.template_input, 2)
        layout.addWidget(self.template_row)

        self.label_row = QWidget()
        label_layout = QHBoxLayout(self.label_row)
        label_layout.setContentsMargins(0, 0, 0, 0)
        self.label_caption = QLabel(t("automations_param_label"))
        self.label_input = QLineEdit()
        self.label_input.setObjectName("automationsLabelInput")
        label_layout.addWidget(self.label_caption, 1)
        label_layout.addWidget(self.label_input, 2)
        layout.addWidget(self.label_row)

        self.body_row = QWidget()
        body_layout = QHBoxLayout(self.body_row)
        body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_caption = QLabel(t("automations_param_body"))
        self.body_input = QLineEdit()
        self.body_input.setObjectName("automationsBodyInput")
        body_layout.addWidget(self.body_caption, 1)
        body_layout.addWidget(self.body_input, 2)
        layout.addWidget(self.body_row)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        self.back_button = QPushButton(t("automations_wizard_back"))
        self.next_button = QPushButton(t("automations_wizard_next"))
        self.finish_button = QPushButton(t("automations_wizard_finish"))
        self.finish_button.setObjectName("automationsFinishButton")
        self.cancel_button = QPushButton(t("automations_wizard_cancel"))
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.next_button)
        buttons.addWidget(self.finish_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        self._refresh_actions()
        self._set_step(1)
        self.next_button.clicked.connect(self._next)
        self.back_button.clicked.connect(self._back)
        self.finish_button.clicked.connect(self._finish)
        self.cancel_button.clicked.connect(self.reject)
        self.trigger_combo.currentIndexChanged.connect(self._on_trigger_changed)
        self.action_combo.currentIndexChanged.connect(self._on_action_changed)
        if definition:
            self.apply_definition(definition)

    # -- action choices ---------------------------------------------------
    def _allowed_actions(self, trigger_type: str) -> list[str]:
        keys = (
            "save_attachments",
            "import_file",
            "generate_letter",
            "convert_to_pdf",
            "add_label",
            "create_draft",
            "notify",
        )
        if trigger_type == "new_email_attachment":
            return list(keys)
        return [key for key in keys if key not in EMAIL_ONLY_ACTIONS]

    def _refresh_actions(self, selected: str | None = None) -> None:
        if selected is None:
            selected = self.action_combo.currentData()
        trigger_type = str(self.trigger_combo.currentData() or "schedule")
        self.action_combo.blockSignals(True)
        self.action_combo.clear()
        for key in self._allowed_actions(trigger_type):
            self.action_combo.addItem(t(f"automations_action_{key}"), key)
        index = self.action_combo.findData(selected)
        self.action_combo.setCurrentIndex(max(index, 0))
        self.action_combo.blockSignals(False)
        self._on_action_changed()

    def _on_trigger_changed(self, _index: int) -> None:
        self._refresh_actions()

    def _on_action_changed(self, _index: int = 0) -> None:
        action = str(self.action_combo.currentData() or "")
        self.path_row.setVisible(action in PATH_ACTIONS)
        self.template_row.setVisible(action == "generate_letter")
        self.label_row.setVisible(action == "add_label")
        self.body_row.setVisible(action == "create_draft")

    def _set_step(self, step: int) -> None:
        self._step = step
        self.step_label.setText(t("automations_wizard_step", step=step, total=2))
        first = step == 1
        for widget in (
            self.name_label,
            self.name_input,
            self.trigger_label,
            self.trigger_combo,
            self.interval_label,
            self.interval_input,
        ):
            widget.setVisible(first)
        for widget in (self.action_label, self.action_combo):
            widget.setVisible(not first)
        for widget in (self.path_row, self.template_row, self.label_row, self.body_row):
            widget.setVisible(False)
        if not first:
            self._on_action_changed()
        self.back_button.setEnabled(not first)
        self.next_button.setVisible(first)
        self.finish_button.setVisible(not first)

    def _next(self) -> None:
        if not self.name_input.text().strip():
            self.error_label.setText(t("automations_name_required"))
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        self._set_step(2)

    def _back(self) -> None:
        self.error_label.setVisible(False)
        self._set_step(1)

    def _finish(self) -> None:
        if not self.name_input.text().strip():
            self.error_label.setText(t("automations_name_required"))
            self.error_label.setVisible(True)
            return
        action = str(self.action_combo.currentData() or "")
        if action in PATH_ACTIONS and not self.path_input.text().strip():
            self.error_label.setText(
                t("automations_param_required", field=t("automations_param_path"))
            )
            self.error_label.setVisible(True)
            return
        if action == "generate_letter" and int(self.template_input.value()) <= 0:
            self.error_label.setText(t("automations_param_number"))
            self.error_label.setVisible(True)
            return
        self.error_label.setVisible(False)
        self.accept()

    def apply_definition(self, definition: dict[str, Any]) -> None:
        """Fill the wizard from a saved or template definition."""
        self.name_input.setText(str(definition.get("name") or ""))
        trigger = definition.get("trigger")
        trigger_spec = trigger if isinstance(trigger, dict) else {"type": str(trigger or "schedule")}
        trigger_type = str(trigger_spec.get("type") or "schedule")
        trigger_index = self.trigger_combo.findData(trigger_type)
        self.trigger_combo.blockSignals(True)
        self.trigger_combo.setCurrentIndex(max(trigger_index, 0))
        self.trigger_combo.blockSignals(False)
        interval = trigger_spec.get("interval_minutes")
        if interval is not None:
            try:
                self.interval_input.setValue(max(1, min(10080, int(interval))))
            except (TypeError, ValueError):
                pass
        actions = definition.get("actions")
        first = actions[0] if isinstance(actions, list) and actions else {}
        action_type = str(first.get("type") or "notify") if isinstance(first, dict) else "notify"
        self._refresh_actions(selected=action_type)
        params = first.get("params") if isinstance(first, dict) else {}
        params = params if isinstance(params, dict) else {}
        if params.get("path"):
            self.path_input.setText(str(params.get("path")))
        if params.get("template_id") is not None:
            try:
                self.template_input.setValue(int(params.get("template_id")))
            except (TypeError, ValueError):
                pass
        if params.get("label"):
            self.label_input.setText(str(params.get("label")))
        if params.get("body"):
            self.body_input.setText(str(params.get("body")))

    def definition(self) -> dict[str, Any]:
        trigger_type = self.trigger_combo.currentData()
        trigger: dict[str, Any] = {"type": trigger_type}
        if trigger_type == "schedule":
            trigger["interval_minutes"] = int(self.interval_input.value())
        action = str(self.action_combo.currentData() or "notify")
        params: dict[str, Any] = {}
        if action in PATH_ACTIONS:
            params["path"] = self.path_input.text().strip()
        elif action == "generate_letter":
            params["template_id"] = int(self.template_input.value())
        elif action == "add_label" and self.label_input.text().strip():
            params["label"] = self.label_input.text().strip()
        elif action == "create_draft" and self.body_input.text().strip():
            params["body"] = self.body_input.text().strip()
        return {
            "name": self.name_input.text().strip(),
            "trigger": trigger,
            "actions": [{"type": action, "params": params}],
            "enabled": True,
        }


class AutomationsScreen(QWidget):
    def __init__(
        self,
        automations: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
        *,
        tasks: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self._automations = automations
        self._actor = actor
        self._tasks = tasks
        self._items: list[Any] = []
        self._busy = False
        self._results = UiTaskQueue(self, self._handle_result)

        layout = QVBoxLayout(self)
        self.heading = QLabel(t("automations_heading"))
        self.heading.setObjectName("heading")
        layout.addWidget(self.heading)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # -- list tab --------------------------------------------------
        list_tab = QWidget()
        list_layout = QVBoxLayout(list_tab)
        self.list_widget = QListWidget()
        list_layout.addWidget(self.list_widget)
        button_row = QHBoxLayout()
        self.create_button = QPushButton(t("automations_new"))
        self.add_button = self.create_button
        self.run_button = QPushButton(t("automations_run"))
        self.toggle_button = QPushButton(t("automations_disable"))
        self.refresh_button = QPushButton(t("automations_refresh"))
        button_row.addWidget(self.create_button)
        button_row.addWidget(self.run_button)
        button_row.addWidget(self.toggle_button)
        button_row.addWidget(self.refresh_button)
        list_layout.addLayout(button_row)
        self.tabs.addTab(list_tab, t("automations_tab_list"))

        # -- templates tab --------------------------------------------
        templates_tab = QWidget()
        templates_layout = QVBoxLayout(templates_tab)
        self.templates_hint = QLabel(t("automations_templates_hint"))
        self.templates_hint.setWordWrap(True)
        templates_layout.addWidget(self.templates_hint)
        self.templates_list = QListWidget()
        self.templates_list.setObjectName("automationsTemplatesList")
        for key, action, _meta in TEMPLATES:
            item = QListWidgetItem(t(key))
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.templates_list.addItem(item)
        if self.templates_list.count():
            self.templates_list.setCurrentRow(0)
        templates_layout.addWidget(self.templates_list)
        self.use_template_button = QPushButton(t("automations_use_template"))
        self.use_template_button.setObjectName("automationsUseTemplateButton")
        templates_layout.addWidget(self.use_template_button)
        self.tabs.addTab(templates_tab, t("automations_tab_templates"))

        # -- run history tab ------------------------------------------
        runs_tab = QWidget()
        runs_layout = QVBoxLayout(runs_tab)
        self.runs_list = QListWidget()
        runs_layout.addWidget(self.runs_list)
        self.tabs.addTab(runs_tab, t("automations_tab_runs"))

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        self.back_button = QPushButton(t("automations_back"))
        layout.addWidget(self.back_button)

        self.back_requested = self.back_button.clicked
        self.refresh_button.clicked.connect(self.refresh)
        self.create_button.clicked.connect(self.open_wizard)
        self.run_button.clicked.connect(self.run_selected)
        self.toggle_button.clicked.connect(self.toggle_selected)
        self.use_template_button.clicked.connect(self.use_template)

    def _selected_item(self) -> Any:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def refresh(self) -> None:
        if self._automations is None or self._actor is None:
            self.message_label.setText(t("automations_not_available"))
            return
        try:
            items = self._automations.list_automations(self._actor)
            runs = self._automations.list_runs(self._actor)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("Could not load automations")
            self.message_label.setText(
                getattr(exc, "message", None) or t("automations_not_available")
            )
            return
        self._items = list(items)
        self.list_widget.clear()
        for item in self._items:
            state = t("automations_status_on") if getattr(item, "enabled", True) else t("automations_status_off")
            name = getattr(item, "name", None) or getattr(item, "title", None) or str(item.id)
            self.list_widget.addItem(f"{name} — {state}")
        self.runs_list.clear()
        for run in runs:
            self.runs_list.addItem(
                f"{getattr(run, 'automation_id', '')} · {getattr(run, 'status', '')} · {getattr(run, 'message', '') or ''}"
            )
        if not self._items:
            self.message_label.setText(t("automations_empty"))
        else:
            self.message_label.setText(t("automations_loaded"))

    def open_wizard(self, definition: dict[str, Any] | None = None) -> None:
        wizard = NewAutomationWizard(self, definition=definition)
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return
        if self._automations is None or self._actor is None:
            self.message_label.setText(t("automations_not_available"))
            return
        try:
            self._automations.create_automation(self._actor, wizard.definition())
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not create automation")
            self.message_label.setText(t("automations_not_available"))
            return
        self.refresh()
        self.message_label.setText(t("automations_saved"))

    def use_template(self) -> None:
        item = self.templates_list.currentItem()
        if item is None:
            self.message_label.setText(t("automations_template_required"))
            return
        key = item.data(Qt.ItemDataRole.UserRole) or ""
        try:
            definition = self.template_definition(str(key))
        except KeyError:
            self.message_label.setText(t("automations_template_required"))
            return
        self.message_label.setText(t("automations_template_loaded"))
        self.open_wizard(definition)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for button in (
            self.create_button,
            self.run_button,
            self.toggle_button,
            self.refresh_button,
            self.use_template_button,
        ):
            button.setEnabled(not busy)

    def _handle_result(self, kind: str, payload: Any) -> None:
        if kind == "ran":
            self._set_busy(False)
            self.refresh()
            self.message_label.setText(
                t("automations_run_done", status=getattr(payload, "status", ""))
            )
        elif kind == "error":
            self._set_busy(False)
            self.message_label.setText(str(payload))

    def run_selected(self) -> None:
        if self._busy:
            return
        item = self._selected_item()
        if item is None or self._automations is None or self._actor is None:
            self.message_label.setText(t("automations_empty"))
            return
        automation_id = item.id
        self.message_label.setText(t("automations_running"))
        self._set_busy(True)
        submit(self._tasks, self._run_worker, automation_id)
        self._results.drain()

    def _run_worker(self, automation_id: int) -> None:
        try:
            result = self._automations.run_automation(
                self._actor, automation_id
            )
        except FolioError as exc:
            self._results.put("error", exc.message)
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not run automation")
            self._results.put("error", t("automations_not_available"))
        else:
            self._results.put("ran", result)

    def toggle_selected(self) -> None:
        item = self._selected_item()
        if item is None or self._automations is None or self._actor is None:
            self.message_label.setText(t("automations_empty"))
            return
        try:
            self._automations.set_enabled(self._actor, item.id, not bool(item.enabled))
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        self.refresh()

    def template_definition(self, key: str) -> dict[str, Any]:
        for name_key, action, meta in TEMPLATES:
            if name_key == key:
                trigger = meta["trigger"]
                trigger_spec: dict[str, Any] = {"type": trigger}
                if "interval_minutes" in meta:
                    trigger_spec["interval_minutes"] = meta["interval_minutes"]
                return {
                    "name": strings.t(name_key),
                    "trigger": trigger_spec,
                    "actions": [{"type": action, "params": {}}],
                    "enabled": True,
                }
        raise KeyError(key)
