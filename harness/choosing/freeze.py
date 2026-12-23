"""Write FROZEN.json: the hashes a scored run must match.

    python harness/choosing/freeze.py --reason "why"

Freeze before the first scored run. After one, a new freeze starts a new test:
earlier results no longer score.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choosing_common as common  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reason", help="why the files are frozen now")
    ap.add_argument("--check", action="store_true", help="only say whether the files match")
    a = ap.parse_args(argv)
    if a.check:
        problems = common.frozen_problems()
        print("\n".join(problems) or "The files match FROZEN.json.")
        return 1 if problems else 0
    if not a.reason:
        ap.error("say why with --reason")
    text = json.dumps({"reason": a.reason, "files": common.file_hashes()}, indent=1) + "\n"
    with open(common.FROZEN, "w", encoding="utf-8", newline="\n") as out:     # 3.9 write_text has no newline
        out.write(text)
    print("Wrote %s" % common.FROZEN)
    return 0


if __name__ == "__main__":
    sys.exit(main())
