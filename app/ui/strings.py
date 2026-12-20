"""User-facing text for the UI.

The words live in ``app/strings.py`` so that services can use the same plain
language without importing UI code. Import from here in UI modules.
"""

from __future__ import annotations

from app.strings import TEXT, t

__all__ = ["TEXT", "t"]
