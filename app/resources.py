"""Paths to files that ship with Folio.

The same paths must work from the source tree and from a PyInstaller bundle.
In a bundle PyInstaller unpacks data files under ``sys._MEIPASS`` (onedir
bundle root). From source they live in the project root. Logs and user data
never go here: they stay in the user data folder (see app.config).
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False)) and bool(getattr(sys, "_MEIPASS", ""))


def bundle_root() -> Path:
    """Folder that holds bundled resources, or the project root from source."""
    if is_frozen():
        return Path(str(sys._MEIPASS))
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> Path:
    """Return the path to one bundled resource."""
    return bundle_root().joinpath(*parts)


def alembic_ini_path() -> Path:
    return resource_path("alembic.ini")


def migrations_dir() -> Path:
    return resource_path("app", "db", "migrations")


def templates_dir() -> Path:
    """Bundled default templates (none are shipped yet; path is stable)."""
    return resource_path("templates")
