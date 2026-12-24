"""Settings screen: AI helper provider, model names, Gemini key and test button.

The Gemini API key is entered by a supervisor and saved in the keyring only.
The key field is always empty on load and after save, so a saved key is never
shown again.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.errors import FolioError
from app.ui.strings import t

PROVIDER_ITEMS: tuple[tuple[str, str], ...] = (
    ("none", "settings_ai_provider_none"),
    ("gemini", "settings_ai_provider_gemini"),
    ("ollama", "settings_ai_provider_ollama"),
)


class SettingsScreen(QWidget):
    back_requested = Signal()

    def __init__(
        self,
        ai_settings: Any = None,
        actor: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("settingsScreen")
        self._service = ai_settings
        self._actor = actor
        self._is_supervisor = bool(
            actor is not None and getattr(actor, "role", "") == "supervisor"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 28)
        layout.setSpacing(12)

        self.heading = QLabel(t("settings_title"))
        self.heading.setObjectName("heading")
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)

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

        self.usage_label = QLabel(
            t("settings_ai_usage", today=0, total=0)
        )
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

        layout.addStretch(1)

        self.back_button = QPushButton(t("settings_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(self.back_requested.emit)
        layout.addWidget(self.back_button)

        for widget in (
            self.provider_combo,
            self.gemini_model_input,
            self.gemini_key_input,
            self.ollama_model_input,
            self.save_button,
            self.test_button,
        ):
            widget.setEnabled(self._is_supervisor)
        if not self._is_supervisor:
            self.permission_label.setText(t("settings_only_supervisor"))
            self.permission_label.setVisible(True)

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
        self._show_message("")
        try:
            result = self._service.test_connection(self._actor)
        except FolioError as exc:
            self._show_message(exc.message)
            return
        try:
            status = self._service.status(self._actor)
            self._apply_status(dict(status))
        except FolioError:
            pass
        if isinstance(result, dict):
            self._show_message(str(result.get("message") or ""))
        else:
            self._show_message(t("settings_test_ok"))
