"""Audit log service: who did what.

The audit log is insert-only from the application's point of view. Opening
or exporting a document writes a read event; metadata changes write a change
event; user, connector, automation, template and retention actions write an
admin event. Search queries are never stored.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.db.models import AuditLog, utcnow
from app.security.permissions import ActorContext, authorize

EVENT_CLASSES = ("read", "change", "admin")


@dataclass(frozen=True)
class AuditFilters:
    event_class: str | None = None
    user_id: int | None = None
    limit: int = 100


@dataclass(frozen=True)
class AuditEvent:
    id: int
    user_id: int | None
    event_class: str
    action: str
    target: str | None
    at: str


class AuditService:
    def __init__(self, session_factory: sessionmaker[Session]):
        self._session_factory = session_factory

    @authorize("record_audit")
    def record(
        self, actor: ActorContext, event_class: str, action: str, target: str | None = None
    ) -> None:
        """Insert one audit row. Internal helper used by the other services."""
        if event_class not in EVENT_CLASSES:
            raise ValueError(f"Unknown audit event class: {event_class!r}")
        user_id = actor.user_id if actor.role != "system" else None
        with self._session_factory.begin() as session:
            session.add(
                AuditLog(
                    user_id=user_id,
                    event_class=event_class,
                    action=action,
                    target=target,
                    at=utcnow(),
                )
            )

    @authorize("read_audit_log")
    def list_events(self, actor: ActorContext, filters: AuditFilters | None = None) -> list[AuditEvent]:
        filters = filters or AuditFilters()
        with self._session_factory() as session:
            query = session.query(AuditLog)
            if filters.event_class is not None:
                query = query.filter(AuditLog.event_class == filters.event_class)
            if filters.user_id is not None:
                query = query.filter(AuditLog.user_id == filters.user_id)
            rows = query.order_by(AuditLog.id.desc()).limit(filters.limit).all()
            return [
                AuditEvent(
                    id=row.id,
                    user_id=row.user_id,
                    event_class=row.event_class,
                    action=row.action,
                    target=row.target,
                    at=row.at,
                )
                for row in rows
            ]
