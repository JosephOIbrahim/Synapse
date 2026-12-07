"""SYNAPSE scorecard - one frozen measure of whether a change made SYNAPSE better.

    python harness/scorecard/run.py --split evolve|holdout|all --out <dir>
           [--repo <tree>] [--parts recall,utility,latency,build,bench] [--runs N]
           [--model M] [--no-model] [--bench-json <run_bench --json output>]

FROZEN (harness/protected_paths.txt). A loop run may read it, never edit it.

What it scores, each tagged general or by domain (solaris / sop / cop / memory):

  recall   (memory)  first-try recall at the model boundary, false recalls,
                     and a model-free store-then-recall round trip
  utility            bench v3 score per split (read from a run_bench --json
                     result; never runs or edits the bench), first-call tool
                     success on a fixed prompt set, tool-schema tokens per tier
  latency  (sop / solaris)  p50/p95 of fixed handler ops at two scene sizes,
                     headless hython on scratch scenes
  build    (solaris / sop)  network-build latency: typed line -> wired network,
                     split into model time (load, prompt read = time to first
                     token, generation), tool round trips and Houdini build/cook
                     time, at two scene sizes; the local model, and Claude
                     when ANTHROPIC_API_KEY is set. One case is marked the
                     headline rig: its wired-at time leads the summary.

Fixtures: questions.json and prompts.json are the committed, neutral sets.
A copy in fixtures_private/ (git-ignored, this machine only) wins when present;
SCORECARD_FIXTURES=public forces the committed set. The card records which ran.

The scorer and the tree it scores are separate: --repo names the tree, every
probe runs in a child process that imports synapse from that tree and proves
it did (synapse_file in the output). So this one scorer can score master, a
loop candidate, or any other checkout, with the same questions.

UNMEASURED IS NOT ZERO. A part that cannot run (model down, Houdini GUI open,
no hython, no bench result) is reported with its reason and no number.

Holdout: --split evolve never reads or prints a holdout item. The substrate
loop's scorecard metric always asks for evolve.

Scoring a substrate (Moneta, Hanish, Octavius) for a release:

    --target-name moneta --target-repo <worktree> --import-name moneta
    --target-pythonpath <worktree>/src     (repeatable; targets.json downstream_pythonpath)

Every probe then runs with that path first on PYTHONPATH, so SYNAPSE imports
the candidate substrate. Before any part runs, the card proves it: the module
must resolve to a file inside --target-repo, and the card's "target" block
records the module file, that repo's HEAD and its git common dir (a loop
worktree and its repo share one). A target that does not resolve there stops
the run: a card never claims a substrate it did not import. "repo"/"head"
stay the SYNAPSE tree that did the scoring.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYNAPSE_ROOT = HERE.parents[1]
# recall_moneta: the recall questions with a scratch Moneta store behind the
# tree's memory layer (probe_recall --backend moneta). Opt-in: it needs moneta
# importable, so it is not a default part.
PARTS = ("recall", "recall_moneta", "utility", "latency", "build", "bench")
DEFAULT_PARTS = ("recall", "utility", "latency", "build")
CLAUDE_BUILD_MODEL = "claude-sonnet-5-5"
# The local model is this machine's choice, not the tree's.
DEFAULT_MODEL = os.environ.get("SYNAPSE_SCORECARD_MODEL", "")
SCORER_FILES = ("run.py", "probe_recall.py", "probe_utility.py", "probe_latency.py", "probe_build.py")
FIXTURE_FILES = ("questions.json", "prompts.json")


def fixture_record() -> dict:
    """Which fixture set each probe will read, with its hash (mirrors probe_recall.fixture)."""
    out = {}
    for f in FIXTURE_FILES:
        private = HERE / "fixtures_private" / f
        use_private = os.environ.get("SCORECARD_FIXTURES", "").lower() != "public" and private.exists()
        path = private if use_private else HERE / f
        out[f] = {"set": "private" if use_private else "public", "sha256": sha256(path)}
    return out

# Only an artist's Houdini GUI blocks the GPU parts. hython is NOT on this list:
# the latency part runs headless hython itself.
GUI_PROCESSES = ("houdini", "houdinifx", "houdinicore", "happrentice", "hindie")
CLEARED_ENV = ("PYTHONPATH", "SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_MODE")
HYTHON_DEFAULT = r"C:\Program Files\Side Effects Software\Houdini 22.0.400\bin\hython.exe"

# bench v3 categories -> scorecard tags
BENCH_TAGS = {"expression": "sop", "sop": "sop", "usd": "solaris", "cop": "cop", "memory": "memory"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_head(repo: str) -> str | None:
    p = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() or None


#: Set by main() from --target-pythonpath: the candidate substrate goes first.
TARGET_PYTHONPATH: list[str] = []


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in CLEARED_ENV}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONWARNINGS"] = "ignore"
    if TARGET_PYTHONPATH:
        env["PYTHONPATH"] = os.pathsep.join(TARGET_PYTHONPATH)
    return env


def _git(repo: str, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, env=env)
    return p.stdout.strip() if p.returncode == 0 else ""


def resolve_target(name: str, repo: str, import_name: str, cwd: str) -> dict:
    """Where the child processes will import the substrate from, proven before
    scoring. Raises SystemExit when it is not a file inside repo."""
    p = subprocess.run([sys.executable, "-c", f"import {import_name}; print({import_name}.__file__)"],
                       capture_output=True, text=True, env=child_env(), cwd=cwd, timeout=120)
    module_file = p.stdout.strip().splitlines()[-1] if p.returncode == 0 and p.stdout.strip() else ""
    root = Path(repo).resolve()
    if not module_file or not Path(module_file).resolve().is_relative_to(root):
        raise SystemExit(f"scorecard: {import_name} resolves to {module_file or 'nothing'} "
                         f"({(p.stderr or '').strip()[-300:]}), not inside {root}: refusing to score")
    head, common = _git(str(root), "rev-parse", "HEAD"), _git(str(root), "rev-parse", "--git-common-dir")
    if not head or not common:
        raise SystemExit(f"scorecard: {root} is not a git checkout: refusing to score")
    common_dir = Path(common) if Path(common).is_absolute() else root / common
    return {"name": name, "repo": str(root), "head": head, "import_name": import_name,
            "module_file": str(Path(module_file).resolve()), "git_common_dir": str(common_dir.resolve()),
            "pythonpath": list(TARGET_PYTHONPATH)}


def gui_houdini_open(lister=None) -> tuple[bool, str]:
    """Fail closed: an unreadable process list counts as open."""
    sys.path.insert(0, str(SYNAPSE_ROOT / "harness" / "substrate_loop"))
    import houdini_guard
    state, detail = houdini_guard.check(GUI_PROCESSES, lister=lister)
    return state != houdini_guard.CLEAR, f"{state} {' '.join(detail)}".strip()


def run_child(cmd, out_file: Path, timeout: int, env=None) -> tuple[dict | None, str]:
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env or child_env(),
                           cwd=str(HERE))
    except subprocess.TimeoutExpired:
        return None, f"timed out after {timeout}s"
    except FileNotFoundError as exc:
        return None, f"not found: {exc}"
    if p.returncode != 0 or not out_file.exists():
        return None, f"exit {p.returncode}: {(p.stderr or p.stdout)[-600:]}"
    data = json.loads(out_file.read_text(encoding="utf-8"))
    data["_wall_s"] = round(time.time() - t0, 1)
    return data, ""


# ---------------------------------------------------------------- bench v3

def bench_by_split(bench_result: dict, manifest: dict, split: str) -> dict:
    """run_bench --json rows scored per split, with run_bench's own rule:
    inconclusive leaves the denominator; nothing scored is unknown, not zero."""
    wanted = set()
    for name in (("evolve", "holdout") if split == "all" else (split,)):
        wanted |= set(manifest.get("split", {}).get(name, []))
    rows = [r for r in bench_result.get("results", []) if r.get("id") in wanted]
    scored = [r for r in rows if r.get("verdict") in ("pass", "fail")]
    tw = sum(r["weight"] for r in scored)
    pw = sum(r["weight"] for r in scored if r["verdict"] == "pass")
    return {"competence": round(pw / tw, 4) if tw else None, "scored": len(scored),
            "inconclusive": sum(r.get("verdict") == "inconclusive" for r in rows),
            "tasks": len(wanted), "missing": sorted(wanted - {r.get("id") for r in rows})}


def part_bench(args, repo: str) -> dict:
    manifest_path = Path(repo, "harness", "bench", "manifest.json")
    if not manifest_path.exists():
        return {"unmeasured": f"no bench manifest at {manifest_path}"}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not args.bench_json:
        return {"unmeasured": ("no bench result given (--bench-json). run_bench drives the shipped "
                               "worker on the Claude floor and needs a live tool endpoint; the "
                               "scorecard never runs it on its own"),
                "manifest_sha256": sha256(manifest_path)}
    res = json.loads(Path(args.bench_json).read_text(encoding="utf-8"))
    return {"manifest_sha256": sha256(manifest_path), "source": str(args.bench_json),
            "by_split": {args.split: bench_by_split(res, manifest, args.split)}}


# ---------------------------------------------------------------- the parts

def part_recall(args, repo, tmp: Path, gpu_ok: bool, why_not: str, backend: str = "jsonl") -> dict:
    out = tmp / f"recall_{backend}.json"
    cmd = [sys.executable, "-B", str(HERE / "probe_recall.py"), "--repo", repo, "--split", args.split,
           "--backend", backend,
           "--model", args.model, "--runs", str(args.runs), "--out", str(out)]
    if args.no_model or not gpu_ok:
        cmd.append("--no-model")
    data, err = run_child(cmd, out, timeout=args.timeout)
    if data is None:
        return {"unmeasured": err}
    if not gpu_ok and not args.no_model:
        data["model"] = {"unmeasured": why_not}
    return data


def part_utility(args, repo, tmp: Path, gpu_ok: bool, why_not: str) -> dict:
    out = tmp / "utility.json"
    cmd = [sys.executable, "-B", str(HERE / "probe_utility.py"), "--repo", repo, "--split", args.split,
           "--model", args.model, "--out", str(out)]
    if args.no_model or not gpu_ok:
        cmd.append("--no-model")
    data, err = run_child(cmd, out, timeout=args.timeout)
    if data is None:
        return {"unmeasured": err}
    if not gpu_ok and not args.no_model:
        data["first_call"] = {"unmeasured": why_not}
    return data


def hython_env(args, tmp: Path):
    hython = args.hython or os.environ.get("SCORECARD_HYTHON") or HYTHON_DEFAULT
    if not Path(hython).exists():
        return None, None
    env = child_env()
    env.pop("HOME", None)  # Git Bash HOME makes hython load a different prefs folder
    prefs = tmp / "hprefs" / "houdini__HVER__"
    prefs.parent.mkdir(parents=True, exist_ok=True)
    env["HOUDINI_USER_PREF_DIR"] = str(prefs)
    return hython, env


def part_latency(args, repo, tmp: Path) -> dict:
    hython, env = hython_env(args, tmp)
    if hython is None:
        return {"unmeasured": "hython not found"}
    out = tmp / "latency.json"
    cmd = [hython, "-s", str(HERE / "probe_latency.py"), "--repo", repo, "--reps", str(args.reps),
           "--out", str(out)]
    data, err = run_child(cmd, out, timeout=args.timeout, env=env)
    return data if data is not None else {"unmeasured": err}


def part_build(args, repo, tmp: Path, gpu_ok, why_not) -> dict:
    hython, env = hython_env(args, tmp)
    if hython is None:
        return {"unmeasured": "hython not found"}
    legs = {}
    if args.no_model or not gpu_ok:
        legs["local"] = {"unmeasured": "--no-model" if args.no_model else why_not}
    else:
        out = tmp / "build_local.json"
        cmd = [hython, "-s", str(HERE / "probe_build.py"), "--repo", repo, "--split", args.split,
               "--model", args.model, "--provider", args.build_provider, "--out", str(out)]
        if args.build_provider == "custom":
            cmd += ["--endpoint", args.endpoint]
        data, err = run_child(cmd, out, timeout=args.timeout, env=env)
        legs["local"] = data if data is not None else {"unmeasured": err}
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        legs["claude"] = {"unmeasured": "no ANTHROPIC_API_KEY in this environment"}
    else:
        out = tmp / "build_claude.json"
        cmd = [hython, "-s", str(HERE / "probe_build.py"), "--repo", repo, "--split", args.split,
               "--model", CLAUDE_BUILD_MODEL, "--provider", "anthropic", "--out", str(out)]
        data, err = run_child(cmd, out, timeout=args.timeout, env=env)
        legs["claude"] = data if data is not None else {"unmeasured": err}
    return {"legs": legs}


# ---------------------------------------------------------------- results

def flatten(card: dict) -> list[dict]:
    """One row per number, each tagged general or by domain."""
    rows = []
    split = card["split"]

    def add(metric, value, tag, better, **extra):
        rows.append({"metric": metric, "value": value, "tag": tag, "split": split,
                     "better": better, **extra})

    rc = card["parts"].get("recall", {})
    h = (rc.get("handler") or {}).get("summary")
    if h:
        add("recall.roundtrip_hits", h["hits"], "memory", "max", of=h["positives"])
        add("recall.roundtrip_false_recall", h["false_recall"], "memory", "min")
    for k, s in enumerate((rc.get("model") or {}).get("per_run") or []):
        add("recall.first_try_hits", s["hits"], "memory", "max", of=s["positives"], run=k)
        add("recall.false_recall", s["false_recall"], "memory", "min", run=k)
        add("recall.empty_replies", s["empty_replies"], "memory", "min", run=k)
    ut = card["parts"].get("utility", {})
    for tier, v in ((ut.get("schema") or {}).items()):
        if isinstance(v, dict):
            add(f"schema_tokens.{tier}", v["approx_tokens"], "general", "min", n_tools=v["n_tools"])
    fc = ut.get("first_call") or {}
    if "rows" in fc:
        add("first_call.success", fc["success"], "general", "max", of=fc["n"])
        doms: dict[str, list[int]] = {}
        for r in fc["rows"]:
            d = doms.setdefault(r["domain"], [0, 0])
            d[0] += r["outcome"] == "success"
            d[1] += 1
        for dom, (ok, n) in sorted(doms.items()):
            add(f"first_call.success.{dom}", ok, dom, "max", of=n)
    for key, op in ((card["parts"].get("latency") or {}).get("ops") or {}).items():
        if "p50" in op:
            add(f"latency.{key}.p50_ms", op["p50"], op["domain"], "min")
            add(f"latency.{key}.p95_ms", op["p95"], op["domain"], "min")
    for leg, data in (((card["parts"].get("build") or {}).get("legs")) or {}).items():
        for r in data.get("rows") or []:
            if r.get("wall_s") is None:
                continue
            extra = {"case": r["id"], "size": r["size"], "leg": leg, "passed": r.get("passed")}
            for k in ("wall_s", "model_s", "tools_s", "cook_s"):
                add(f"build.{k}", r[k], r["domain"], "min", **extra)
            add("build.round_trips", r["round_trips"], r["domain"], "min", **extra)
    for sp, b in (((card["parts"].get("bench") or {}).get("by_split")) or {}).items():
        add("bench_v3.competence", b["competence"], "general", "max", bench_split=sp)
    return rows


def headline(card: dict) -> dict:
    """The few numbers the loop and the summary read. None means unmeasured."""
    hl: dict = {}
    rc = card["parts"].get("recall", {})
    h = (rc.get("handler") or {}).get("summary")
    if h:
        hl["recall_roundtrip"] = f"{h['hits']}/{h['positives']}"
        hl["recall_roundtrip_rate"] = round(h["hits"] / h["positives"], 4) if h["positives"] else None
        hl["roundtrip_false_recall"] = h["false_recall"]
    runs = (rc.get("model") or {}).get("per_run") or []
    if runs:
        hits = [s["hits"] for s in runs]
        pos = runs[0]["positives"]
        hl["recall_first_try"] = " ".join(f"{x}/{pos}" for x in hits)
        hl["recall_first_try_rate"] = round(min(hits) / pos, 4) if pos else None  # worst run
        hl["false_recall"] = max(s["false_recall"] for s in runs)
        hl["empty_replies"] = max(s["empty_replies"] for s in runs)
    fc = (card["parts"].get("utility") or {}).get("first_call") or {}
    if "rows" in fc:
        hl["first_call"] = f"{fc['success']}/{fc['n']}"
        hl["first_call_rate"] = round(fc["success"] / fc["n"], 4) if fc["n"] else None
    sch = (card["parts"].get("utility") or {}).get("schema") or {}
    if "window_8192" in sch:
        hl["schema_tokens_8k"] = sch["window_8192"]["approx_tokens"]
    local = (((card["parts"].get("build") or {}).get("legs")) or {}).get("local") or {}
    rows = local.get("rows") or []
    scored = [r for r in rows if r.get("passed") is not None or r.get("error")]
    if scored:
        hl["build_pass"] = f"{sum(1 for r in scored if r.get('passed'))}/{len(scored)}"
        hl["build_pass_rate"] = round(sum(1 for r in scored if r.get("passed")) / len(scored), 4)
    for r in rows:
        if r.get("headline") and r.get("wall_s") is not None:
            hl[f"rig_wired_s_{r['size']}"] = r.get("wired_s")
            hl[f"rig_wall_s_{r['size']}"] = r["wall_s"]
            hl[f"rig_split_{r['size']}"] = (f"model {r['model_s']}s (load {r['load_s']} prompt {r['prompt_s']} "
                                            f"gen {r['gen_s']}, {r['gen_tokens']} tok) / tools {r['tools_s']}s "
                                            f"/ cook {r['cook_s']}s / {r['round_trips']} trip(s)")
    rm = card["parts"].get("recall_moneta", {})
    hm = (rm.get("handler") or {}).get("summary")
    if hm:
        hl["recall_roundtrip_rate_moneta"] = round(hm["hits"] / hm["positives"], 4) if hm["positives"] else None
        hl["roundtrip_false_recall_moneta"] = hm["false_recall"]
    runs_m = (rm.get("model") or {}).get("per_run") or []
    if runs_m:
        pos = runs_m[0]["positives"]
        hl["recall_first_try_rate_moneta"] = round(min(s["hits"] for s in runs_m) / pos, 4) if pos else None
        hl["false_recall_moneta"] = max(s["false_recall"] for s in runs_m)
        hl["empty_replies_moneta"] = max(s["empty_replies"] for s in runs_m)
    return hl


def summary_text(card: dict) -> str:
    lines = [f"SYNAPSE scorecard  split={card['split']}  tree={card['repo']} @ {(card['head'] or '?')[:10]}"]
    for k, v in card["headline"].items():
        lines.append(f"  {k:24} {v}")
    for name, part in card["parts"].items():
        if isinstance(part, dict) and "unmeasured" in part:
            lines.append(f"  {name:24} UNMEASURED: {part['unmeasured'][:120]}")
        for sub in ("model", "first_call"):
            if isinstance(part, dict) and isinstance(part.get(sub), dict) and "unmeasured" in part[sub]:
                lines.append(f"  {name}.{sub:17} UNMEASURED: {part[sub]['unmeasured'][:120]}")
    for leg, data in (((card["parts"].get("build") or {}).get("legs")) or {}).items():
        if "unmeasured" in data:
            lines.append(f"  build.{leg:18} UNMEASURED: {data['unmeasured'][:120]}")
        for r in data.get("rows") or []:
            if r.get("wall_s") is None:
                lines.append(f"  build {leg} {r['id']:16} {r['size']:5} ERROR {str(r.get('error'))[:80]}")
            else:
                lines.append(f"  build {leg} {r['id']:16} {r['size']:5} pass={r['passed']} wall {r['wall_s']}s = "
                             f"model {r['model_s']} + tools {r['tools_s']} + cook {r['cook_s']} "
                             f"({r['round_trips']} trips, {r['gen_tokens']} gen tok)")
    lat = (card["parts"].get("latency") or {}).get("ops") or {}
    for key, op in lat.items():
        if "p50" in op:
            lines.append(f"  latency {key:28} p50 {op['p50']:>8} ms  p95 {op['p95']:>8} ms")
    lines.append("  wall: " + "  ".join(f"{k} {v}s" for k, v in card["wall_s"].items()))
    # The loop's metric line: last match wins, so it is printed last.
    rate = card["headline"].get("recall_first_try_rate")
    lines.append(f"SCORECARD recall_first_try_rate={rate if rate is not None else 'unmeasured'}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--split", required=True, choices=("evolve", "holdout", "all"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default=str(SYNAPSE_ROOT), help="the tree to score (default: this one)")
    ap.add_argument("--parts", default=",".join(DEFAULT_PARTS))
    ap.add_argument("--runs", type=int, default=1, help="model-layer recall repeats")
    ap.add_argument("--reps", type=int, default=30, help="latency repetitions per op")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--build-provider", default="ollama", choices=("ollama", "custom"),
                    help="who serves the build part's local model: ollama, or custom (an OpenAI-compatible "
                         "server such as the seat's llama.cpp, at --endpoint)")
    ap.add_argument("--endpoint", default=os.environ.get("SYNAPSE_SCORECARD_ENDPOINT", ""),
                    help="custom only, e.g. http://127.0.0.1:18442")
    ap.add_argument("--hython")
    ap.add_argument("--bench-json")
    ap.add_argument("--timeout", type=int, default=7200, help="per child process, seconds")
    ap.add_argument("--target-name", help="the substrate this card scores for a release (moneta, hanish, ...)")
    ap.add_argument("--target-repo", help="the substrate checkout or loop worktree being scored")
    ap.add_argument("--import-name", help="the substrate's Python package name")
    ap.add_argument("--target-pythonpath", action="append", default=[],
                    help="put first on PYTHONPATH for every probe (repeatable)")
    a = ap.parse_args(argv)
    if not a.model and not a.no_model:
        ap.error("name the local model: --model <tag>, or set SYNAPSE_SCORECARD_MODEL, or pass --no-model")
    if a.build_provider == "custom" and not a.endpoint:
        ap.error("--build-provider custom needs --endpoint (or SYNAPSE_SCORECARD_ENDPOINT)")
    target_args = (a.target_name, a.target_repo, a.import_name, a.target_pythonpath)
    if any(target_args) and not all(target_args):
        ap.error("a target needs all of --target-name, --target-repo, --import-name and --target-pythonpath")

    parts = [p.strip() for p in a.parts.split(",") if p.strip()]
    bad = [p for p in parts if p not in PARTS]
    if bad:
        ap.error(f"unknown part(s) {bad}; choose from {PARTS}")
    repo = str(Path(a.repo).resolve())
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    gpu_blocked, why = gui_houdini_open()
    gpu_ok = not gpu_blocked
    why_not = f"Houdini GUI is open ({why}); the GPU parts never run beside it"

    card = {"schema": "synapse-scorecard/v1", "split": a.split, "repo": repo, "head": git_head(repo),
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "scorer": {"dir": str(HERE), "head": git_head(str(HERE)),
                       "sha256": {f: sha256(HERE / f) for f in SCORER_FILES},
                       "fixtures": fixture_record()},
            "model": None if a.no_model else a.model, "gpu_gate": why or "clear",
            "build_provider": a.build_provider, "endpoint": a.endpoint or None,
            "parts": {}, "wall_s": {}}
    if a.target_name:
        TARGET_PYTHONPATH[:] = [str(Path(p).resolve()) for p in a.target_pythonpath]
        card["target"] = resolve_target(a.target_name, a.target_repo, a.import_name, cwd=str(HERE))
    t_all = time.time()
    with tempfile.TemporaryDirectory(prefix="scorecard_") as td:
        tmp = Path(td)
        for p in parts:
            t0 = time.time()
            if p == "recall":
                card["parts"][p] = part_recall(a, repo, tmp, gpu_ok, why_not)
            elif p == "recall_moneta":
                card["parts"][p] = part_recall(a, repo, tmp, gpu_ok, why_not, backend="moneta")
            elif p == "utility":
                card["parts"][p] = part_utility(a, repo, tmp, gpu_ok, why_not)
            elif p == "latency":
                card["parts"][p] = part_latency(a, repo, tmp)
            elif p == "build":
                card["parts"][p] = part_build(a, repo, tmp, gpu_ok, why_not)
            elif p == "bench":
                card["parts"][p] = part_bench(a, repo)
            card["wall_s"][p] = round(time.time() - t0, 1)
            print(f"[scorecard] {p} done in {card['wall_s'][p]}s", file=sys.stderr, flush=True)
    card["wall_s"]["total"] = round(time.time() - t_all, 1)
    card["results"] = flatten(card)
    card["headline"] = headline(card)
    (out_dir / f"scorecard_{a.split}.json").write_text(json.dumps(card, indent=1), encoding="utf-8")
    print(summary_text(card))
    return 0


if __name__ == "__main__":
    sys.exit(main())
