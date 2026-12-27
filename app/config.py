"""Application configuration: data folders and default settings.

Everything stored by Folio lives under one data root. All stored paths are
relative to that root. Paths are handled with pathlib only.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import platformdirs

APP_NAME = "Folio"
APP_AUTHOR = "Folio"

# Defaults from the specification, section 16.4. Stored as text in app_settings.
DEFAULT_SETTINGS: dict[str, str] = {
    "font_scale": "1.25",
    "high_contrast": "off",
    "ocr_language": "eng",
    "ocr_confidence_threshold": "70",
    "ai_provider": "none",
    "gemini_model": "",
    "ollama_model": "",
    "email_assist_enabled": "off",
    "email_assist_allow_ai": "off",
    "allow_ai_read_documents": "off",
    "lock_after_minutes": "15",
    "pin_max_attempts": "5",
    "pin_lockout_minutes": "10",
    "archive_root": "",
    "incoming_folder": "",
    "tesseract_path": "",
}

SUBFOLDERS = (
    "originals",
    "derivatives",
    "journal",
    "archive",
    "incoming",
    "templates",
    "letters",
    "logs",
    "db",
    "settings",
    "recycle",
)


def default_data_root() -> Path:
    """Return the platform user data folder for Folio.

    The FOLIO_DATA_DIR environment variable overrides it (used by tests and
    portable installs).
    """
    override = os.environ.get("FOLIO_DATA_DIR")
    if override:
        return Path(override).expanduser()
    return Path(platformdirs.user_data_dir(APP_NAME, APP_AUTHOR))


@dataclass(frozen=True)
class AppConfig:
    """Folder layout under the data root."""

    data_root: Path

    @property
    def originals_dir(self) -> Path:
        return self.data_root / "originals"

    @property
    def derivatives_dir(self) -> Path:
        return self.data_root / "derivatives"

    @property
    def archive_dir(self) -> Path:
        return self.data_root / "archive"

    @property
    def journal_dir(self) -> Path:
        return self.data_root / "journal"

    @property
    def incoming_dir(self) -> Path:
        return self.data_root / "incoming"

    @property
    def templates_dir(self) -> Path:
        return self.data_root / "templates"

    @property
    def letters_dir(self) -> Path:
        return self.data_root / "letters"

    @property
    def logs_dir(self) -> Path:
        return self.data_root / "logs"

    @property
    def settings_dir(self) -> Path:
        return self.data_root / "settings"

    @property
    def recycle_dir(self) -> Path:
        return self.data_root / "recycle"

    @property
    def db_dir(self) -> Path:
        return self.data_root / "db"

    @property
    def db_path(self) -> Path:
        return self.db_dir / "folio.db"

    @property
    def log_path(self) -> Path:
        return self.logs_dir / "folio.log"

    def ensure_dirs(self) -> None:
        """Create every data folder if it does not exist yet."""
        for sub in SUBFOLDERS:
            (self.data_root / sub).mkdir(parents=True, exist_ok=True)


def get_config(data_root: Path | str | None = None) -> AppConfig:
    root = Path(data_root).expanduser() if data_root is not None else default_data_root()
    return AppConfig(data_root=root)
