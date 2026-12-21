"""Users and sign-in: first-run supervisor, PIN sign-in with lockout.

A PIN is never stored or logged. Only the Argon2id hash goes in the database.
Lockout limits come from app_settings (pin_max_attempts, pin_lockout_minutes).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session, sessionmaker

from app import strings
from app.db.models import User, utcnow
from app.errors import AccountLocked, AuthenticationError, NotFoundError, ValidationError
from app.security.permissions import SYSTEM_ACTOR, ActorContext, authorize
from app.security.pins import hash_pin, verify_pin
from app.services.audit_service import AuditService
from app.services.settings_service import SettingsService

PIN_PATTERN = re.compile(r"^[0-9]{4,8}$")


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


@dataclass(frozen=True)
class UserInfo:
    id: int
    name: str
    role: str


class UserService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        settings: SettingsService,
        audit: AuditService,
    ):
        self._session_factory = session_factory
        self._settings = settings
        self._audit = audit

    # -- helpers ---------------------------------------------------------
    def _validate_name(self, name: str) -> str:
        clean = (name or "").strip()
        if not clean:
            raise ValidationError(strings.t("error_name_required"))
        return clean

    def _validate_pin(self, pin: str) -> str:
        if not isinstance(pin, str) or not PIN_PATTERN.match(pin):
            raise ValidationError(strings.t("error_pin_format"))
        return pin

    # -- first-run state -------------------------------------------------
    @authorize("check_first_run")
    def needs_setup(self, actor: ActorContext | None = None) -> bool:
        """True when there is no user yet (first run)."""
        with self._session_factory() as session:
            return session.query(User.id).first() is None

    @authorize("complete_first_run")
    def create_first_supervisor(
        self,
        actor: ActorContext | None,
        name: str,
        pin: str,
    ) -> UserInfo:
        """Create the first supervisor during first-run setup."""
        clean_name = self._validate_name(name)
        self._validate_pin(pin)
        with self._session_factory.begin() as session:
            if session.query(User.id).first() is not None:
                raise ValidationError(strings.t("error_setup_done"))
            user = User(
                name=clean_name,
                role="supervisor",
                pin_hash=hash_pin(pin),
                failed_attempts=0,
                locked_until=None,
                created_at=utcnow(),
            )
            session.add(user)
            session.flush()
            info = UserInfo(id=user.id, name=user.name, role=user.role)
        self._audit.record(SYSTEM_ACTOR, "admin", "create_user", clean_name)
        return info

    @authorize("start_local_session")
    def start_local_session(self, actor: ActorContext | None = None) -> ActorContext:
        """Return the first supervisor as the local session actor.

        There is no sign-in screen yet (docs/ASSUMPTIONS.md, A-015). This
        method is allowed only without a signed-in actor.
        """
        with self._session_factory() as session:
            user = (
                session.query(User)
                .filter(User.role == "supervisor")
                .order_by(User.id)
                .first()
            )
            if user is None:
                raise ValidationError(strings.t("error_setup_not_done"))
            return ActorContext(user_id=user.id, name=user.name, role=user.role)

    # -- sign-in ---------------------------------------------------------
    @authorize("sign_in")
    def sign_in(
        self,
        name: str,
        pin: str,
        *,
        now: datetime | None = None,
    ) -> ActorContext:
        """Sign in with name and PIN. Applies lockout. Returns the ActorContext."""
        now_dt = now or datetime.now(UTC)
        clean_name = (name or "").strip()
        max_attempts = self._settings.get_int(SYSTEM_ACTOR, "pin_max_attempts")
        lock_minutes = self._settings.get_int(SYSTEM_ACTOR, "pin_lockout_minutes")

        with self._session_factory() as session:
            user = (
                session.query(User)
                .filter(func.lower(User.name) == clean_name.lower())
                .first()
                if clean_name
                else None
            )
            if user is None:
                raise AuthenticationError(strings.t("error_pin_incorrect"))
            user_id, user_name, user_role = user.id, user.name, user.role
            pin_hash = user.pin_hash
            locked_until = user.locked_until
            failed_attempts = user.failed_attempts

        # Locked accounts are refused before the PIN is checked.
        if locked_until:
            locked_dt = _parse_time(locked_until)
            if locked_dt > now_dt:
                minutes = max(1, math.ceil((locked_dt - now_dt).total_seconds() / 60))
                raise AccountLocked(strings.t("error_account_locked", minutes=minutes))
            failed_attempts = 0

        if not verify_pin(pin_hash, pin or ""):
            failed_attempts += 1
            with self._session_factory.begin() as session:
                user = session.get(User, user_id)
                if user is None:
                    raise AuthenticationError(strings.t("error_pin_incorrect"))
                if failed_attempts >= max_attempts:
                    user.failed_attempts = failed_attempts
                    user.locked_until = (now_dt + timedelta(minutes=lock_minutes)).isoformat(
                        timespec="seconds"
                    )
                    locked = True
                else:
                    user.failed_attempts = failed_attempts
                    user.locked_until = None
                    locked = False
            self._audit.record(
                ActorContext(user_id=user_id, name=user_name, role=user_role),
                "admin",
                "sign_in_failed",
                user_name,
            )
            if locked:
                raise AccountLocked(
                    strings.t("error_account_locked", minutes=lock_minutes)
                )
            left = max_attempts - failed_attempts
            tries = strings.t("error_try_one" if left == 1 else "error_try_many")
            raise AuthenticationError(
                strings.t("error_pin_incorrect_left", left=left, tries=tries)
            )

        with self._session_factory.begin() as session:
            user = session.get(User, user_id)
            if user is not None:
                user.failed_attempts = 0
                user.locked_until = None
        actor = ActorContext(user_id=user_id, name=user_name, role=user_role)
        self._audit.record(actor, "admin", "sign_in", user_name)
        return actor

    # -- user management (supervisor only) -------------------------------
    @authorize("manage_users")
    def create_user(self, actor: ActorContext, name: str, role: str, pin: str) -> int:
        clean_name = self._validate_name(name)
        self._validate_pin(pin)
        if role not in ("operator", "supervisor"):
            raise ValidationError(strings.t("error_role_invalid"))
        with self._session_factory.begin() as session:
            exists = (
                session.query(User.id)
                .filter(func.lower(User.name) == clean_name.lower())
                .first()
            )
            if exists is not None:
                raise ValidationError(strings.t("error_user_name_taken"))
            user = User(
                name=clean_name,
                role=role,
                pin_hash=hash_pin(pin),
                failed_attempts=0,
                locked_until=None,
                created_at=utcnow(),
            )
            session.add(user)
            session.flush()
            user_id = user.id
        self._audit.record(actor, "admin", "create_user", clean_name)
        return user_id

    @authorize("manage_users")
    def reset_pin(self, actor: ActorContext, user_id: int, new_pin: str) -> None:
        self._validate_pin(new_pin)
        with self._session_factory.begin() as session:
            user = session.get(User, user_id)
            if user is None:
                raise NotFoundError(strings.t("error_user_not_found"))
            user.pin_hash = hash_pin(new_pin)
            user.failed_attempts = 0
            user.locked_until = None
            target = user.name
        self._audit.record(actor, "admin", "reset_pin", target)

    @authorize("manage_users")
    def list_users(self, actor: ActorContext) -> list[UserInfo]:
        with self._session_factory() as session:
            rows = session.query(User).order_by(User.id).all()
            return [UserInfo(id=row.id, name=row.name, role=row.role) for row in rows]
