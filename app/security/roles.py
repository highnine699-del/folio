"""Two roles: operator and supervisor."""

from __future__ import annotations

from enum import Enum

from app import strings
from app.errors import PermissionDenied


class Role(str, Enum):
    OPERATOR = "operator"
    SUPERVISOR = "supervisor"


def parse_role(value: str) -> Role:
    try:
        return Role(value)
    except ValueError as exc:
        raise ValueError(f"Unknown role: {value!r}") from exc


def require_role(role: str, allowed: tuple[Role, ...] | list[Role]) -> None:
    """Raise PermissionDenied with a plain message when the role is not allowed."""
    if parse_role(role) not in [parse_role(r.value) for r in allowed]:
        raise PermissionDenied(strings.t("error_supervisor_required"))
