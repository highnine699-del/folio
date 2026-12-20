"""Typed access to the app_settings table."""

from __future__ import annotations

from sqlalchemy.orm import Session, sessionmaker

from app.config import DEFAULT_SETTINGS
from app.db.models import AppSetting
from app.security.permissions import ActorContext, authorize


class SettingsService:
    def __init__(self, session_factory: sessionmaker[Session]):
        self._session_factory = session_factory

    @authorize("read_settings")
    def get(self, actor: ActorContext, key: str) -> str:
        with self._session_factory() as session:
            row = session.get(AppSetting, key)
            if row is not None:
                return row.value
        return DEFAULT_SETTINGS.get(key, "")

    @authorize("change_settings")
    def set(self, actor: ActorContext, key: str, value: str) -> None:
        with self._session_factory.begin() as session:
            row = session.get(AppSetting, key)
            if row is None:
                session.add(AppSetting(key=key, value=str(value)))
            else:
                row.value = str(value)

    @authorize("read_settings")
    def get_float(self, actor: ActorContext, key: str) -> float:
        return float(self.get(actor, key))

    @authorize("read_settings")
    def get_int(self, actor: ActorContext, key: str) -> int:
        return int(self.get(actor, key))

    @authorize("read_settings")
    def get_bool(self, actor: ActorContext, key: str) -> bool:
        return self.get(actor, key).strip().lower() in ("on", "1", "true", "yes")

    @authorize("change_settings")
    def set_bool(self, actor: ActorContext, key: str, value: bool) -> None:
        self.set(actor, key, "on" if value else "off")

    @authorize("read_settings")
    def as_dict(self, actor: ActorContext) -> dict[str, str]:
        with self._session_factory() as session:
            rows = session.query(AppSetting).all()
            return {row.key: row.value for row in rows}
