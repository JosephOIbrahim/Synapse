"""Check one model server under its two names, and time both.

    hython scripts/localhost_probe.py --port 8080 --out localhost.json

Only the model list and the server's details are read; no question is sent and nothing is changed. The two
rows should give the same location, and neither should take a second.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))


def main() -> int:
    options = argparse.ArgumentParser()
    options.add_argument("--port", type=int, required=True)
    options.add_argument("--out", required=True)
    given = options.parse_args()
    from synapse.panel import connections
    rows = []
    for host in ("127.0.0.1", "localhost"):
        endpoint = "http://%s:%d/v1/chat/completions" % (host, given.port)
        listed = connections.check_connection(connections.ConnectionSpec("custom", connections.UNNAMED, endpoint), "")
        model = listed.models[0] if listed.models else connections.UNNAMED
        began = time.monotonic()
        got = connections.check_connection(connections.ConnectionSpec("custom", model, endpoint), "")
        rows.append({"host": host, "ok": got.ok, "location": got.facts.location if got.facts else got.message,
                     "seconds": round(time.monotonic() - began, 2)})
        print(rows[-1], flush=True)
    right = rows[0]["location"] == rows[1]["location"] and all(row["ok"] and row["seconds"] < 1 for row in rows)
    Path(given.out).write_text(json.dumps({"rows": rows, "matches": right}, indent=1) + "\n", encoding="utf-8")
    print("match" if right else "differ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
