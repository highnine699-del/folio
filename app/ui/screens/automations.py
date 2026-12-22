"""Automations screen (Phase 7): list, switches, wizard, templates, run history."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app import strings
from app.errors import FolioError
from app.ui.strings import t

logger = logging.getLogger(__name__)

TEMPLATES: tuple[tuple[str, str, dict[str, Any]], ...] = (
    (
        "automations_template_attachments",
        "save_attachments",
        {"trigger": "schedule", "interval_minutes": 180, "action": "save_attachments"},
    ),
    (
        "automations_template_forms",
        "generate_letter",
        {"trigger": "new_form_response", "action": "generate_letter"},
    ),
    (
        "automations_template_weekly",
        "notify",
        {"trigger": "schedule", "interval_minutes": 10080, "action": "notify"},
    ),
)


class NewAutomationWizard(QDialog):
    """Two-step wizard: choose a name and trigger, then choose an action."""

    def __init__(self, parent: QWidget | None = None) -> None:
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
        self.trigger_combo.addItem(
            t("automations_trigger_new_form_response"), "new_form_response"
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
        for key in (
            "save_attachments",
            "import_file",
            "generate_letter",
            "convert_to_pdf",
            "notify",
        ):
            self.action_combo.addItem(t(f"automations_action_{key}"), key)
        layout.addWidget(self.action_combo)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        self.back_button = QPushButton(t("automations_wizard_back"))
        self.next_button = QPushButton(t("automations_wizard_next"))
        self.finish_button = QPushButton(t("automations_wizard_finish"))
        self.cancel_button = QPushButton(t("automations_wizard_cancel"))
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.next_button)
        buttons.addWidget(self.finish_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        self._set_step(1)
        self.next_button.clicked.connect(self._next)
        self.back_button.clicked.connect(self._back)
        self.cancel_button.clicked.connect(self.reject)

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

    def definition(self) -> dict[str, Any]:
        trigger_type = self.trigger_combo.currentData()
        trigger: dict[str, Any] = {"type": trigger_type}
        if trigger_type == "schedule":
            trigger["interval_minutes"] = int(self.interval_input.value())
        action = self.action_combo.currentData()
        return {
            "name": self.name_input.text().strip(),
            "trigger": trigger,
            "actions": [{"type": action, "params": {}}],
            "enabled": True,
        }


class AutomationsScreen(QWidget):
    def __init__(
        self,
        automations: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._automations = automations
        self._actor = actor
        self._items: list[Any] = []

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
        for key, action, _meta in TEMPLATES:
            self.templates_list.addItem(t(key))
        templates_layout.addWidget(self.templates_list)
        self.use_template_button = QPushButton(t("automations_new"))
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
        self.use_template_button.clicked.connect(self.open_wizard)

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

    def open_wizard(self) -> None:
        wizard = NewAutomationWizard(self)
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
        self.message_label.setText(t("automations_saved"))
        self.refresh()

    def run_selected(self) -> None:
        item = self._selected_item()
        if item is None or self._automations is None or self._actor is None:
            self.message_label.setText(t("automations_empty"))
            return
        try:
            result = self._automations.run_automation(self._actor, item.id)
        except FolioError as exc:
            self.message_label.setText(exc.message)
            return
        self.message_label.setText(
            t("automations_run_done", status=getattr(result, "status", ""))
        )
        self.refresh()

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
