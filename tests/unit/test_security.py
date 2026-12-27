"""Phase 0 security tests: PIN hashing, lockout, permissions, decorators."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from datetime import UTC, datetime, timedelta

import pytest

from app import services as services_pkg
from app.errors import AccountLocked, AuthenticationError, PermissionDenied, ValidationError
from app.security.permissions import (
    PERMISSIONS,
    ROLES,
    SYSTEM_ACTOR,
    ActorContext,
    check_permission,
    has_decorator,
)
from app.security.pins import hash_pin, verify_pin
from app.security.roles import Role, require_role

NOW = datetime(2026, 12, 20, 9, 0, 0, tzinfo=UTC)


# -- PIN hashing ---------------------------------------------------------
def test_pin_is_hashed_with_salt_and_verifies():
    first = hash_pin("2468")
    second = hash_pin("2468")
    assert first != second
    assert "2468" not in first
    assert verify_pin(first, "2468") is True
    assert verify_pin(first, "1357") is False
    assert verify_pin("not-a-hash", "2468") is False


def test_pin_is_not_stored_in_plain_text(context, supervisor):
    from app.db.models import User

    with context.db.session() as session:
        user = session.get(User, supervisor.id)
        assert "2468" not in user.pin_hash
        assert user.pin_hash.startswith("$argon2")


# -- sign-in and lockout -------------------------------------------------
def test_sign_in_returns_actor_context(context, supervisor):
    actor = context.users.sign_in("ada boss", "2468", now=NOW)
    assert actor.user_id == supervisor.id
    assert actor.name == "Ada Boss"
    assert actor.role == "supervisor"


def test_wrong_pin_reports_tries_left(context, supervisor):
    with pytest.raises(AuthenticationError) as exc:
        context.users.sign_in("Ada Boss", "0000", now=NOW)
    assert "5 tries" in str(exc.value) or "4 tries" in exc.value.message
    assert "4 tries left" in exc.value.message


def test_five_wrong_pins_lock_the_account(context, supervisor):
    for attempt in range(4):
        with pytest.raises(AuthenticationError) as exc:
            context.users.sign_in("Ada Boss", "0000", now=NOW)
        assert not isinstance(exc.value, AccountLocked)
        assert (4 - attempt) >= 1

    with pytest.raises(AccountLocked) as locked:
        context.users.sign_in("Ada Boss", "0000", now=NOW)
    assert "10 minutes" in locked.value.message

    # Even the correct PIN is refused while locked.
    with pytest.raises(AccountLocked):
        context.users.sign_in("Ada Boss", "2468", now=NOW + timedelta(minutes=1))

    # After the lockout time passes, the correct PIN works again.
    actor = context.users.sign_in("Ada Boss", "2468", now=NOW + timedelta(minutes=11))
    assert actor.role == "supervisor"


def test_successful_sign_in_resets_failed_attempts(context, supervisor):
    with pytest.raises(AuthenticationError):
        context.users.sign_in("Ada Boss", "0000", now=NOW)
    context.users.sign_in("Ada Boss", "2468", now=NOW)
    with pytest.raises(AuthenticationError) as exc:
        context.users.sign_in("Ada Boss", "0000", now=NOW)
    assert "4 tries left" in exc.value.message


def test_unknown_user_gets_plain_message(context, supervisor):
    with pytest.raises(AuthenticationError) as exc:
        context.users.sign_in("Nobody", "2468", now=NOW)
    assert exc.value.message == "That PIN is not correct. Please try again."


def test_audit_rows_written_for_user_creation_and_sign_in(context, supervisor):
    boss = context.users.sign_in("Ada Boss", "2468", now=NOW)
    events = context.audit.list_events(boss)
    actions = [event.action for event in events]
    assert "create_user" in actions
    assert "sign_in" in actions
    assert all(event.event_class == "admin" for event in events)


def test_pin_format_and_first_run_guards(context):
    with pytest.raises(ValidationError):
        context.users.create_first_supervisor(SYSTEM_ACTOR, "", "2468")
    with pytest.raises(ValidationError):
        context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada", "12")
    with pytest.raises(ValidationError):
        context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada", "abcd")
    with pytest.raises(ValidationError):
        context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada", "123456789")
    context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada", "2468")
    with pytest.raises(ValidationError):
        context.users.create_first_supervisor(SYSTEM_ACTOR, "Second", "1357")


def test_only_supervisor_manages_users(context, supervisor):
    sup_actor = context.users.sign_in("Ada Boss", "2468", now=NOW)
    ada_id = context.users.create_user(sup_actor, "Ada", "operator", "1357")
    operator_actor = context.users.sign_in("Ada", "1357", now=NOW)
    assert operator_actor.user_id == ada_id
    with pytest.raises(PermissionDenied):
        context.users.create_user(operator_actor, "Bob", "operator", "1111")
    new_id = context.users.create_user(sup_actor, "Bob", "operator", "1111")
    assert new_id == 3
    assert [u.name for u in context.users.list_users(sup_actor)] == ["Ada Boss", "Ada", "Bob"]
    with pytest.raises(ValidationError) as exc:
        # Duplicate names are refused with a plain message.
        context.users.create_user(sup_actor, "bob", "operator", "2222")
    assert "already a user with this name" in exc.value.message


def test_role_checks():
    require_role("supervisor", [Role.SUPERVISOR])
    with pytest.raises(PermissionDenied):
        require_role("operator", [Role.SUPERVISOR])


# -- permission matrix ---------------------------------------------------
@pytest.mark.parametrize("action", sorted(PERMISSIONS))
@pytest.mark.parametrize("role", ROLES)
def test_every_action_matches_the_matrix(action, role):
    actor = ActorContext(user_id=None if role == "system" else 1, name="Test", role=role)
    if PERMISSIONS[action][role]:
        check_permission(actor, action)
    else:
        with pytest.raises(PermissionDenied):
            check_permission(actor, action)


# Rows of the permission matrix from specification 16.6, checked explicitly.
MATRIX_SPOT_CHECKS = [
    ("import_documents", {"operator": True, "supervisor": True, "system": True}),
    ("cancel_import_job", {"operator": True, "supervisor": True, "system": False}),
    ("resume_unfinished_jobs", {"operator": False, "supervisor": True, "system": True}),
    ("approve_document", {"operator": False, "supervisor": True, "system": False}),
    ("manage_users", {"operator": False, "supervisor": True, "system": False}),
    ("read_audit_log", {"operator": False, "supervisor": True, "system": False}),
    ("search_documents", {"operator": True, "supervisor": True, "system": False}),
    ("generate_letters", {"operator": True, "supervisor": True, "system": True}),
    ("run_automations", {"operator": False, "supervisor": True, "system": True}),
    ("prioritise_email", {"operator": False, "supervisor": True, "system": True}),
    ("ask_assistant", {"operator": True, "supervisor": True, "system": False}),
    ("manage_ai_privacy", {"operator": False, "supervisor": True, "system": False}),
    ("manage_ai_settings", {"operator": False, "supervisor": True, "system": False}),
    ("run_retention", {"operator": False, "supervisor": True, "system": False}),
    ("manage_backup", {"operator": False, "supervisor": True, "system": False}),
]


@pytest.mark.parametrize("action,expected", MATRIX_SPOT_CHECKS)
def test_matrix_rows_from_spec(action, expected):
    assert PERMISSIONS[action] == expected


def test_unknown_role_is_rejected():
    actor = ActorContext(user_id=1, name="X", role="admin")
    with pytest.raises(ValidationError):
        check_permission(actor, "import_documents")


# -- decorator coverage --------------------------------------------------
def _service_classes():
    for module_info in pkgutil.iter_modules(services_pkg.__path__):
        module = importlib.import_module(f"app.services.{module_info.name}")
        for _name, obj in inspect.getmembers(module, inspect.isclass):
            if obj.__module__ == module.__name__ and not _name.endswith("Error"):
                yield module.__name__, obj


def test_every_public_service_method_has_authorize_decorator():
    missing = []
    checked = 0
    for module_name, cls in _service_classes():
        for name, member in inspect.getmembers(cls, inspect.isfunction):
            if name.startswith("_"):
                continue
            checked += 1
            if not has_decorator(member):
                missing.append(f"{module_name}.{cls.__name__}.{name}")
    assert checked > 0
    assert not missing, f"public service methods without @authorize: {missing}"


def test_service_methods_have_a_registered_action():
    for _module_name, cls in _service_classes():
        for name, member in inspect.getmembers(cls, inspect.isfunction):
            if name.startswith("_"):
                continue
            action = getattr(member, "folio_action", None)
            assert action in PERMISSIONS
