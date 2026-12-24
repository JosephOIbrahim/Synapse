"""Compare a rendered sequence from before a change with the one after it, as SYNAPSE would.

    python what_moved.py --before D:/r/a.$F4.exr --after D:/r/b.$F4.exr --first 1 --last 48 --name "the sand"

Run it with the worker's Python, or set SYNAPSE's worker variable to it. Prints the lines
SYNAPSE would show, and with --out saves every frame's answer. Reads the frames only.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "python"), str(ROOT)]

from synapse.host import retina_worker  # noqa: E402
from synapse.sight import words  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", required=True)
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--last", type=int, required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    os.environ.setdefault(retina_worker.ENV_VAR, sys.executable)
    ends, got = [args.before, args.after], []
    # The host refuses to run on a main thread, because in Houdini that would freeze it.
    thread = threading.Thread(target=lambda: got.append(retina_worker.run_sequence(
        "change", ends, args.first, args.last, workers=args.workers, roots=sorted({os.path.dirname(e) for e in ends}))))
    thread.start()
    thread.join()
    if not got:
        return 1
    for line in words.sequence_lines(got[0], name=args.name):
        print(line)
    if got[0].why_cpu:
        print("Not on the card: " + got[0].why_cpu)
    print("%.1f s for %d frames" % (got[0].took_ms / 1000, len(got[0].rows)))
    if args.out:
        args.out.write_text(json.dumps(asdict(got[0]), indent=1) + "\n", encoding="utf-8")
    return 0 if got[0].rows else 1


if __name__ == "__main__":
    sys.exit(main())
