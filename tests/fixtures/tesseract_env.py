"""Point the test run at a local Tesseract when the machine has no system one.

On a normal Windows machine Tesseract is installed in PATH (spec 16.2) and
this does nothing. On the Linux build machine Tesseract is extracted under
``.apt/tess`` (ignored by git) and this adds its folders to the environment.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESS_ROOT = ROOT / ".apt" / "tess"
TESS_BIN = TESS_ROOT / "usr" / "bin" / "tesseract"
TESS_LIB = TESS_ROOT / "usr" / "lib" / "x86_64-linux-gnu"
TESS_DATA = TESS_ROOT / "usr" / "share" / "tesseract-ocr" / "5" / "tessdata"


def configure_local_tesseract() -> bool:
    """Add the local Tesseract folders to PATH, LD_LIBRARY_PATH and TESSDATA_PREFIX."""
    if not TESS_BIN.exists():
        return False
    path = os.environ.get("PATH", "")
    if str(TESS_BIN.parent) not in path.split(os.pathsep):
        os.environ["PATH"] = str(TESS_BIN.parent) + os.pathsep + path
    ld_path = os.environ.get("LD_LIBRARY_PATH", "")
    if str(TESS_LIB) not in ld_path.split(os.pathsep):
        os.environ["LD_LIBRARY_PATH"] = (
            str(TESS_LIB) + (os.pathsep + ld_path if ld_path else "")
        )
    if "TESSDATA_PREFIX" not in os.environ and TESS_DATA.exists():
        os.environ["TESSDATA_PREFIX"] = str(TESS_DATA)
    return True
