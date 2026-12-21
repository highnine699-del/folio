"""Layering rule: services never import UI code; UI never touches the database."""

from __future__ import annotations

import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2] / "app"

NON_UI_DIRS = ("services", "pipeline", "ai", "db", "security", "workers", "letters", "connectors", "automation")
UI_FORBIDDEN = ("PySide6", "app.ui")


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
            # ``from app import ui`` style imports.
            for alias in node.names:
                modules.add(f"{node.module}.{alias.name}")
    return modules


def _matches(module: str, forbidden: tuple[str, ...]) -> bool:
    return any(module == f or module.startswith(f + ".") for f in forbidden)


def _python_files(folder: Path):
    return sorted(p for p in folder.rglob("*.py") if "__pycache__" not in p.parts)


def test_services_db_security_workers_never_import_ui_code():
    violations: list[str] = []
    for sub in NON_UI_DIRS:
        for path in _python_files(APP_ROOT / sub):
            for module in _imported_modules(path):
                if _matches(module, UI_FORBIDDEN):
                    violations.append(f"{path.relative_to(APP_ROOT)} imports {module}")
    # Shared plain-language strings live in app/strings.py and are not UI code.
    for module in _imported_modules(APP_ROOT / "strings.py"):
        if _matches(module, UI_FORBIDDEN):
            violations.append(f"strings.py imports {module}")
    assert not violations, "layering rule broken: " + "; ".join(violations)


def test_ui_never_imports_the_database_or_sqlalchemy():
    violations: list[str] = []
    for path in _python_files(APP_ROOT / "ui"):
        for module in _imported_modules(path):
            if _matches(
                module,
                (
                    "sqlalchemy",
                    "app.db",
                    "app.workers",
                    "app.main",
                    "app.pipeline",
                    "app.ai",
                    "app.letters",
                    "app.connectors",
                    "app.automation",
                ),
            ):
                violations.append(f"{path.relative_to(APP_ROOT)} imports {module}")
    assert not violations, "UI must call services only: " + "; ".join(violations)
