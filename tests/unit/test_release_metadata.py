"""Release metadata tests: one version stamp, license, installer version."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from app import __version__
from app.main import main

ROOT = Path(__file__).resolve().parents[2]


def test_version_is_one_stamp_in_pyproject_and_app():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    assert "version" not in project or project.get("version") == __version__
    assert data["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "app.__version__"}
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)


def test_installer_has_matching_default_version():
    text = (ROOT / "packaging" / "folio.iss").read_text(encoding="utf-8")
    assert f'#define MyAppVersion "{__version__}"' in text


def test_license_file_exists_and_pyproject_mentions_it():
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "All rights reserved" in license_text
    assert "MIT License" not in license_text
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["license"]["text"] == "All rights reserved"


def test_version_is_0_9_0():
    assert __version__ == "0.9.0"


def test_version_command_prints_version(capsys):
    assert main(["--version"]) == 0
    out = capsys.readouterr().out.strip()
    assert out == f"Folio {__version__}"
