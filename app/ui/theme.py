"""Theme manager: text size and high contrast through Qt stylesheets.

Base text is 16 pt. The font scale runs from 1.0 to 1.5, which gives 16 to
24 pt. Both values are stored in app_settings.
"""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from app.security.permissions import ActorContext
from app.services.settings_service import SettingsService

BASE_FONT_PT = 16
MIN_FONT_PT = 16
MAX_FONT_PT = 24
MIN_SCALE = 1.0
MAX_SCALE = 1.5
SCALE_SETTING = "font_scale"
CONTRAST_SETTING = "high_contrast"


def clamp_scale(scale: float) -> float:
    return max(MIN_SCALE, min(MAX_SCALE, float(scale)))


def point_size_for_scale(scale: float) -> int:
    """Font size in points for a scale, clamped to 16-24 pt."""
    return max(MIN_FONT_PT, min(MAX_FONT_PT, round(BASE_FONT_PT * clamp_scale(scale))))


class ThemeManager:
    def __init__(self, settings: SettingsService, actor: ActorContext):
        self._settings = settings
        self._actor = actor

    @property
    def font_scale(self) -> float:
        try:
            return clamp_scale(self._settings.get_float(self._actor, SCALE_SETTING))
        except ValueError:
            return 1.25

    @property
    def font_point_size(self) -> int:
        return point_size_for_scale(self.font_scale)

    @property
    def high_contrast(self) -> bool:
        return self._settings.get_bool(self._actor, CONTRAST_SETTING)

    def set_font_scale(self, scale: float) -> None:
        self._settings.set(self._actor, SCALE_SETTING, f"{clamp_scale(scale):.2f}")
        self.apply()

    def set_high_contrast(self, enabled: bool) -> None:
        self._settings.set_bool(self._actor, CONTRAST_SETTING, bool(enabled))
        self.apply()

    def stylesheet(self, font_pt: int | None = None, high_contrast: bool | None = None) -> str:
        font_pt = self.font_point_size if font_pt is None else font_pt
        high_contrast = self.high_contrast if high_contrast is None else high_contrast
        if high_contrast:
            bg, fg = "#000000", "#ffffff"
            button_bg, button_fg = "#141414", "#ffffff"
            button_hover = "#2b2b2b"
            field_bg = "#000000"
            border = "#ffffff"
            accent = "#ffff00"
            muted = "#e6e6e6"
            error_fg = "#ff8080"
        else:
            bg, fg = "#f4f1ea", "#1d1d1b"
            button_bg, button_fg = "#ffffff", "#1d1d1b"
            button_hover = "#e8e3d8"
            field_bg = "#ffffff"
            border = "#6b6459"
            accent = "#0b5fff"
            muted = "#4a463f"
            error_fg = "#9b1c1c"
        return f"""
        QWidget {{ background-color: {bg}; color: {fg}; font-size: {font_pt}pt; }}
        QMainWindow, QDialog {{ background-color: {bg}; }}
        QLabel#heading {{ font-size: {font_pt + 8}pt; font-weight: 700; }}
        QLabel#subheading {{ font-size: {font_pt + 2}pt; font-weight: 600; }}
        QLabel#mutedText {{ color: {muted}; font-size: {font_pt}pt; }}
        QLabel#errorText {{ color: {error_fg}; font-size: {font_pt}pt; font-weight: 600; }}
        QLabel#messageText {{ font-size: {font_pt}pt; font-weight: 600; }}
        QPushButton#homeButton {{
            font-size: {font_pt + 2}pt; font-weight: 600;
            padding: 22px 24px; min-height: 88px; text-align: left;
            background-color: {button_bg}; color: {button_fg};
            border: 3px solid {border}; border-radius: 12px;
        }}
        QPushButton#homeButton:hover, QPushButton#homeButton:focus {{
            border-color: {accent}; border-width: 4px; background-color: {button_hover};
        }}
        QPushButton#backButton {{
            font-size: {font_pt}pt; padding: 12px 20px;
            background-color: {button_bg}; color: {button_fg};
            border: 2px solid {border}; border-radius: 8px;
        }}
        QPushButton {{
            font-size: {font_pt}pt; padding: 10px 18px;
            background-color: {button_bg}; color: {button_fg};
            border: 2px solid {border}; border-radius: 8px;
        }}
        QPushButton:hover {{ background-color: {button_hover}; }}
        QPushButton:focus {{ border: 3px solid {accent}; }}
        QLineEdit {{
            font-size: {font_pt}pt; padding: 8px;
            background-color: {field_bg}; color: {fg};
            border: 2px solid {border}; border-radius: 6px;
        }}
        QLineEdit:focus {{ border: 3px solid {accent}; }}
        QListWidget {{ font-size: {font_pt}pt; background-color: {field_bg}; color: {fg};
            border: 2px solid {border}; border-radius: 8px; }}
        QPlainTextEdit {{
            font-size: {font_pt}pt; padding: 8px;
            background-color: {field_bg}; color: {fg};
            border: 2px solid {border}; border-radius: 6px;
        }}
        """

    def apply(self, app: QApplication | None = None) -> None:
        app = app or QApplication.instance()
        if app is None:
            return
        font = QFont(app.font())
        font.setPointSize(self.font_point_size)
        app.setFont(font)
        app.setStyleSheet(self.stylesheet())
