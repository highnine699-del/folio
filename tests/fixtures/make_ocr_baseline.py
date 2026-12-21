"""Measure the OCR baseline on the degraded scans and write ocr_baseline.json."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent
if str(FIXTURES_DIR) not in sys.path:
    sys.path.insert(0, str(FIXTURES_DIR))

from tesseract_env import configure_local_tesseract


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default=str(FIXTURES_DIR / "ocr_baseline.json"),
        help="where to write the baseline numbers",
    )
    args = parser.parse_args()
    configure_local_tesseract()

    from ocr_eval import make_baseline

    from app.main import build_context
    from app.security.permissions import SYSTEM_ACTOR

    with tempfile.TemporaryDirectory(prefix="folio-ocr-baseline-") as temp:
        root = Path(temp)
        context = build_context(root / "data")
        try:
            context.users.create_first_supervisor(SYSTEM_ACTOR, "Ada Boss", "2468")
            actor = context.users.sign_in("Ada Boss", "2468")
            baseline = make_baseline(context, actor, root / "work")
        finally:
            context.close()
    Path(args.out).write_text(
        json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(baseline, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
