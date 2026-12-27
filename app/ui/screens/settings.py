"""Settings screen: display, automatic lock, users, AI helper and About.

The Gemini API key is entered by a supervisor and saved in the keyring only.
The key field is always empty on load and after save, so a saved key is never
shown again.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app import __version__, diagnostics
from app.errors import FolioError
from app.ui.background import UiTaskQueue, submit
from app.ui.strings import t
from app.ui.theme import MIN_SCALE

logger = logging.getLogger("folio.ui")

PROVIDER_ITEMS: tuple[tuple[str, str], ...] = (
    ("none", "settings_ai_provider_none"),
    ("gemini", "settings_ai_provider_gemini"),
    ("ollama", "settings_ai_provider_ollama"),
)

USER_ROLES: tuple[tuple[str, str], ...] = (
    ("operator", "settings_user_role_operator"),
    ("supervisor", "settings_user_role_supervisor"),
)


class SettingsScreen(QWidget):
    back_requested = Signal()

    def __init__(
        self,
        ai_settings: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
        *,
        settings: Any = None,
        theme: Any = None,
        users: Any = None,
        config: Any = None,
        backup: Any = None,
        tasks: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("settingsScreen")
        self._service = ai_settings
        self._actor = actor
        self._settings = settings
        self._theme = theme
        self._users = users
        self._config = config
        self._backup = backup
        self._tasks = tasks
        self._user_items: list[Any] = []
        self._busy = False
        self._results = UiTaskQueue(self, self._handle_result)
        self._is_supervisor = bool(
            actor is not None and getattr(actor, "role", "") == "supervisor"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(12)

        self.heading = QLabel(t("settings_title"))
        self.heading.setObjectName("heading")
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)

        # -- display: text size and contrast ------------------------------
        self._build_display_section(layout)
        # -- automatic lock ----------------------------------------------
        self._build_lock_section(layout)
        # -- users -------------------------------------------------------
        self._build_users_section(layout)
        # -- backup ------------------------------------------------------
        self._build_backup_section(layout)
        # -- AI helper ---------------------------------------------------
        self._build_ai_section(layout)
        # -- about -------------------------------------------------------
        self.about_heading = QLabel(t("settings_about_heading"))
        self.about_heading.setObjectName("subheading")
        layout.addWidget(self.about_heading)
        self.version_label = QLabel(t("settings_version", version=__version__))
        self.version_label.setObjectName("settingsVersion")
        layout.addWidget(self.version_label)
        self.copy_diagnostics_button = QPushButton(t("settings_diagnostics_button"))
        self.copy_diagnostics_button.setObjectName("settingsCopyDiagnosticsButton")
        self.copy_diagnostics_button.clicked.connect(self.copy_diagnostics)
        layout.addWidget(self.copy_diagnostics_button)
        self.diagnostics_message = QLabel("")
        self.diagnostics_message.setObjectName("settingsDiagnosticsMessage")
        self.diagnostics_message.setWordWrap(True)
        layout.addWidget(self.diagnostics_message)

        layout.addStretch(1)

        self.back_button = QPushButton(t("settings_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        layout.addWidget(self.back_button)

        self._apply_permissions()

    # -- layout helpers ---------------------------------------------------
    def _section_heading(self, layout: QVBoxLayout, key: str) -> None:
        heading = QLabel(t(key))
        heading.setObjectName("subheading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

    def _build_display_section(self, layout: QVBoxLayout) -> None:
        self._section_heading(layout, "settings_display_heading")
        self.display_error = QLabel("")
        self.display_error.setObjectName("errorText")
        self.display_error.setWordWrap(True)
        self.display_error.setVisible(False)
        layout.addWidget(self.display_error)

        self.text_size_label = QLabel(t("settings_text_size"))
        layout.addWidget(self.text_size_label)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setObjectName("settingsTextSizeSlider")
        self.size_slider.setRange(round(MIN_SCALE * 100), 150)
        self.size_slider.setSingleStep(5)
        self.size_slider.setValue(125)
        self.size_slider.setAccessibleName(t("settings_text_size"))
        self.size_slider.valueChanged.connect(self._on_size_changed)
        layout.addWidget(self.size_slider)

        self.high_contrast_box = QCheckBox(t("settings_high_contrast"))
        self.high_contrast_box.setObjectName("settingsHighContrast")
        layout.addWidget(self.high_contrast_box)

        self.save_display_button = QPushButton(t("settings_save_display"))
        self.save_display_button.setObjectName("settingsSaveDisplayButton")
        self.save_display_button.clicked.connect(self.save_display)
        layout.addWidget(self.save_display_button)
        self.display_message = QLabel("")
        self.display_message.setObjectName("messageText")
        self.display_message.setWordWrap(True)
        layout.addWidget(self.display_message)

    def _build_lock_section(self, layout: QVBoxLayout) -> None:
        self._section_heading(layout, "settings_security_heading")
        self.lock_label = QLabel(t("settings_lock_label"))
        self.lock_label.setWordWrap(True)
        layout.addWidget(self.lock_label)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.lock_spin = QSpinBox()
        self.lock_spin.setObjectName("settingsLockMinutes")
        self.lock_spin.setRange(0, 240)
        self.lock_spin.setValue(15)
        self.lock_spin.setAccessibleName(t("settings_lock_label"))
        row.addWidget(self.lock_spin)
        self.save_lock_button = QPushButton(t("settings_save_lock"))
        self.save_lock_button.setObjectName("settingsSaveLockButton")
        self.save_lock_button.clicked.connect(self.save_lock)
        row.addWidget(self.save_lock_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.lock_message = QLabel("")
        self.lock_message.setObjectName("messageText")
        self.lock_message.setWordWrap(True)
        layout.addWidget(self.lock_message)

    def _build_users_section(self, layout: QVBoxLayout) -> None:
        self._section_heading(layout, "settings_users_heading")
        self.users_hint = QLabel(t("settings_sections_supervisor_only"))
        self.users_hint.setObjectName("mutedText")
        self.users_hint.setWordWrap(True)
        layout.addWidget(self.users_hint)

        self.users_list = QListWidget()
        self.users_list.setObjectName("settingsUsersList")
        self.users_list.setMaximumHeight(130)
        layout.addWidget(self.users_list)
        self.users_empty = QLabel(t("settings_users_empty"))
        self.users_empty.setObjectName("mutedText")
        self.users_empty.setVisible(False)
        layout.addWidget(self.users_empty)

        add_form = QFormLayout()
        add_form.setSpacing(8)
        self.user_name_input = QLineEdit()
        self.user_name_input.setObjectName("settingsUserNameInput")
        self.user_name_input.setAccessibleName(t("settings_user_name"))
        add_form.addRow(t("settings_user_name"), self.user_name_input)
        self.user_role_combo = QComboBox()
        self.user_role_combo.setObjectName("settingsUserRoleCombo")
        for value, key in USER_ROLES:
            self.user_role_combo.addItem(t(key), value)
        add_form.addRow(t("settings_user_role"), self.user_role_combo)
        self.user_pin_input = QLineEdit()
        self.user_pin_input.setObjectName("settingsUserPinInput")
        self.user_pin_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.user_pin_input.setMaxLength(8)
        self.user_pin_input.setAccessibleName(t("settings_user_pin"))
        add_form.addRow(t("settings_user_pin"), self.user_pin_input)
        layout.addLayout(add_form)

        self.add_user_button = QPushButton(t("settings_add_user"))
        self.add_user_button.setObjectName("settingsAddUserButton")
        self.add_user_button.clicked.connect(self.add_user)
        layout.addWidget(self.add_user_button)

        reset_row = QHBoxLayout()
        reset_row.setSpacing(10)
        self.new_pin_input = QLineEdit()
        self.new_pin_input.setObjectName("settingsNewPinInput")
        self.new_pin_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_pin_input.setMaxLength(8)
        self.new_pin_input.setPlaceholderText(t("settings_new_pin"))
        self.new_pin_input.setAccessibleName(t("settings_new_pin"))
        reset_row.addWidget(self.new_pin_input)
        self.reset_pin_button = QPushButton(t("settings_reset_pin"))
        self.reset_pin_button.setObjectName("settingsResetPinButton")
        self.reset_pin_button.clicked.connect(self.reset_pin)
        reset_row.addWidget(self.reset_pin_button)
        reset_row.addStretch(1)
        layout.addLayout(reset_row)

        self.users_message = QLabel("")
        self.users_message.setObjectName("messageText")
        self.users_message.setWordWrap(True)
        layout.addWidget(self.users_message)

    def _build_backup_section(self, layout: QVBoxLayout) -> None:
        self._section_heading(layout, "settings_backup_heading")
        self.backup_hint = QLabel(t("settings_backup_hint"))
        self.backup_hint.setObjectName("mutedText")
        self.backup_hint.setWordWrap(True)
        layout.addWidget(self.backup_hint)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.backup_folder_input = QLineEdit()
        self.backup_folder_input.setObjectName("settingsBackupFolderInput")
        self.backup_folder_input.setAccessibleName(t("settings_backup_folder_label"))
        self.backup_folder_input.setText(str(Path.home() / "Folio Backups"))
        row.addWidget(self.backup_folder_input, 1)
        self.backup_button = QPushButton(t("settings_backup_button"))
        self.backup_button.setObjectName("settingsBackupButton")
        self.backup_button.clicked.connect(self.make_backup)
        row.addWidget(self.backup_button)
        layout.addLayout(row)

        self.backup_message = QLabel("")
        self.backup_message.setObjectName("messageText")
        self.backup_message.setWordWrap(True)
        layout.addWidget(self.backup_message)

    def _build_ai_section(self, layout: QVBoxLayout) -> None:
        self.ai_heading = QLabel(t("settings_ai_heading"))
        self.ai_heading.setObjectName("subheading")
        layout.addWidget(self.ai_heading)

        self.ai_hint = QLabel(t("settings_ai_hint"))
        self.ai_hint.setObjectName("mutedText")
        self.ai_hint.setWordWrap(True)
        layout.addWidget(self.ai_hint)

        form = QFormLayout()
        form.setSpacing(10)

        self.provider_combo = QComboBox()
        self.provider_combo.setObjectName("settingsProviderCombo")
        for value, text_key in PROVIDER_ITEMS:
            self.provider_combo.addItem(t(text_key), value)
        form.addRow(t("settings_ai_provider_label"), self.provider_combo)

        self.gemini_model_input = QLineEdit()
        self.gemini_model_input.setObjectName("settingsGeminiModelInput")
        self.gemini_model_input.setPlaceholderText(t("settings_gemini_model_placeholder"))
        form.addRow(t("settings_gemini_model_label"), self.gemini_model_input)

        self.gemini_key_input = QLineEdit()
        self.gemini_key_input.setObjectName("settingsGeminiKeyInput")
        self.gemini_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_key_input.setPlaceholderText(t("settings_gemini_key_placeholder"))
        self.gemini_key_input.setAccessibleName(t("settings_gemini_key_label"))
        form.addRow(t("settings_gemini_key_label"), self.gemini_key_input)

        self.ollama_model_input = QLineEdit()
        self.ollama_model_input.setObjectName("settingsOllamaModelInput")
        self.ollama_model_input.setPlaceholderText(t("settings_ollama_model_placeholder"))
        form.addRow(t("settings_ollama_model_label"), self.ollama_model_input)
        layout.addLayout(form)

        self.gemini_model_hint = QLabel(t("settings_gemini_model_hint"))
        self.gemini_model_hint.setObjectName("settingsGeminiModelHint")
        self.gemini_model_hint.setWordWrap(True)
        layout.addWidget(self.gemini_model_hint)

        self.key_status_label = QLabel(t("settings_gemini_key_not_set"))
        self.key_status_label.setObjectName("mutedText")
        self.key_status_label.setWordWrap(True)
        layout.addWidget(self.key_status_label)

        self.key_hint_label = QLabel(t("settings_gemini_key_hint"))
        self.key_hint_label.setObjectName("mutedText")
        self.key_hint_label.setWordWrap(True)
        layout.addWidget(self.key_hint_label)

        self.consent_label = QLabel(t("settings_gemini_consent"))
        self.consent_label.setObjectName("settingsGeminiConsent")
        self.consent_label.setWordWrap(True)
        layout.addWidget(self.consent_label)

        self.usage_label = QLabel(t("settings_ai_usage", today=0, total=0))
        self.usage_label.setObjectName("settingsAiUsage")
        self.usage_label.setWordWrap(True)
        layout.addWidget(self.usage_label)

        self.permission_label = QLabel("")
        self.permission_label.setObjectName("mutedText")
        self.permission_label.setWordWrap(True)
        self.permission_label.setVisible(False)
        layout.addWidget(self.permission_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.save_button = QPushButton(t("settings_ai_save"))
        self.save_button.setObjectName("settingsSaveButton")
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(self.save_button)

        self.test_button = QPushButton(t("settings_ai_test"))
        self.test_button.setObjectName("settingsTestButton")
        self.test_button.clicked.connect(self.test_connection)
        buttons.addWidget(self.test_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.message_label = QLabel("")
        self.message_label.setObjectName("settingsMessage")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

    def _apply_permissions(self) -> None:
        for widget in (
            self.provider_combo,
            self.gemini_model_input,
            self.gemini_key_input,
            self.ollama_model_input,
            self.save_button,
            self.test_button,
        ):
            widget.setEnabled(self._is_supervisor)
        for widget in (
            self.lock_spin,
            self.save_lock_button,
            self.user_name_input,
            self.user_role_combo,
            self.user_pin_input,
            self.add_user_button,
            self.new_pin_input,
            self.reset_pin_button,
            self.backup_folder_input,
            self.backup_button,
        ):
            widget.setEnabled(self._is_supervisor)
        self.users_list.setEnabled(self._is_supervisor)
        if not self._is_supervisor:
            self.permission_label.setText(t("settings_only_supervisor"))
            self.permission_label.setVisible(True)

    # -- diagnostics ------------------------------------------------------
    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.save_button.setEnabled(not busy and self._is_supervisor)
        self.test_button.setEnabled(not busy and self._is_supervisor)
        self.copy_diagnostics_button.setEnabled(not busy)
        self.backup_button.setEnabled(not busy and self._is_supervisor)
        self.backup_folder_input.setEnabled(not busy and self._is_supervisor)

    def _show_diagnostics_failed(self) -> None:
        self.diagnostics_message.setText(t("settings_diagnostics_failed"))

    def _handle_result(self, kind: str, payload: Any) -> None:
        if kind == "diagnostics":
            self._set_busy(False)
            try:
                QApplication.clipboard().setText(str(payload))
            except Exception:  # noqa: BLE001 - copy must never raise
                self._show_diagnostics_failed()
                return
            self.diagnostics_message.setText(t("settings_diagnostics_copied"))
        elif kind == "diagnostics_error":
            self._set_busy(False)
            self._show_diagnostics_failed()
        elif kind == "tested":
            self._set_busy(False)
            result, status = payload
            if status is not None:
                self._apply_status(dict(status))
            if isinstance(result, dict):
                self._show_message(str(result.get("message") or ""))
            else:
                self._show_message(t("settings_test_ok"))
        elif kind == "test_error":
            self._set_busy(False)
            self._show_message(str(payload))
        elif kind == "backed_up":
            self._set_busy(False)
            info = payload
            self.backup_message.setText(
                t(
                    "settings_backup_done",
                    path=str(getattr(info, "path", "")),
                    files=int(getattr(info, "file_count", 0)),
                )
            )
        elif kind == "backup_error":
            self._set_busy(False)
            self.backup_message.setText(str(payload))

    def copy_diagnostics(self) -> str:
        """Copy version, self-test result and the last log lines. No secrets."""
        if self._busy:
            return ""
        self.diagnostics_message.setText(t("settings_diagnostics_working"))
        self._set_busy(True)
        submit(self._tasks, self._diagnostics_worker)
        self._results.drain()
        return ""

    def _diagnostics_worker(self) -> None:
        try:
            text = diagnostics.build_diagnostics(self._config)
        except Exception:  # noqa: BLE001 - copy must never raise
            self._results.put("diagnostics_error")
        else:
            self._results.put("diagnostics", text)

    # -- display ----------------------------------------------------------
    def _show_display_error(self, message: str) -> None:
        self.display_error.setText(message)
        self.display_error.setVisible(bool(message))

    def _on_size_changed(self, value: int) -> None:
        if self._theme is None:
            return
        try:
            self._theme.set_font_scale(value / 100.0)
        except FolioError as exc:
            self._show_display_error(exc.message)

    def save_display(self) -> None:
        if self._theme is None:
            self._show_display_error(t("settings_display_saved"))
            return
        try:
            self._theme.set_font_scale(self.size_slider.value() / 100.0)
            self._theme.set_high_contrast(self.high_contrast_box.isChecked())
        except FolioError as exc:
            self._show_display_error(exc.message)
            return
        self._show_display_error("")
        self.display_message.setText(t("settings_display_saved"))

    # -- lock -------------------------------------------------------------
    def save_lock(self) -> None:
        if self._settings is None or self._actor is None:
            return
        try:
            self._settings.set(self._actor, "lock_after_minutes", str(int(self.lock_spin.value())))
        except FolioError as exc:
            self.lock_message.setText(exc.message)
            return
        self.lock_message.setText(t("settings_lock_saved"))

    # -- users ------------------------------------------------------------
    def _refresh_users(self) -> None:
        self.users_list.clear()
        self._user_items = []
        self.users_empty.setVisible(False)
        if self._users is None or self._actor is None:
            self.users_empty.setVisible(True)
            return
        try:
            items = self._users.list_users(self._actor)
        except FolioError as exc:
            self.users_message.setText(exc.message)
            return
        self._user_items = list(items)
        role_keys = {"operator": "settings_user_role_operator", "supervisor": "settings_user_role_supervisor"}
        for item in self._user_items:
            role_text = t(role_keys.get(item.role, "settings_user_role_operator"))
            self.users_list.addItem(t("settings_users_list", name=item.name, role=role_text))
        self.users_empty.setVisible(not self._user_items)

    def add_user(self) -> None:
        if self._users is None or self._actor is None:
            return
        name = self.user_name_input.text().strip()
        pin = self.user_pin_input.text()
        role = str(self.user_role_combo.currentData() or "operator")
        try:
            self._users.create_user(self._actor, name, role, pin)
        except FolioError as exc:
            self.users_message.setText(exc.message)
            return
        self.user_name_input.clear()
        self.user_pin_input.clear()
        self.users_message.setText(t("settings_user_added"))
        self._refresh_users()

    def reset_pin(self) -> None:
        if self._users is None or self._actor is None:
            return
        row = self.users_list.currentRow()
        if row < 0 or row >= len(self._user_items):
            self.users_message.setText(t("error_user_select"))
            return
        target = self._user_items[row]
        try:
            self._users.reset_pin(self._actor, target.id, self.new_pin_input.text())
        except FolioError as exc:
            self.users_message.setText(exc.message)
            return
        self.new_pin_input.clear()
        self.users_message.setText(t("settings_reset_pin_done"))

    # -- backup -----------------------------------------------------------
    def make_backup(self) -> None:
        if self._backup is None or self._actor is None:
            self.backup_message.setText(t("settings_sections_supervisor_only"))
            return
        if self._busy:
            return
        folder = self.backup_folder_input.text().strip() or str(
            Path.home() / "Folio Backups"
        )
        self.backup_message.setText(t("settings_backup_working"))
        self._set_busy(True)
        submit(self._tasks, self._backup_worker, folder)
        self._results.drain()

    def _backup_worker(self, folder: str) -> None:
        try:
            info = self._backup.create_backup(self._actor, folder)
        except FolioError as exc:
            self._results.put("backup_error", exc.message)
            return
        except Exception:
            logger.exception("Backup task failed")
            self._results.put("backup_error", t("error_backup_write"))
            return
        self._results.put("backed_up", info)

    # -- AI helper --------------------------------------------------------
    def _show_message(self, message: str) -> None:
        self.message_label.setText(message)

    def _apply_status(self, status: dict[str, Any]) -> None:
        provider = str(status.get("provider") or "none")
        index = self.provider_combo.findData(provider)
        self.provider_combo.blockSignals(True)
        self.provider_combo.setCurrentIndex(max(index, 0))
        self.provider_combo.blockSignals(False)
        self.gemini_model_input.setText(str(status.get("gemini_model") or ""))
        self.ollama_model_input.setText(str(status.get("ollama_model") or ""))
        # Never load the saved key into a widget.
        self.gemini_key_input.clear()
        keyring_ok = bool(status.get("keyring_available", True))
        self.gemini_key_input.setEnabled(self._is_supervisor and keyring_ok)
        if not keyring_ok:
            self.key_status_label.setText(t("settings_keyring_unavailable"))
        elif status.get("has_gemini_key"):
            self.key_status_label.setText(t("settings_gemini_key_saved"))
        else:
            self.key_status_label.setText(t("settings_gemini_key_not_set"))
        self.usage_label.setText(
            t(
                "settings_ai_usage",
                today=int(status.get("gemini_calls_today") or 0),
                total=int(status.get("gemini_calls_total") or 0),
            )
        )

    def refresh(self) -> None:
        self._show_message("")
        # Display values.
        if self._theme is not None:
            self.size_slider.blockSignals(True)
            self.size_slider.setValue(round(self._theme.font_scale * 100))
            self.size_slider.blockSignals(False)
            self.high_contrast_box.blockSignals(True)
            self.high_contrast_box.setChecked(bool(self._theme.high_contrast))
            self.high_contrast_box.blockSignals(False)
        # Lock value.
        if self._settings is not None and self._actor is not None:
            try:
                minutes = self._settings.get_int(self._actor, "lock_after_minutes")
                self.lock_spin.setValue(max(0, min(240, minutes)))
            except (FolioError, ValueError):
                self.lock_spin.setValue(15)
        self._refresh_users()
        if self._service is None or self._actor is None:
            self._show_message(t("settings_ai_not_available"))
            return
        try:
            status = self._service.status(self._actor)
        except FolioError as exc:
            self._show_message(exc.message)
            return
        self._apply_status(dict(status))

    def save(self) -> None:
        if self._service is None or self._actor is None:
            self._show_message(t("settings_ai_not_available"))
            return
        provider = str(self.provider_combo.currentData() or "none")
        key = self.gemini_key_input.text().strip()
        try:
            status = self._service.save_settings(
                self._actor,
                provider=provider,
                gemini_model=self.gemini_model_input.text(),
                ollama_model=self.ollama_model_input.text(),
                gemini_api_key=key or None,
            )
        except FolioError as exc:
            self._show_message(exc.message)
            return
        self._apply_status(dict(status))
        self._show_message(t("settings_ai_saved"))

    def test_connection(self) -> None:
        if self._service is None or self._actor is None:
            self._show_message(t("settings_ai_not_available"))
            return
        if self._busy:
            return
        self._show_message(t("settings_testing"))
        self._set_busy(True)
        submit(self._tasks, self._test_worker)
        self._results.drain()

    def _test_worker(self) -> None:
        try:
            result = self._service.test_connection(self._actor)
        except FolioError as exc:
            self._results.put("test_error", exc.message)
            return
        except Exception:
            logger.exception("AI connection test task failed")
            self._results.put("test_error", t("error_ai_service"))
            return
        status = None
        try:
            status = self._service.status(self._actor)
        except FolioError:
            status = None
        self._results.put("tested", (result, status))
