"""Cook-check every H22 knowledge card on one or more Houdini builds, headless.

    python -B harness/knowledge_cook/run_cook.py --scratch <dir> [--build 22.0.400 ...] [--only t1,t2]

Each (build, topic) runs in its own hython process (cook_one.py) with a timeout, so a crash
or a hang costs one card, not the run. hython is isolated: HOME and the preference folder
point into --scratch (the preference path carries __HVER__, or Houdini ignores it), the
package dir is unset, so no installed SYNAPSE package loads. Nothing outside --scratch is
written. Results: <scratch>/<build>/<topic>.json plus <scratch>/summary.json.

Run only when the machine is quiet: no Houdini, no other hython, no release checks.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TREE = HERE.parents[1]
INDEX = TREE / "rag" / "documentation" / "_metadata" / "semantic_index.json"
SFX = Path(r"C:\Program Files\Side Effects Software")


def _env(scratch: Path) -> dict:
    env = dict(os.environ)
    for k in ("HOUDINI_PACKAGE_DIR", "PYTHONPATH", "PYTHONHOME", "ANTHROPIC_AUTH_TOKEN",
              "ANTHROPIC_BASE_URL"):
        env.pop(k, None)
    (scratch / "home").mkdir(parents=True, exist_ok=True)
    (scratch / "pref").mkdir(parents=True, exist_ok=True)
    (scratch / "temp").mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(scratch / "home")
    env["HOUDINI_USER_PREF_DIR"] = str(scratch / "pref" / "houdini__HVER__")
    env["TEMP"] = env["TMP"] = str(scratch / "temp")
    env["HOUDINI_NO_START_PAGE_SPLASH"] = "1"
    return env


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scratch", required=True)
    ap.add_argument("--build", action="append", default=None)
    ap.add_argument("--only", default="")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()

    scratch = Path(a.scratch).resolve()
    if TREE in scratch.parents or scratch == TREE:
        sys.exit("refusing: --scratch must be outside the repository")
    builds = a.build or ["22.0.400", "22.0.429"]
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    topics = sorted(t for t, v in index.items() if isinstance(v, dict) and "h22_card" in v)
    if a.only:
        want = set(a.only.split(","))
        topics = [t for t in topics if t in want]
    env = _env(scratch)

    summary: dict = {"index": str(INDEX.relative_to(TREE)), "builds": {}}
    for build in builds:
        hython = SFX / f"Houdini {build}" / "bin" / "hython.exe"
        if not hython.is_file():
            summary["builds"][build] = {"error": f"no hython at {hython}"}
            continue
        bdir = scratch / build
        bdir.mkdir(parents=True, exist_ok=True)
        rows = {}
        for i, topic in enumerate(topics, 1):
            out = bdir / f"{topic}.json"
            tmp = scratch / "work" / build / topic
            tmp.mkdir(parents=True, exist_ok=True)
            t0 = time.perf_counter()
            try:
                cp = subprocess.run(
                    [str(hython), str(HERE / "cook_one.py"), str(INDEX), topic, str(out), str(tmp)],
                    env=env, cwd=str(tmp), capture_output=True, text=True, timeout=a.timeout)
                tail = (cp.stdout + cp.stderr)[-1200:]
                rc = cp.returncode
            except subprocess.TimeoutExpired:
                tail, rc = f"timeout after {a.timeout}s", -1
            secs = round(time.perf_counter() - t0, 1)
            rec = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
            rows[topic] = {
                "rc": rc, "seconds": secs,
                "structural_ok": rec.get("structural", {}).get("ok"),
                "cook_pass": rec.get("cook", {}).get("pass"),
                "error": rec.get("cook", {}).get("error") or (None if out.is_file() else tail),
                "houdini": rec.get("build"),
            }
            print(f"[{build} {i}/{len(topics)}] {topic}: structural={rows[topic]['structural_ok']} "
                  f"cook={rows[topic]['cook_pass']} ({secs}s)", flush=True)
        summary["builds"][build] = rows
    (scratch / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for build, rows in summary["builds"].items():
        if "error" in rows:
            print(build, rows["error"]); continue
        s = sum(1 for r in rows.values() if r["structural_ok"])
        c = sum(1 for r in rows.values() if r["cook_pass"])
        print(f"{build}: structural {s}/{len(rows)}, cooked {c}/{len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
