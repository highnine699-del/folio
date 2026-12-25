"""First-run setup: two short steps, no technical knowledge needed.

Step 1: language and text size.
Step 2: create the first supervisor (name and PIN) and choose the archive
folder and the scan folder. Finishing creates the supervisor and the folders.
"""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import tesseract as tesseract_lookup
from app.config import AppConfig
from app.errors import FolioError
from app.security.permissions import SYSTEM_ACTOR
from app.services.settings_service import SettingsService
from app.services.user_service import UserService
from app.ui.strings import t
from app.ui.theme import MIN_SCALE, ThemeManager

PIN_PATTERN = re.compile(r"^[0-9]{4,8}$")


class FirstRunWizard(QWidget):
    finished = Signal()

    def __init__(
        self,
        config: AppConfig,
        users: UserService,
        settings: SettingsService,
        theme: ThemeManager,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._config = config
        self._users = users
        self._settings = settings
        self._theme = theme

        self.setObjectName("firstRunWizard")
        self.setWindowTitle(t("setup_window_title"))
        self.resize(820, 720)

        root = QVBoxLayout(self)
        root.setContentsMargins(32, 28, 32, 28)
        root.setSpacing(16)

        self.stack = QStackedWidget()
        root.addWidget(self.stack)

        self.stack.addWidget(self._build_step_1())
        self.stack.addWidget(self._build_step_2())

        self.tesseract_label = QLabel("")
        self.tesseract_label.setObjectName("tesseractMissingLabel")
        self.tesseract_label.setWordWrap(True)
        root.addWidget(self.tesseract_label)
        self._check_tesseract()
        self._show_step(1)

    def _check_tesseract(self) -> None:
        configured = tesseract_lookup.configured_path(self._settings, SYSTEM_ACTOR)
        found = tesseract_lookup.find_tesseract(configured)
        self.tesseract_label.setText("" if found is not None else t("tesseract_missing_steps"))
        self.tesseract_label.setVisible(found is None)

    # -- step 1: language and text size ----------------------------------
    def _build_step_1(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(16)

        self.step1_label = QLabel(t("setup_step_1"))
        self.step1_label.setObjectName("subheading")
        layout.addWidget(self.step1_label)

        heading = QLabel(t("setup_welcome"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        intro = QLabel(t("setup_intro"))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        language = QLabel(t("setup_language"))
        layout.addWidget(language)

        self.text_size_label = QLabel(t("setup_text_size"))
        self.text_size_label.setObjectName("subheading")
        layout.addWidget(self.text_size_label)

        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setObjectName("textSizeSlider")
        self.size_slider.setRange(round(MIN_SCALE * 100), 150)
        self.size_slider.setSingleStep(5)
        self.size_slider.setPageStep(5)
        self.size_slider.setValue(round(self._theme.font_scale * 100))
        self.size_slider.setAccessibleName(t("setup_text_size"))
        self.size_slider.valueChanged.connect(self._on_slider_changed)
        layout.addWidget(self.size_slider)

        self.preview_label = QLabel(t("setup_text_size_preview"))
        self.preview_label.setObjectName("setupPreview")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        layout.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.next_button = QPushButton(t("setup_next"))
        self.next_button.setObjectName("nextButton")
        self.next_button.clicked.connect(lambda: self._show_step(2))
        buttons.addWidget(self.next_button)
        layout.addLayout(buttons)
        return page

    def _on_slider_changed(self, value: int) -> None:
        self._theme.set_font_scale(value / 100.0)

    # -- step 2: supervisor and folders ----------------------------------
    def _build_step_2(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(12)

        self.step2_label = QLabel(t("setup_step_2"))
        self.step2_label.setObjectName("subheading")
        layout.addWidget(self.step2_label)

        heading = QLabel(t("setup_supervisor_name"))
        heading.setObjectName("heading")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        hint = QLabel(t("setup_first_supervisor_hint"))
        hint.setObjectName("mutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)

        form = QFormLayout()
        form.setSpacing(10)

        self.name_input = QLineEdit()
        self.name_input.setObjectName("supervisorNameInput")
        self.name_input.setAccessibleName(t("setup_supervisor_name"))
        form.addRow(t("setup_supervisor_name"), self.name_input)

        self.pin_input = QLineEdit()
        self.pin_input.setObjectName("supervisorPinInput")
        self.pin_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin_input.setMaxLength(8)
        self.pin_input.setAccessibleName(t("setup_supervisor_pin"))
        form.addRow(t("setup_supervisor_pin"), self.pin_input)

        pin_hint = QLabel(t("setup_supervisor_pin_hint"))
        pin_hint.setObjectName("mutedText")
        pin_hint.setWordWrap(True)
        form.addRow("", pin_hint)

        self.confirm_input = QLineEdit()
        self.confirm_input.setObjectName("supervisorPinConfirmInput")
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.setMaxLength(8)
        self.confirm_input.setAccessibleName(t("setup_confirm_pin"))
        form.addRow(t("setup_confirm_pin"), self.confirm_input)

        self.archive_input = QLineEdit(str(self._config.archive_dir))
        self.archive_input.setObjectName("archiveFolderInput")
        self.archive_input.setAccessibleName(t("setup_archive_folder"))
        form.addRow(t("setup_archive_folder"), self._folder_row(self.archive_input, True))

        archive_hint = QLabel(t("setup_archive_folder_hint"))
        archive_hint.setObjectName("mutedText")
        archive_hint.setWordWrap(True)
        form.addRow("", archive_hint)

        self.incoming_input = QLineEdit(str(self._config.incoming_dir))
        self.incoming_input.setObjectName("incomingFolderInput")
        self.incoming_input.setAccessibleName(t("setup_incoming_folder"))
        form.addRow(t("setup_incoming_folder"), self._folder_row(self.incoming_input, False))

        incoming_hint = QLabel(t("setup_incoming_folder_hint"))
        incoming_hint.setObjectName("mutedText")
        incoming_hint.setWordWrap(True)
        form.addRow("", incoming_hint)

        layout.addLayout(form)
        layout.addStretch(1)

        buttons = QHBoxLayout()
        self.back_button = QPushButton(t("setup_back"))
        self.back_button.setObjectName("backButton")
        self.back_button.clicked.connect(lambda: self._show_step(1))
        buttons.addWidget(self.back_button)
        buttons.addStretch(1)
        self.finish_button = QPushButton(t("setup_finish"))
        self.finish_button.setObjectName("finishButton")
        self.finish_button.clicked.connect(self._finish)
        buttons.addWidget(self.finish_button)
        layout.addLayout(buttons)
        return page

    def _folder_row(self, field: QLineEdit, is_archive: bool) -> QWidget:
        row = QWidget()
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(field, 1)
        button = QPushButton(t("setup_browse"))
        button.clicked.connect(lambda: self._browse(field, is_archive))
        box.addWidget(button)
        return row

    def _browse(self, field: QLineEdit, is_archive: bool) -> None:
        start = field.text().strip() or str(self._config.data_root)
        chosen = QFileDialog.getExistingDirectory(self, t("setup_archive_folder" if is_archive else "setup_incoming_folder"), start)
        if chosen:
            field.setText(chosen)

    # -- navigation and finish -------------------------------------------
    def _show_step(self, step: int) -> None:
        self.stack.setCurrentIndex(step - 1)
        if step == 1:
            self.size_slider.setFocus()
        else:
            self.error_label.setVisible(False)
            self.name_input.setFocus()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _finish(self) -> None:
        name = self.name_input.text().strip()
        pin = self.pin_input.text()
        confirm = self.confirm_input.text()
        archive_text = self.archive_input.text().strip()
        incoming_text = self.incoming_input.text().strip()

        if not name:
            self._show_error(t("error_name_required"))
            self.name_input.setFocus()
            return
        if not PIN_PATTERN.match(pin):
            self._show_error(t("error_pin_format"))
            self.pin_input.setFocus()
            return
        if pin != confirm:
            self._show_error(t("error_pin_mismatch"))
            self.confirm_input.setFocus()
            return
        if not archive_text or not incoming_text:
            self._show_error(t("error_folder_unusable"))
            return

        archive_path = Path(archive_text).expanduser()
        incoming_path = Path(incoming_text).expanduser()
        try:
            archive_path.mkdir(parents=True, exist_ok=True)
            incoming_path.mkdir(parents=True, exist_ok=True)
        except OSError:
            self._show_error(t("error_folder_unusable"))
            return

        try:
            self._users.create_first_supervisor(SYSTEM_ACTOR, name, pin)
        except FolioError as exc:
            self._show_error(exc.message)
            return

        self._settings.set(SYSTEM_ACTOR, "archive_root", str(archive_path))
        self._settings.set(SYSTEM_ACTOR, "incoming_folder", str(incoming_path))
        self.finished.emit()
