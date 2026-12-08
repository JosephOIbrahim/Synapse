"""Substrate loop - Claude conducts, a local model does the iterations.

    python harness/substrate_loop/loop.py doctor --mission salus_lint
    python harness/substrate_loop/loop.py run    --mission salus_lint
    python harness/substrate_loop/loop.py status
    python harness/substrate_loop/loop.py stop
    python harness/substrate_loop/loop.py release --run <run dir>   # plan; --execute to ship

One mission at a time, against one memory-substrate repo (Moneta, SALUS,
Hanish, Octavius, the shim). Each iteration:

    Houdini check -> worker proposes -> scope check -> gates -> downstream
    SYNAPSE tests -> metric -> keep (commit on the loop's branch) or discard

Claude spends tokens twice: planning the mission and reviewing REVIEW.md at the
end. Everything in between runs on the local model.

Never touched: the substrate's own checkout, its main branch, any remote. The
loop works in a git worktree on `substrate-loop/<mission>/<stamp>`; promotion
is Joe's, per commit.

Exit codes: 0 DONE · 1 error · 2 refused at preflight · 3 Houdini running ·
4 another run is live.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import houdini_guard
import metrics
import release
import workers

SYNAPSE_ROOT = HERE.parents[1]
RUNS = HERE / "runs"
STOP_FILE = RUNS / "STOP"
LOCK_FILE = RUNS / "ACTIVE.lock"

DEFAULT_BUDGET = {"max_iterations": 200, "max_hours": 8.0, "no_progress": 30,
                  "worker_errors": 5, "houdini_poll_s": 60}

# Ways to move a number without improving anything. An added line containing one
# of these rejects the candidate before a single gate runs. Missions may extend it.
DEFAULT_FORBID = ["# noqa", "# type: ignore", "pytest.skip", "pytest.mark.skip",
                  "pytest.mark.xfail", "unittest.skip", "pragma: no cover"]


# ---------------------------------------------------------------- small utils

def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path: Path, data) -> None:
    write_atomic(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def tail(text: str, n: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-n:])


def substrate_root() -> str:
    # Siblings of the SYNAPSE checkout by default. No user paths in this repo.
    return os.environ.get("SUBSTRATE_ROOT", str(SYNAPSE_ROOT.parent))


def expand(value, wt: str | None = None, run: str | None = None):
    """Fill the placeholders. {worktree} and {run} are left as written when no
    value is given: a mission's metric is expanded at load time, before the
    worktree exists, and filled for real at measure time (Run.measure)."""
    if isinstance(value, list):
        return [expand(v, wt, run) for v in value]
    if not isinstance(value, str):
        return value
    value = (value.replace("${SUBSTRATE_ROOT}", substrate_root())
                  .replace("${SYNAPSE_ROOT}", str(SYNAPSE_ROOT))
                  .replace("{python}", sys.executable))
    if wt is not None:
        value = value.replace("{worktree}", wt)
    if run is not None:
        value = value.replace("{run}", run)
    return value


def unexpanded(value) -> list[str]:
    """Strings that still carry a {worktree} or {run} placeholder."""
    if isinstance(value, dict):
        return [s for v in value.values() for s in unexpanded(v)]
    if isinstance(value, list):
        return [s for v in value for s in unexpanded(v)]
    return [value] if isinstance(value, str) and ("{worktree}" in value or "{run}" in value) else []


def sha256_lf(path: str | Path) -> str:
    """sha256 of a file with CRLF read as LF, so a pin holds on any checkout."""
    return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def run_pins(mission: dict) -> dict:
    """The files that decide a run but are not the scorer: the mission itself and
    the loop's own code and config. Recorded at setup, checked before every
    measurement, so nothing - a worker writing outside its worktree included -
    changes the rules mid-run unseen."""
    files = [HERE / n for n in ("loop.py", "metrics.py", "workers.py", "release.py", "tiers.json", "targets.json")]
    if mission.get("_path"):
        files.append(Path(mission["_path"]))
    return {str(f): sha256_lf(f) for f in files if f.exists()}


def pin_mismatches(pins: dict) -> list[str]:
    """The pinned files (scorer, task list, catalogue copies) whose bytes moved."""
    bad = []
    for path, want in pins.items():
        try:
            got = sha256_lf(path)
        except OSError as exc:
            bad.append(f"{path}: {exc}")
            continue
        if got != want:
            bad.append(f"{path}: sha256 {got[:12]} is not the pinned {want[:12]}")
    return bad


def git(repo: str | Path, *args: str, check: bool = True) -> str:
    # GIT_DIR / GIT_WORK_TREE in the environment would override -C and aim at another repo.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    p = subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=False)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout.strip()


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, check=False).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---------------------------------------------------------------- config

def load_config(mission_arg: str) -> tuple[dict, dict, dict, dict]:
    mpath = Path(mission_arg)
    if not mpath.suffix:
        mpath = HERE / "missions" / f"{mission_arg}.json"
    elif not mpath.is_absolute() and not mpath.exists():
        mpath = HERE / mission_arg
    mission = load_json(mpath)
    targets = load_json(HERE / "targets.json")
    tiers = load_json(HERE / "tiers.json")
    for key in ("id", "target", "objective", "focus", "metric"):
        if key not in mission:
            raise SystemExit(f"mission {mpath.name} is missing '{key}'")
    if mission["target"] not in targets["targets"]:
        raise SystemExit(f"unknown target {mission['target']!r}; see targets.json")
    target = dict(targets["targets"][mission["target"]])
    target["repo"] = expand(target["repo"])
    mission["budget"] = {**DEFAULT_BUDGET, **mission.get("budget", {})}
    mission.setdefault("direction", mission["metric"].get("direction", "min"))
    mission.setdefault("min_delta", 1e-9)
    mission.setdefault("on_houdini", "pause")
    mission.setdefault("worker_tier", "worker")
    mission.setdefault("max_files", 3)
    mission.setdefault("reviewer_tier", "reviewer")
    # The run's Claude spend cap: the mission's own, else the tiers default ($20).
    cap = mission.get("budget_usd", mission.get("reviewer_budget_usd",
                                                tiers.get("_defaults", {}).get("run_cap_usd")))
    mission["budget_usd"] = float(cap) if cap is not None else None
    mission["forbid_added"] = DEFAULT_FORBID + mission.get("forbid_added", [])
    if "gates" in mission:  # a fix mission targets a red suite, so it names its own gates
        target["gates"] = mission["gates"]
    mission["metric"] = {k: expand(v) for k, v in mission["metric"].items()}
    mission["pins"] = {expand(k): v for k, v in mission.get("pins", {}).items()}
    mission["_path"] = str(mpath.resolve())
    if "holdout" in mission:
        mission["holdout"] = {**mission["holdout"], "cmd": expand(mission["holdout"]["cmd"])}
    mission.setdefault("base_repeats", 1)
    mission.setdefault("confirm_keep", False)
    if int(mission["base_repeats"]) < 1:
        raise SystemExit("base_repeats must be 1 or more")
    if mission["on_houdini"] not in ("pause", "stop"):
        raise SystemExit("on_houdini must be 'pause' or 'stop'")
    if "release_scorecard" in mission:
        mission["release_scorecard"] = release_scorecard_settings(mission["release_scorecard"], target,
                                                                  name=mission.get("target"))
    return mission, target, tiers, targets


SCORECARD_RUN = SYNAPSE_ROOT / "harness" / "scorecard" / "run.py"


def release_scorecard_settings(sc, target: dict, name: str | None = None) -> dict:
    """A mission's "release_scorecard" block: how the loop scores the run's base at
    start and its last kept commit at `evidence` time, the same way both times. The
    model is always named; the target must say how SYNAPSE imports the candidate.
    When a scorecard part exercises this target (release.EXERCISED_BY, e.g.
    recall_moneta for Moneta), the parts always include it: a card without it
    can never release."""
    if not target.get("release"):
        raise SystemExit("release_scorecard is only for a target with a 'release' block")
    if not isinstance(sc, dict) or not str(sc.get("model") or "").strip():
        raise SystemExit("release_scorecard needs an explicit \"model\" (the scorecard has no default model)")
    if not target.get("import_name") or not target.get("downstream_pythonpath"):
        raise SystemExit("the target has no import_name/downstream_pythonpath: the scorecard could not "
                         "import the candidate, so it can never score a release")
    exercise = (release.EXERCISED_BY.get(name) or (None,))[0]
    parts = sc.get("parts") or ",".join(dict.fromkeys(["recall", "utility"] + ([exercise] if exercise else [])))
    if exercise and exercise not in [x.strip() for x in str(parts).split(",")]:
        raise SystemExit(f"release_scorecard parts must include {exercise}: it is the part that proves "
                         f"{name}'s code ran, and a card without it cannot release")
    provider = sc.get("build_provider", "ollama")
    if provider not in ("ollama", "custom") or (provider == "custom" and not sc.get("endpoint")):
        raise SystemExit("release_scorecard build_provider is ollama, or custom with an \"endpoint\"")
    return {"model": str(sc["model"]), "split": sc.get("split", "evolve"), "runs": int(sc.get("runs", 3)),
            "parts": parts, "timeout_s": int(sc.get("timeout_s", 14400)),
            "build_provider": provider, "endpoint": str(sc.get("endpoint") or "")}


def score_release_card(name: str, target: dict, sc: dict, checkout: str, out_dir: Path) -> Path:
    """Score SYNAPSE with the substrate at `checkout` first on its path; the card's target
    block proves which substrate it imported. Raises Refused when no card comes back."""
    cmd = [sys.executable, "-B", str(SCORECARD_RUN), "--split", sc["split"], "--out", str(out_dir),
           "--model", sc["model"], "--runs", str(sc["runs"]), "--parts", sc["parts"],
           "--target-name", name, "--target-repo", checkout, "--import-name", target["import_name"]]
    if sc.get("build_provider", "ollama") != "ollama":
        cmd += ["--build-provider", sc["build_provider"], "--endpoint", sc["endpoint"]]
    for p in target["downstream_pythonpath"]:
        cmd += ["--target-pythonpath", expand(p, checkout)]
    ok, out = run_cmd(cmd, cwd=str(SYNAPSE_ROOT), timeout=sc["timeout_s"])
    card = out_dir / f"scorecard_{sc['split']}.json"
    if not ok or not card.is_file():
        raise Refused(f"the release scorecard did not produce a card: {tail(out)}")
    return card


# ---------------------------------------------------------------- scope

def _glob_re(glob: str) -> re.Pattern:
    """Git-style globs: `**/` spans zero or more folders, `*` stays inside one."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    # Windows opens SCORE.py for score.py: a fence that compares case would
    # let a case variant of a frozen path through.
    return re.compile(out + r"\Z", re.IGNORECASE if os.name == "nt" else 0)


def norm_rel(path: str) -> str:
    """A worktree-relative path as the filesystem will resolve it: forward
    slashes, no `.` or `..` segments. '' when it is absolute or leaves the
    worktree. Every scope check runs on this, never on the text as given:
    `src/../frozen/x.py` names frozen/x.py."""
    p = posixpath.normpath(path.strip().replace("\\", "/"))
    if p in (".", "..") or p.startswith(("../", "/")) or re.match(r"[A-Za-z]:", p):
        return ""
    # Windows drops a trailing dot or space from a name: "tests./x" is tests/x.
    if any(seg != seg.rstrip(". ") for seg in p.split("/")):
        return ""
    return p


def _match(path: str, globs: list[str]) -> bool:
    p = path.replace("\\", "/")
    return any(_glob_re(g).match(p) for g in globs)


def scope_violations(paths: list[str], focus: list[str], frozen: list[str]) -> list[str]:
    bad = []
    for raw in paths:
        p = norm_rel(raw)
        if not p:
            bad.append(f"{raw} escapes the worktree")
        elif _match(p, frozen):
            bad.append(f"{p} is frozen")
        elif not _match(p, focus):
            bad.append(f"{p} is outside the mission's focus")
    return bad


def changed_paths(wt: str) -> list[str]:
    # Not git(): it strips the output, and the first line's leading status
    # column (" M path") went with it, so the first path lost a character.
    # quotePath off: a non-ASCII name arrives as written, not as octal escapes.
    # GIT_DIR / GIT_WORK_TREE would override -C and report another tree's changes as this one's.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    p = subprocess.run(["git", "-c", "core.quotePath=false", "-C", str(wt), "status",
                        "--porcelain", "--untracked-files=all"],
                       env=env, capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise RuntimeError(f"git status failed: {p.stderr.strip()}")
    paths = []
    for line in p.stdout.splitlines():
        if len(line) < 4:
            continue
        entry = line[3:]
        paths.append(entry.split(" -> ")[-1].strip('"'))
    return paths


def ignored_paths(wt: str) -> set[str]:
    """Files git ignores in the worktree. A worker's write there is invisible to
    changed_paths, the forbid check, the reviewer's diff and the kept commit, so
    the loop compares this set before and after each proposal."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    p = subprocess.run(["git", "-c", "core.quotePath=false", "-C", str(wt), "status", "--porcelain",
                        "--ignored=matching", "--untracked-files=all"],
                       env=env, capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise RuntimeError(f"git status failed: {p.stderr.strip()}")
    return {line[3:].strip('"') for line in p.stdout.splitlines() if line.startswith("!! ")}


# Places outside the worktree where candidate code (the gates and the probe run it
# with full filesystem rights) could leave state for a later run to find: the real
# ~/.synapse and the user site-packages (a .pth there runs in every later Python).
# The probe's tree child gets a fresh home and temp of its own (probe_loop.TreeClient);
# the gates do not, so the fence compares these before and after every step. The
# names below are written all the time by other sessions and hooks on this machine;
# watching them would discard honest candidates. A fence, not a sandbox (that is S1).
OUTSIDE_NOISE = frozenset({"hooks.jsonl", "audit", "usage", "logs", ".git", "__pycache__",
                           ".pytest_cache"})
CHILD_PREFIX = "probe_child_"  # probe_loop.TreeClient's fresh home; removed when the child closes


def outside_roots() -> list[Path]:
    import site
    return [Path.home() / ".synapse", Path(site.getusersitepackages())]


def outside_snapshot(roots: list[Path] | None = None) -> dict[str, tuple[int, int]]:
    """{path: (size, mtime_ns)} of every file under the outside roots, the noise
    names skipped, plus any probe-child home left behind in the temp folder."""
    import tempfile
    snap: dict[str, tuple[int, int]] = {}
    for root in outside_roots() if roots is None else roots:
        if not root.is_dir():
            continue
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in OUTSIDE_NOISE]
            for f in fns:
                if f in OUTSIDE_NOISE:
                    continue
                p = os.path.join(dp, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                snap[p] = (st.st_size, st.st_mtime_ns)
    tmp = Path(tempfile.gettempdir())
    try:
        left = [d for d in tmp.iterdir() if d.name.startswith(CHILD_PREFIX)]
    except OSError:
        left = []
    for d in left:
        snap[str(d)] = (-1, -1)
    return snap


def outside_changes(before: dict, after: dict) -> list[str]:
    """Paths new, changed or gone between two outside snapshots."""
    return sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))


def focus_files(wt: str, focus: list[str], frozen: list[str]) -> list[str]:
    tracked = git(wt, "ls-files").splitlines()
    return [p for p in tracked if _match(p, focus) and not _match(p, frozen)]


def apply_edits(wt: str, edits, focus, frozen) -> tuple[list[str], str]:
    """Apply SEARCH/REPLACE blocks. Returns (touched paths, error or '')."""
    touched = []
    for path, search, replace in edits:
        bad = scope_violations([path], focus, frozen)
        if bad:
            return touched, "; ".join(bad)
        rel = norm_rel(path)
        full = (Path(wt) / rel).resolve()
        if Path(wt).resolve() not in full.parents:
            return touched, f"{rel} escapes the worktree"
        try:
            if not full.exists():
                if search.strip():
                    return touched, f"{rel} does not exist"
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_text(replace + "\n", encoding="utf-8")
            else:
                body = full.read_text(encoding="utf-8")
                count = body.count(search)
                if count != 1:
                    return touched, f"SEARCH block matched {count} times in {rel} (must be exactly once)"
                full.write_text(body.replace(search, replace, 1), encoding="utf-8")
        except (OSError, UnicodeError) as exc:  # a path the filesystem refuses, a folder, bytes
            return touched, f"{rel}: {exc}"
        touched.append(rel)
    return touched, ""


def forbidden_additions(wt: str, patterns: list[str]) -> list[str]:
    git(wt, "add", "-A")
    added = [ln[1:] for ln in git(wt, "diff", "--cached", "-U0").splitlines()
             if ln.startswith("+") and not ln.startswith("+++")]
    return sorted({p for p in patterns for ln in added if p in ln})


# ---------------------------------------------------------------- gates

def run_cmd(cmd, cwd, env=None, timeout=900) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                           timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout}s (budgets are fixed; never raise one to pass)"
    except FileNotFoundError as exc:
        return False, f"command not found: {exc}"
    return p.returncode == 0, (p.stdout or "") + (p.stderr or "")


def downstream_env(target: dict, wt: str) -> dict:
    env = dict(os.environ)
    extra = [expand(p, wt) for p in target.get("downstream_pythonpath", [])]
    env["PYTHONPATH"] = os.pathsep.join(extra + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return env


def check_import_source(target: dict, wt: str) -> str:
    """Law 1: a downstream check must prove it imported the candidate, not an installed copy."""
    name = target.get("import_name")
    if not name or not target.get("downstream"):
        return ""
    ok, out = run_cmd([sys.executable, "-c", f"import {name}; print({name}.__file__)"],
                      cwd=str(SYNAPSE_ROOT), env=downstream_env(target, wt), timeout=60)
    path = out.strip().splitlines()[-1] if out.strip() else ""
    if not ok or not Path(path).resolve().is_relative_to(Path(wt).resolve()):
        return (f"downstream would import {name} from {path or 'nowhere'}, not the candidate "
                f"worktree - the SYNAPSE check could not see the change")
    return ""


def run_gates(target: dict, wt: str) -> tuple[bool, str, str]:
    """Returns (passed, gate name that failed or '', output tail)."""
    for gate in target.get("gates", []):
        ok, out = run_cmd(expand(gate["cmd"], wt), cwd=wt, timeout=int(gate.get("timeout_s", 900)))
        if not ok:
            return False, gate["name"], tail(out)
    if target.get("downstream"):
        why = check_import_source(target, wt)
        if why:
            return False, "downstream-import", why
        env = downstream_env(target, wt)
        for gate in target["downstream"]:
            ok, out = run_cmd(expand(gate["cmd"], wt), cwd=str(SYNAPSE_ROOT), env=env,
                              timeout=int(gate.get("timeout_s", 900)))
            if not ok:
                return False, f"synapse:{gate['name']}", tail(out)
    return True, "", ""


# ---------------------------------------------------------------- lock

def acquire_lock(mission_id: str) -> None:
    RUNS.mkdir(exist_ok=True)
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            held = load_json(LOCK_FILE)
        except Exception:  # noqa: BLE001
            held = {}
        if pid_alive(int(held.get("pid", 0))):
            print(f"another run is live: {held.get('mission')} (pid {held.get('pid')}). "
                  "One mission at a time.")
            sys.exit(4)
        LOCK_FILE.unlink(missing_ok=True)  # holder is dead: safe to take over
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "w") as f:
        json.dump({"pid": os.getpid(), "mission": mission_id, "since": now()}, f)


def release_lock() -> None:
    try:
        if load_json(LOCK_FILE).get("pid") == os.getpid():
            LOCK_FILE.unlink()
    except (OSError, ValueError) as exc:
        print(f"could not release {LOCK_FILE.name}: {exc} - the next run reaps it once this pid is dead")


# ---------------------------------------------------------------- preflight

def doctor(mission, target, tiers, targets, quiet=False) -> list[str]:
    """Everything that would make a long run fail at hour three, checked at minute zero."""
    problems = []
    say = (lambda *_: None) if quiet else print
    if mission.get("draft"):
        problems.append(f"mission {mission['id']} is a draft and cannot run: {mission['draft']}")
    for p in pin_mismatches(mission.get("pins", {})):
        problems.append(f"pinned file changed - {p}")
    for f in mission.get("holdout", {}).get("files", []):
        hf = Path(expand(f))
        if not hf.exists():
            problems.append(f"holdout file {hf} is missing")
        elif hf.resolve().is_relative_to(Path(target["repo"]).resolve()):
            problems.append(f"holdout file {hf} is inside the repo, where the worker can read it")
    for c in mission.get("holdout", {}).get("checks", []):
        if c.get("direction") not in ("min", "max"):
            problems.append(f"holdout check {c.get('name')} has no direction (min or max)")
        try:
            float(c.get("slack", 0))
        except (TypeError, ValueError):
            problems.append(f"holdout check {c.get('name')} slack is not a number: {c.get('slack')!r}")
    watch = targets.get("houdini_processes", houdini_guard.DEFAULT_PROCESSES)
    state, detail = houdini_guard.check(watch)
    if state != houdini_guard.CLEAR:
        problems.append(f"Houdini check: {state} {' '.join(detail)} - close Houdini first")
    repo = target["repo"]
    if not (Path(repo) / ".git").exists():
        problems.append(f"target repo not found at {repo} (set SUBSTRATE_ROOT)")
    tier = tiers.get(mission["worker_tier"])
    if not tier:
        problems.append(f"tier {mission['worker_tier']!r} is not in tiers.json")
    else:
        if tier.get("backend") == "lean" or tier.get("provider", "ollama") == "ollama":
            try:
                have = workers.ollama_models()
                if tier["model"] not in have and f"{tier['model']}:latest" not in have:
                    problems.append(f"model {tier['model']} is not pulled - run `ollama pull {tier['model']}`")
            except workers.WorkerError as exc:
                problems.append(str(exc))
        if tier.get("backend") == "claude-code":
            ok, out = run_cmd([tier.get("claude_bin", "claude"), "--version"], cwd=str(HERE), timeout=60)
            if not ok:
                problems.append("`claude` is not on PATH")
            else:
                say(f"claude: {out.strip()}")
    if mission.get("review_each_keep") and mission["reviewer_tier"] not in tiers:
        problems.append(f"review_each_keep is on but tiers.json has no {mission['reviewer_tier']!r}")
    if STOP_FILE.exists():
        problems.append(f"{STOP_FILE.name} file is present - delete it to allow a run")
    for p in problems:
        say("PROBLEM:", p)
    if not problems:
        say(f"ok: {mission['id']} -> {mission['target']} ({repo}) with tier {mission['worker_tier']}")
    return problems


# ---------------------------------------------------------------- the loop

class Run:
    def __init__(self, mission, target, tiers, targets):
        self.m, self.t, self.tiers, self.targets = mission, target, tiers, targets
        self.tier = tiers[mission["worker_tier"]]
        self.dir = RUNS / f"{mission['id']}_{stamp()}"
        n = 1
        while self.dir.exists():  # two runs in one second: never share a folder
            n += 1
            self.dir = RUNS / f"{mission['id']}_{stamp()}-{n}"
        self.dir.mkdir(parents=True)
        self.wt = str(self.dir / "wt")
        self.branch = f"substrate-loop/{mission['id']}/{self.dir.name.split('_', 1)[1]}"
        self.ledger = self.dir / "ledger.tsv"
        self.state = {"mission": mission["id"], "target": mission["target"], "status": "STARTING",
                      "branch": self.branch, "started": now(), "iteration": 0, "kept": 0,
                      "discarded": 0, "worker_errors": 0, "paused_s": 0, "claude_cost_usd": 0.0,
                      "metric_kind": mission["metric"]["kind"]}
        self.deadends: list[str] = []
        self.last_failure = ""
        self.watch = targets.get("houdini_processes", houdini_guard.DEFAULT_PROCESSES)
        write_atomic(RUNS / "LATEST.txt", self.dir.name + "\n")

    # -- bookkeeping
    def beat(self, **kw):
        self.state.update(kw, heartbeat=now())
        write_json(self.dir / "state.json", self.state)

    def log(self, verdict, metric_val, gate, secs, files, why):
        if not self.ledger.exists():
            self.ledger.write_text("iter\tutc\tverdict\tmetric\tbest\tgate\tseconds\tfiles\twhy\n",
                                   encoding="utf-8")
        row = [self.state["iteration"], now(), verdict, metric_val, self.best, gate,
               f"{secs:.0f}", ",".join(files), why.replace("\t", " ").replace("\n", " ")[:200]]
        with self.ledger.open("a", encoding="utf-8") as f:
            f.write("\t".join(str(c) for c in row) + "\n")

    # -- setup
    def setup(self) -> None:
        self.run_pins = run_pins(self.m)
        self.fresh_bytecode()
        repo = self.t["repo"]
        self.base = git(repo, "rev-parse", "HEAD")
        git(repo, "worktree", "add", "-b", self.branch, self.wt, self.base)
        self.beat(status="BASELINE", base=self.base, worktree=self.wt)
        ok, gate, out = run_gates(self.t, self.wt)
        if not ok:
            raise Refused(f"baseline is red at gate {gate} - fix the substrate first, or write a "
                          f"pytest_failed mission that targets it.\n{out}")
        samples = []
        for _ in range(int(self.m.get("base_repeats", 1))):  # the base is a median, never one lucky run
            value, self.detail = self.measure()
            samples.append(value)
        failed = self.m.get("failed_score")
        if failed is not None and any(v >= failed for v in samples):
            raise Refused(f"a base measurement read {max(samples)}, the failure score: the base itself trips "
                          "a gate, so any candidate that does not would look like a gain. Fix the gate values.")
        self.best = statistics.median(samples)
        self.baseline = self.best
        if self.m.get("confirm_keep") or self.m.get("holdout"):
            # The best commit, checked out beside the candidate: every confirming run
            # is paired with a fresh run of what it has to beat, on the same GPU minute.
            self.base_wt = str(self.dir / "base_wt")
            git(self.t["repo"], "worktree", "add", "--detach", self.base_wt, self.base)
        if self.m.get("holdout"):
            # Run once at setup: a broken holdout command or regex refuses the run here,
            # not at the first good candidate, and every keep is also held to this floor.
            try:
                self.holdout_base = self.holdout(self.base_wt)
            except metrics.MetricUnreadable as exc:
                raise Refused(f"the holdout does not read on the base: {exc}")
            self.state["holdout_base"] = self.holdout_base
        self.state["baseline_samples"] = samples
        self.score_release_baseline()
        self.beat(status="RUNNING", baseline=self.best, best=self.best)

    def score_release_baseline(self) -> None:
        """D4: a run on a releasable target scores its own base now, before any change, and
        stores the card where `evidence` and `release` read it. The caller never picks it."""
        if not self.t.get("release"):
            return
        sc = self.m.get("release_scorecard")
        if not sc:
            self.state["release_baseline"] = "none: the mission names no release_scorecard, so this run cannot release"
            return
        self.beat(status="SCORING_BASE")
        card = score_release_card(self.m["target"], self.t, sc, self.wt, self.dir / "scorecard_base")
        stored = self.dir / release.BASELINE_CARD
        stored.parent.mkdir(exist_ok=True)
        shutil.copyfile(card, stored)
        self.state.update(release_scorecard=sc, release_baseline="scored at run start",
                          baseline_card_sha256=release.sha256_file(stored))

    def measure(self) -> tuple[float, str]:
        """The mission's metric on the candidate, with {worktree} and {run} filled
        now. Refuses the run when a placeholder is left or a pinned file moved:
        either means the number would not be the one the mission names."""
        spec = {k: expand(v, self.wt, str(self.dir)) for k, v in self.m["metric"].items()}
        left = unexpanded(spec)
        if left:
            raise Refused(f"metric still has a placeholder after expansion: {left[0]}")
        self.check_pins()
        return metrics.measure(spec, self.wt)

    def check_pins(self) -> None:
        bad = pin_mismatches(self.m.get("pins", {})) + pin_mismatches(getattr(self, "run_pins", {}))
        if bad:
            raise Refused("a pinned file changed during the run: " + "; ".join(bad))

    def measure_at(self, wt: str) -> tuple[float, str]:
        """The metric on another checkout (the base worktree)."""
        spec = {k: expand(v, wt, str(self.dir)) for k, v in self.m["metric"].items()}
        self.check_pins()
        return metrics.measure(spec, wt)

    def holdout(self, wt: str) -> dict:
        """The holdout checks on a checkout: {name: value}. The holdout tasks live
        outside the repo, so the worker never reads them."""
        h = self.m["holdout"]
        self.check_pins()
        out = metrics._run(expand(h["cmd"], wt, str(self.dir)), wt, None, int(h.get("timeout_s", 1800)))
        vals = {}
        for c in h["checks"]:
            m = None
            for m in re.finditer(c["regex"], out):
                pass
            if m is None:
                raise metrics.MetricUnreadable(f"holdout {c['name']}: regex {c['regex']!r} matched nothing")
            vals[c["name"]] = float(m.group(1))
        empty = [n for n in h.get("require_positive", []) if vals.get(n, 0) <= 0]
        if empty:
            raise metrics.MetricUnreadable(f"holdout ran nothing: {', '.join(empty)} read 0")
        return vals

    def fence(self, ignored_before: set) -> str:
        """Re-checked after every step that runs candidate code (gates, measurements):
        the candidate's import-time code runs with full filesystem rights, so the
        scope check before it is not enough. Also checks that the base worktree is
        still the commit it should be, untouched."""
        bad = scope_violations(changed_paths(self.wt), self.m["focus"], self.t.get("frozen", []))
        hidden = sorted(ignored_paths(self.wt) - ignored_before)
        if hidden:
            bad.append(f"wrote {', '.join(hidden[:3])}, which git ignores")
        before = getattr(self, "outside_before", None)
        if before is not None:
            now = outside_snapshot()
            outside = outside_changes(before, now)
            # The next step is compared with what is there now: one write is
            # reported once, and this attempt is discarded for it either way.
            self.outside_before = now
            if outside:
                bad.append(f"wrote outside the worktree: {', '.join(outside[:3])}"
                           + (f" (+{len(outside) - 3} more)" if len(outside) > 3 else ""))
        if getattr(self, "base_wt", None):
            want = self.state.get("last_kept") or self.base
            if git(self.base_wt, "rev-parse", "HEAD") != want:
                bad.append(f"the base worktree moved off {want[:12]}")
            dirty = git(self.base_wt, "status", "--porcelain", "--untracked-files=all")
            if dirty:
                bad.append(f"the base worktree was changed: {dirty.splitlines()[0]}")
        return "; ".join(bad)

    def holdout_regressions(self, cand: dict, base: dict) -> list[str]:
        bad = []
        for c in self.m["holdout"]["checks"]:
            n, slack = c["name"], float(c.get("slack", 0))
            worse = cand[n] - base[n] if c["direction"] == "min" else base[n] - cand[n]
            if worse > slack:
                bad.append(f"{n} {base[n]} -> {cand[n]}")
        return bad

    # -- stop rules
    def stop_reason(self, t0: float, no_progress: int) -> str:
        b = self.m["budget"]
        if STOP_FILE.exists():
            return "STOP file"
        if self.state["iteration"] >= b["max_iterations"]:
            return f"iteration cap ({b['max_iterations']})"
        if time.time() - t0 >= b["max_hours"] * 3600:
            return f"wall-clock cap ({b['max_hours']}h)"
        if no_progress >= b["no_progress"]:
            return f"no progress in {no_progress} iterations"
        if self.state["worker_errors"] >= b["worker_errors"]:
            return f"{self.state['worker_errors']} worker errors in a row"
        cap = self.m.get("budget_usd")
        if cap is not None and self.state["claude_cost_usd"] >= cap:
            return f"Claude spend cap (${cap})"
        return ""

    def houdini_gate(self) -> str:
        """'' to continue, or a stop reason. Pauses in place when told to."""
        state, detail = houdini_guard.check(self.watch)
        if state == houdini_guard.CLEAR:
            return ""
        if self.m["on_houdini"] == "stop":
            return f"Houdini {state} ({' '.join(detail)}) and on_houdini is 'stop'"
        workers.unload(self.tier["model"])  # hand the GPU back to Houdini
        self.beat(status="PAUSED_HOUDINI", paused_because=" ".join(detail))
        print(f"[{now()}] paused: Houdini {state} ({' '.join(detail)}). Resumes when it closes.")
        t0 = time.time()
        while state != houdini_guard.CLEAR:
            if STOP_FILE.exists():
                return "STOP file (while paused for Houdini)"
            time.sleep(self.m["budget"]["houdini_poll_s"])
            state, detail = houdini_guard.check(self.watch)
        self.state["paused_s"] += int(time.time() - t0)
        self.beat(status="RUNNING", paused_because=None)
        print(f"[{now()}] Houdini closed, resuming.")
        return ""

    # -- one iteration
    def context(self) -> dict:
        files = focus_files(self.wt, self.m["focus"], self.t.get("frozen", []))
        hint = self.detail + "\n" + self.last_failure
        files.sort(key=lambda p: -hint.count(p))  # files the evidence names come first
        if files and not any(p in hint for p in files):
            k = self.state["iteration"] % len(files)  # nothing named: rotate through them
            files = files[k:] + files[:k]
        chosen = files[: self.m["max_files"]]
        budget = int(self.tier.get("num_ctx", 32768)) * 2  # ~chars; leaves room for the reply
        bodies = []
        for p in chosen:
            body = (Path(self.wt) / p).read_text(encoding="utf-8", errors="replace")
            if sum(len(b) for _, b in bodies) + len(body) > budget:
                break
            bodies.append((p, body))
        return {"program": (HERE / "program.md").read_text(encoding="utf-8"),
                "objective": self.m["objective"], "metric_name": self.m["metric"]["kind"],
                "metric_value": self.best, "direction": self.m["direction"],
                "metric_detail": tail(self.detail, 30), "last_failure": self.last_failure,
                "deadends": self.deadends[-8:], "files": bodies, "worktree": self.wt,
                "deny_paths": self.deny_paths(),
                "allowed": focus_files(self.wt, self.m["focus"], self.t.get("frozen", []))}

    def deny_paths(self) -> list[str]:
        """Folders the worker must never read: the holdout files' folders and the
        holdout's output folder."""
        h = self.m.get("holdout") or {}
        out = {str(Path(expand(f)).resolve().parent) for f in h.get("files", [])}
        cmd = h.get("cmd", [])
        if "--out-dir" in cmd and cmd.index("--out-dir") + 1 < len(cmd):
            d = expand(cmd[cmd.index("--out-dir") + 1])
            if "{" not in d:
                out.add(str(Path(d).resolve()))
        return sorted(out)

    def discard(self, reason: str, why: str) -> None:
        git(self.wt, "reset", "--hard", "HEAD")
        git(self.wt, "clean", "-fdx")  # ignored files too: a write git ignores must not outlive its try
        self.last_failure = reason
        if why:
            self.deadends.append(f"{why} -> {reason.splitlines()[0][:120]}")
        self.state["discarded"] += 1

    def fresh_bytecode(self) -> None:
        """Give every iteration its own bytecode cache.

        Python trusts a .pyc when the source's mtime (whole seconds) and size
        match. An edit landing in the same second with the same length - 7 to 5
        - would be measured against the OLD code. A fresh cache per iteration
        makes that impossible, and keeps __pycache__ out of the worktree.
        """
        cache = self.dir / "pycache"
        shutil.rmtree(cache, ignore_errors=True)
        os.environ["PYTHONPYCACHEPREFIX"] = str(cache / str(self.state["iteration"]))

    def iterate(self) -> bool:
        """One proposal through the gates. True if kept."""
        self.state["iteration"] += 1
        self.fresh_bytecode()
        self.beat()
        t0 = time.time()
        ignored_before = ignored_paths(self.wt)
        self.outside_before = outside_snapshot()
        try:
            prop = workers.propose(self.tier, self.context())
        except workers.WorkerError as exc:
            # An in-place worker may have edited before it failed (or before it was
            # caught reaching outside its worktree): nothing it did survives.
            git(self.wt, "reset", "--hard", "HEAD")
            git(self.wt, "clean", "-fdx")
            if self.tier.get("provider") == "anthropic":  # a failed attempt still spent money
                self.state["claude_cost_usd"] += getattr(exc, "cost_usd", 0.0)
            self.state["worker_errors"] += 1
            self.last_failure = f"worker error: {exc}"
            self.log("worker_error", "", "", time.time() - t0, [], str(exc))
            return False
        self.state["worker_errors"] = 0
        if self.tier.get("provider") == "anthropic":  # local tokens are free; only count real spend
            self.state["claude_cost_usd"] += prop.cost_usd

        if prop.edited_in_place:
            touched = changed_paths(self.wt)
            err = "; ".join(scope_violations(touched, self.m["focus"], self.t.get("frozen", [])))
        else:
            touched, err = apply_edits(self.wt, prop.edits, self.m["focus"], self.t.get("frozen", []))
            if not err:
                # The fence is what git says changed, for this backend too:
                # the check above saw the paths as the reply spelled them.
                err = "; ".join(scope_violations(
                    changed_paths(self.wt), self.m["focus"], self.t.get("frozen", [])))
        if not err:
            hidden = sorted(ignored_paths(self.wt) - ignored_before)
            if hidden:
                err = f"wrote {', '.join(hidden[:3])}, which git ignores - no gate or reviewer would see it"
        if not err and not changed_paths(self.wt):
            err = "no change was made" if prop.edited_in_place or prop.edits else "reply had no edit blocks"
        if not err:
            hits = forbidden_additions(self.wt, self.m["forbid_added"])
            if hits:
                err = f"added {', '.join(hits)} - that moves the number without fixing anything"
        if err:
            self.discard(err, prop.why)
            self.log("rejected", "", "scope", time.time() - t0, touched, f"{err} | {prop.why}")
            return False

        ok, gate, out = run_gates(self.t, self.wt)
        if not ok:
            self.discard(f"gate '{gate}' failed:\n{out}", prop.why)
            self.log("discard", "", gate, time.time() - t0, touched, prop.why)
            return False

        def fenced(step: str) -> bool:
            err = self.fence(ignored_before)
            if err:
                self.discard(f"after {step}: {err}", prop.why)
                self.log("rejected", "", "scope", time.time() - t0, touched, f"after {step}: {err}")
            return not err
        if not fenced("the gates"):
            return False
        try:
            value, detail = self.measure()
        except metrics.MetricUnreadable as exc:
            self.discard(f"metric unreadable: {exc}", prop.why)
            self.log("discard", "", "metric", time.time() - t0, touched, prop.why)
            return False
        if not fenced("the measurement"):
            return False
        if not metrics.improved(self.best, value, self.m["direction"], self.m["min_delta"]):
            self.discard(f"tests passed but {self.m['metric']['kind']} went {self.best} -> {value}; "
                         "only a strict improvement is kept", prop.why)
            self.log("no_gain", value, "", time.time() - t0, touched, prop.why)
            return False
        if self.m.get("confirm_keep"):
            # One lucky run is not a keep. Measure the candidate again AND the best
            # commit beside it, so drift since the base run cannot pass for a gain.
            try:
                fresh, _ = self.measure_at(self.base_wt)
                again, detail = self.measure()
            except metrics.MetricUnreadable as exc:
                self.discard(f"metric unreadable on the confirming pair: {exc}", prop.why)
                self.log("discard", "", "metric", time.time() - t0, touched, prop.why)
                return False
            if not fenced("the confirming pair"):
                return False
            failed = self.m.get("failed_score")
            if failed is not None and fresh >= failed:
                # A gated base run would let any ungated candidate look like a gain.
                self.discard(f"the fresh base run read the failure score ({fresh}); nothing to compare against",
                             prop.why)
                self.log("discard", "", "confirm", time.time() - t0, touched, prop.why)
                return False
            if not (metrics.improved(fresh, again, self.m["direction"], self.m["min_delta"])
                    and metrics.improved(self.best, again, self.m["direction"], self.m["min_delta"])):
                self.discard(f"{self.best} -> {value} did not hold: the confirming run read {again} "
                             f"against a fresh base run of {fresh}", prop.why)
                self.log("no_gain", again, "confirm", time.time() - t0, touched, prop.why)
                return False
            value = max(value, again) if self.m["direction"] == "min" else min(value, again)
        if self.m.get("holdout"):
            try:
                hb, hc = self.holdout(self.base_wt), self.holdout(self.wt)
            except metrics.MetricUnreadable as exc:
                self.discard(f"holdout unreadable: {exc}", prop.why)
                self.log("discard", "", "holdout", time.time() - t0, touched, prop.why)
                return False
            if not fenced("the holdout"):
                return False
            worse = self.holdout_regressions(hc, hb) + [
                f"{w} (against the setup floor)" for w in self.holdout_regressions(hc, self.holdout_base)]
            if worse:
                self.discard("better on the tasks it was shown, worse on the holdout: " + "; ".join(worse),
                             prop.why)
                self.log("holdout_regress", value, "holdout", time.time() - t0, touched, prop.why)
                return False

        if self.m.get("review_each_keep"):
            git(self.wt, "add", "-A")
            diff = git(self.wt, "diff", "--cached")
            try:
                keep, reason, cost = workers.review(self.tiers[self.m["reviewer_tier"]], self.m["objective"], diff,
                                                    workers.risky_additions(diff))
                self.state["claude_cost_usd"] += cost
            except workers.WorkerError as exc:
                keep, reason = False, f"review unavailable ({exc}); held back, not kept"
            if not keep:
                self.discard(f"reviewer rejected it: {reason}", prop.why)
                self.log("review_reject", value, "reviewer", time.time() - t0, touched, reason)
                return False

        git(self.wt, "add", "-A")
        msg = (f"substrate-loop({self.m['id']}): it{self.state['iteration']} "
               f"{self.m['metric']['kind']} {self.best} -> {value}\n\n{prop.why or '(no reason given)'}\n\n"
               f"worker: {self.tier.get('backend')}/{self.tier['model']}")
        git(self.wt, "-c", "user.name=substrate-loop", "-c", "user.email=substrate-loop@localhost",
            "commit", "-q", "-m", msg)
        self.log("KEEP", value, "", time.time() - t0, touched, prop.why)
        self.best, self.detail, self.last_failure = value, detail, ""
        self.state["kept"] += 1
        # The release binds evidence to this exact commit; anything committed later is unscored.
        self.state["last_kept"] = git(self.wt, "rev-parse", "HEAD")
        if getattr(self, "base_wt", None):  # the next candidate has to beat this one
            git(self.base_wt, "checkout", "-q", "--detach", self.state["last_kept"])
        self.beat(best=value)
        return True

    # -- the whole run
    def run(self) -> str:
        self.setup()
        t0, no_progress = time.time(), 0
        while True:
            reason = self.stop_reason(t0, no_progress) or self.houdini_gate()
            if reason:
                return reason
            no_progress = 0 if self.iterate() else no_progress + 1
            self.beat(no_progress=no_progress)

    def finish(self, reason: str, status: str) -> None:
        workers.unload(self.tier["model"])
        if getattr(self, "base_wt", None) and Path(self.base_wt).exists():
            git(self.t["repo"], "worktree", "remove", "--force", self.base_wt, check=False)
        kept_log = ""
        if getattr(self, "base", None) and Path(self.wt).exists():
            kept_log = git(self.wt, "log", "--stat", "--format=%n### %s%n%b", f"{self.base}..HEAD",
                           check=False)
        tally: dict[str, int] = {}
        if self.ledger.exists():
            for line in self.ledger.read_text(encoding="utf-8").splitlines()[1:]:
                v = line.split("\t")[2]
                tally[v] = tally.get(v, 0) + 1
        s = self.state
        review = "\n".join([
            f"# Review packet: {self.m['id']}", "",
            f"Stopped because: {reason}.", "",
            (f"Target {self.m['target']} at base `{getattr(self, 'base', '?')}`. "
            f"Branch `{self.branch}`, worktree `{self.wt}`."), "",
            (f"{self.m['metric']['kind']}: {getattr(self, 'baseline', '?')} -> {getattr(self, 'best', '?')} "
            f"({self.m['direction']} is better) over {s['iteration']} iterations, "
            f"{s['kept']} kept, {s['discarded']} discarded, {s['paused_s'] // 60} min paused for Houdini, "
            f"${s['claude_cost_usd']:.2f} Claude spend."), "",
            "Outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())), "",
            "## For the reviewer", "",
            ("Every commit below passed every gate and moved the metric. That makes it a candidate, "
            "not an improvement. Read each diff for metric gaming (silenced warnings, deleted "
            "behaviour, special-cased inputs) before anything is cherry-picked. Nothing here is merged."),
            "", "## Kept commits", "", kept_log or "(none)", "",
        ])
        write_atomic(self.dir / "REVIEW.md", review)
        self.beat(status=status, stop_reason=reason, finished=now())
        write_atomic(self.dir / status, reason + "\n")  # sentinel written LAST


class Refused(RuntimeError):
    pass


# ---------------------------------------------------------------- cli

def cmd_status() -> int:
    latest = RUNS / "LATEST.txt"
    if not latest.exists():
        print("no runs yet")
        return 0
    d = RUNS / latest.read_text().strip()
    s = load_json(d / "state.json") if (d / "state.json").exists() else {}
    print(f"{d.name}: {s.get('status')} · it {s.get('iteration')} · kept {s.get('kept')} · "
          f"best {s.get('best')} (from {s.get('baseline')}) · heartbeat {s.get('heartbeat')}")
    if s.get("stop_reason"):
        print("stopped:", s["stop_reason"])
    if (d / "ledger.tsv").exists():
        print(tail((d / "ledger.tsv").read_text(encoding="utf-8"), 6))
    return 0


def cmd_release(a) -> int:
    """Joe's closing step for a run that kept something (release.py). Plan unless --execute."""
    if not a.run:
        print("--run <run dir name> is required")
        return 2
    run_dir = RUNS / a.run
    try:
        state = load_json(run_dir / "state.json")
        targets = load_json(HERE / "targets.json")
        name = state["target"]
        target = dict(targets["targets"][name])
        target["repo"] = expand(target["repo"])
        p = release.plan(name, target, run_dir)
    except (OSError, KeyError, ValueError, release.ReleaseRefused) as exc:
        print(f"NO RELEASE: {exc}")
        return 2
    print(f"release plan: {name} ({p['repo']}) -> origin/{p['branch']}, version by {p['version_mode']} "
          f"({p['bump']}), {p['state']['kept']} kept change(s), metric {p['state'].get('baseline')} -> "
          f"{p['state'].get('best')}")
    if not a.execute:
        print("plan only. Add --execute and --evidence <run>/release_evidence.json (written by "
              "`loop.py evidence`) to tag, document, push and release.")
        return 0

    def gates_ok(wt):
        ok, gate, out = run_gates({**target, "downstream": []}, wt)
        return ok, (f"{gate}: {out}" if not ok else "")
    try:
        res = release.execute(p, gates_ok=gates_ok, evidence_path=a.evidence, runs_dir=RUNS,
                              break_lock=a.break_lock)
    except release.ReleaseRefused as exc:
        print(f"RELEASE STOPPED: {exc}")
        return 2
    print(json.dumps(res, indent=2))
    return 0


def cmd_evidence(a) -> int:
    """Stamp the release evidence for a run. The loop scores the run's last kept commit
    itself, in a scratch worktree, with the settings it scored the base with at run
    start, and binds that card and the stored baseline to the run. Nothing about the
    evidence is typed by the caller: no commit, no card, no baseline."""
    if not a.run:
        print("--run <run dir name> is required")
        return 2
    run_dir = RUNS / a.run
    scratch = run_dir / "score_wt"
    repo, made = "", False
    try:
        state = load_json(run_dir / "state.json")
        target = dict(load_json(HERE / "targets.json")["targets"][state["target"]])
        repo = expand(target["repo"])
        release.verify_repo(state["target"], repo, release.default_run)
        sc = state.get("release_scorecard")
        if not sc:
            raise release.ReleaseRefused(state.get("release_baseline") or "the run scored no baseline at start")
        commit = git(repo, "rev-parse", state["branch"])
        if commit != state.get("last_kept"):
            raise release.ReleaseRefused(f"the run branch is at {commit[:12]}, not its last kept commit")
        if scratch.exists():
            raise release.ReleaseRefused(f"{scratch} exists: a scoring attempt is running or crashed; "
                                         "remove it with `git worktree remove` once nothing uses it")
        git(repo, "worktree", "add", "--detach", str(scratch), commit)
        made = True
        card = score_release_card(state["target"], target, sc, str(scratch), run_dir / "scorecard_candidate")
        out = release.write_evidence(run_dir, commit, card, repo=repo)
    except (OSError, KeyError, ValueError, RuntimeError, release.ReleaseRefused) as exc:
        print(f"NO EVIDENCE: {exc}")
        return 2
    finally:
        if made:  # only the worktree this call made, never another attempt's
            git(repo, "worktree", "remove", "--force", str(scratch), check=False)
    print(f"evidence written: {out} (commit {commit[:12]})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=["doctor", "run", "status", "stop", "release", "evidence"])
    ap.add_argument("--mission", help="name in missions/ or a path to a mission .json")
    ap.add_argument("--run", help="release: the run folder name under runs/")
    ap.add_argument("--execute", action="store_true", help="release: do it (default: plan only)")
    ap.add_argument("--evidence", help="release: the run's release_evidence.json (from `loop.py evidence`)")
    ap.add_argument("--break-lock", action="store_true",
                    help="release: remove a crashed attempt's release.lock (only if its process is gone)")
    a = ap.parse_args(argv)

    if a.command == "status":
        return cmd_status()
    if a.command == "release":
        return cmd_release(a)
    if a.command == "evidence":
        return cmd_evidence(a)
    if a.command == "stop":
        RUNS.mkdir(exist_ok=True)
        STOP_FILE.write_text(now() + "\n")
        print("STOP written; the run ends after its current iteration. Delete it before the next run.")
        return 0
    if not a.mission:
        ap.error("--mission is required")
    mission, target, tiers, targets = load_config(a.mission)

    if a.command == "doctor":
        return 2 if doctor(mission, target, tiers, targets) else 0

    problems = doctor(mission, target, tiers, targets, quiet=True)
    if problems:
        for p in problems:
            print("REFUSED:", p)
        return 3 if any(p.startswith("Houdini") for p in problems) else 2
    acquire_lock(mission["id"])
    run = None
    try:
        run = Run(mission, target, tiers, targets)
        print(f"[{now()}] {mission['id']}: worktree {run.wt}, branch {run.branch}")
        reason = run.run()
        run.finish(reason, "DONE")
        print(f"[{now()}] DONE: {reason}. Review: {run.dir / 'REVIEW.md'}")
        return 0
    except Refused as exc:
        if run:
            run.finish(str(exc).splitlines()[0], "FAILED")
        print("REFUSED:", exc)
        return 2
    except KeyboardInterrupt:
        if run:
            run.finish("interrupted (Ctrl+C)", "DONE")
        return 0
    except Exception as exc:
        if run:
            run.finish(f"{type(exc).__name__}: {exc}", "FAILED")
        raise
    finally:
        release_lock()


if __name__ == "__main__":
    sys.exit(main())
