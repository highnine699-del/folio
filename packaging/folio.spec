# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Folio (onedir, windowed).

Build from the project root:
    python -m PyInstaller --noconfirm --clean packaging/folio.spec

The frozen app looks for alembic.ini and app/db/migrations under sys._MEIPASS
(see app/resources.py). Those files are added as data below.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "alembic.ini"), "."),
    (str(ROOT / "app" / "db" / "migrations"), str(Path("app") / "db" / "migrations")),
]
templates = ROOT / "templates"
if templates.is_dir():
    datas.append((str(templates), "templates"))

hiddenimports = (
    collect_submodules("app")
    + collect_submodules("keyring.backends")
    + collect_submodules("sqlalchemy.dialects.sqlite")
    + collect_submodules("googleapiclient")
    + collect_submodules("google_auth_oauthlib")
)

a = Analysis(
    [str(ROOT / "app" / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Folio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Folio",
)
