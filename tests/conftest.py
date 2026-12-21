"""Shared test fixtures.

Qt runs headless (offscreen). Every test gets its own temporary data folder
and its own freshly migrated database under tmp_path.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(FIXTURES_DIR) not in sys.path:
    sys.path.insert(0, str(FIXTURES_DIR))

from tesseract_env import configure_local_tesseract

configure_local_tesseract()

import pytest

from app.config import AppConfig
from app.main import AppContext, build_context
from app.security.permissions import SYSTEM_ACTOR
from app.services.user_service import UserInfo


@pytest.fixture
def data_root(tmp_path):
    return tmp_path / "folio-data"


@pytest.fixture
def context(data_root) -> AppContext:
    ctx = build_context(data_root)
    try:
        yield ctx
    finally:
        ctx.close()


@pytest.fixture
def supervisor(context) -> UserInfo:
    return context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada Boss", "2468")


@pytest.fixture
def sample_config(data_root) -> AppConfig:
    config = AppConfig(data_root=data_root)
    config.ensure_dirs()
    return config
