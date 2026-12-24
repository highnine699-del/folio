"""Local usage ledger helpers. Records usage only; no limits or billing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.db.models import UsageLedger

GEMINI_CALLS_FEATURE = "gemini_calls"


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def record_usage(
    session_factory: Any,
    feature: str = GEMINI_CALLS_FEATURE,
    units: int = 1,
) -> None:
    """Add one usage row. A ledger failure never breaks the caller."""
    if session_factory is None:
        return
    try:
        with session_factory.begin() as session:
            session.add(
                UsageLedger(
                    feature=str(feature),
                    units=int(units),
                    at=datetime.now(UTC).isoformat(),
                )
            )
    except Exception:  # noqa: BLE001
        return


def usage_today(session_factory: Any, feature: str = GEMINI_CALLS_FEATURE) -> int:
    """Total units recorded today for one feature."""
    if session_factory is None:
        return 0
    try:
        with session_factory() as session:
            rows = (
                session.query(UsageLedger)
                .filter(UsageLedger.feature == str(feature))
                .all()
            )
        day = _today()
        return sum(
            int(row.units or 0) for row in rows if str(row.at or "").startswith(day)
        )
    except Exception:  # noqa: BLE001
        return 0


def usage_total(session_factory: Any, feature: str = GEMINI_CALLS_FEATURE) -> int:
    """Total units recorded for one feature across all days."""
    if session_factory is None:
        return 0
    try:
        with session_factory() as session:
            rows = (
                session.query(UsageLedger)
                .filter(UsageLedger.feature == str(feature))
                .all()
            )
        return sum(int(row.units or 0) for row in rows)
    except Exception:  # noqa: BLE001
        return 0
