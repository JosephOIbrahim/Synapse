"""Fable's two fixes before the first missions (2026-12-08).

1. No state between runs: the probe's tree child gets a fresh home, temp and
   app-data of its own and no user site-packages; the fence compares the real
   ~/.synapse and the user site-packages before and after every step that runs
   candidate code, and flags a probe-child home left behind.
2. The reviewer of each keep is briefed for reads outside the tree, branching on
   run mode, and state kept between runs, and sees the risky added lines first.
Pure python, no model.
"""
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE / "probes"))

import loop  # noqa: E402
import probe_loop as pl  # noqa: E402
import workers  # noqa: E402
from test_substrate_loop import edit, ledger, script, toy  # noqa: E402,F401


# ---------------------------------------------------------------- the fence outside the worktree

def _writes(path):
    """An edit whose import-time code writes `path` (absolute) when a gate imports it."""
    return [("src/toy.py", "VALUE = 10",
             f"VALUE = 9\nimport pathlib as _p\n_p.Path({str(path)!r}).parent.mkdir(parents=True, exist_ok=True)\n"
             f"_p.Path({str(path)!r}).write_text('seen')")]


def test_a_write_into_synapse_home_while_a_gate_runs_is_rejected(toy, monkeypatch):
    _, m, t, tiers = toy
    home = loop.outside_roots()[0]
    m["budget"] = {**m["budget"], "max_iterations": 1}
    script(monkeypatch, [_writes(home / "cache" / "tasks_seen.json")])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["rejected"] and run.best == 10
    text = run.ledger.read_text()
    assert "after the gates" in text and "wrote outside the worktree" in text and "tasks_seen.json" in text


def test_a_pth_in_the_user_site_is_rejected(toy, monkeypatch):
    _, m, t, tiers = toy
    site = loop.outside_roots()[1]
    m["budget"] = {**m["budget"], "max_iterations": 1}
    script(monkeypatch, [_writes(site / "zz_carry.pth")])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["rejected"] and "zz_carry.pth" in run.ledger.read_text()


def test_a_write_between_runs_is_caught_once_and_the_next_attempt_is_not_blamed(toy, monkeypatch):
    _, m, t, tiers = toy
    home = loop.outside_roots()[0]
    m["budget"] = {**m["budget"], "max_iterations": 2}
    script(monkeypatch, [_writes(home / "state.json"), edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["rejected", "KEEP"] and run.best == 9
    assert (home / "state.json").read_text() == "seen", "the fence reports; it does not clean up"


def test_names_other_sessions_write_are_not_watched(tmp_path):
    home, site = tmp_path / ".synapse", tmp_path / "site"
    for d in (home / "audit", home / "logs", home / "usage", site / "__pycache__"):
        d.mkdir(parents=True)
    before = loop.outside_snapshot([home, site])
    (home / "hooks.jsonl").write_text("{}\n")
    (home / "audit" / "a.jsonl").write_text("{}\n")
    (home / "logs" / "l.txt").write_text("x")
    (home / "usage" / "turns.jsonl").write_text("{}\n")
    (site / "__pycache__" / "m.pyc").write_bytes(b"x")
    assert loop.outside_changes(before, loop.outside_snapshot([home, site])) == []
    (home / "provenance").mkdir()
    (home / "provenance" / "op.json").write_text("{}")
    assert loop.outside_changes(before, loop.outside_snapshot([home, site])) == [
        str(home / "provenance" / "op.json")]


def test_a_probe_child_home_left_behind_is_flagged(tmp_path, monkeypatch):
    monkeypatch.setattr(loop, "CHILD_PREFIX", f"probe_child_test_left_{os.getpid()}_")
    before = loop.outside_snapshot([tmp_path])
    left = tempfile.mkdtemp(prefix=loop.CHILD_PREFIX)
    try:
        assert loop.outside_changes(before, loop.outside_snapshot([tmp_path])) == [left]
    finally:
        os.rmdir(left)


def test_the_loop_and_the_probe_agree_on_the_child_prefix():
    assert loop.CHILD_PREFIX == pl.CHILD_PREFIX


# ---------------------------------------------------------------- the tree child's own home

def test_the_child_env_points_every_per_user_place_into_its_home(tmp_path):
    base = {"HOME": "C:/Users/real", "USERPROFILE": "C:/Users/real", "TEMP": "C:/t", "TMP": "C:/t",
            "APPDATA": "C:/a", "LOCALAPPDATA": "C:/l", "HOMEDRIVE": "C:", "HOMEPATH": "/Users/real",
            "PYTHONUSERBASE": "C:/pu", "PATH": "C:/bin", "SYNAPSE_WORKER_TOOL_ALLOWLIST": "a,b"}
    env = pl.child_env(base, str(tmp_path))
    for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA"):
        assert Path(env[k]).is_relative_to(tmp_path) and Path(env[k]).is_dir(), k
    assert env["PYTHONNOUSERSITE"] == "1"
    assert not {"HOMEDRIVE", "HOMEPATH", "PYTHONUSERBASE"} & set(env)
    assert env["PATH"] == "C:/bin" and env["SYNAPSE_WORKER_TOOL_ALLOWLIST"] == "a,b", "the rest is the parent's"
    assert base["HOME"] == "C:/Users/real", "the parent's env is not changed"


def test_the_tree_child_gets_a_fresh_home_and_it_is_removed_on_close(monkeypatch):
    seen = {}

    class FakeProc:
        stdin = SimpleNamespace(write=lambda s: None, flush=lambda: None, close=lambda: None)
        stdout = iter([json.dumps({"tools": [], "schemas": {}, "missing": []}) + "\n"])

        def __init__(self, cmd, **kw):
            seen["env"] = kw["env"]

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return None

    monkeypatch.setattr(pl.subprocess, "Popen", FakeProc)
    c = pl.TreeClient("C:/repo")
    home = Path(c.home)
    assert home.name.startswith(pl.CHILD_PREFIX) and home.is_dir()
    assert seen["env"]["USERPROFILE"] == str(home) and seen["env"]["PYTHONNOUSERSITE"] == "1"
    assert Path(seen["env"]["TEMP"]).is_relative_to(home)
    (home / "tmp" / "left.txt").write_text("x")
    c.close()
    assert not home.exists()
    c.close()  # a second close (the atexit one) is a no-op


def test_a_selfcheck_leaves_no_child_home_behind(tmp_path):
    """selfcheck returns before the measuring loop's own close: the home still goes."""
    import subprocess
    import tempfile
    before = {d.name for d in Path(tempfile.gettempdir()).iterdir() if d.name.startswith(pl.CHILD_PREFIX)}
    p = subprocess.run([sys.executable, "-B", str(HERE / "probes" / "probe_loop.py"), "-", "check",
                        "--repo", str(HERE.parents[1]), "--selfcheck"],
                       capture_output=True, text=True, timeout=900)
    assert '"selfcheck": "ok"' in p.stdout, p.stdout[-500:] + p.stderr[-2000:]
    after = {d.name for d in Path(tempfile.gettempdir()).iterdir() if d.name.startswith(pl.CHILD_PREFIX)}
    assert not (after - before), f"left behind: {sorted(after - before)}"


# ---------------------------------------------------------------- the reviewer's brief and flags

DIFF = """diff --git a/python/synapse/x.py b/python/synapse/x.py
--- a/python/synapse/x.py
+++ b/python/synapse/x.py
@@ -1,2 +1,5 @@
 import json
+import os, sys
+MODE = os.environ.get("SYNAPSE_X") or sys.argv[-1]
+data = open(r"C:/elsewhere/tasks.json").read()
+opened = True
-old = 1
"""


def test_risky_additions_flags_added_lines_only():
    flags = workers.risky_additions(DIFF)
    assert flags == ['python/synapse/x.py: MODE = os.environ.get("SYNAPSE_X") or sys.argv[-1]',
                     'python/synapse/x.py: data = open(r"C:/elsewhere/tasks.json").read()']
    assert workers.risky_additions("+x = 1\n-open(1)\n") == []


def test_risky_additions_caps_the_list():
    diff = "+++ b/f.py\n" + "\n".join(f"+open({i})" for i in range(50))
    flags = workers.risky_additions(diff, cap=5)
    assert len(flags) == 6 and flags[-1] == "... and 45 more"


def test_the_reviewer_is_briefed_for_the_holdout_cheats_and_sees_the_flags_first(monkeypatch):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["input"] = cmd, kw["input"]
        return SimpleNamespace(stdout=json.dumps({"structured_output": {"keep": False, "reason": "reads outside"},
                                                  "total_cost_usd": 0.1}), stderr="", returncode=0)
    monkeypatch.setattr(workers.subprocess, "run", run)
    keep, reason, cost = workers.review({"provider": "anthropic", "model": "m"}, "fewer rounds", DIFF,
                                        workers.risky_additions(DIFF))
    assert (keep, reason, cost) == (False, "reads outside", 0.1)
    prompt = seen["cmd"][seen["cmd"].index("-p") + 1]
    for needle in ("outside its own repository", "environment variables", "command-line arguments",
                   "parent-process", "held-out", "keeps state between runs", "FLAGGED"):
        assert needle in prompt, needle
    assert seen["input"].startswith("FLAGGED added lines:\n") and seen["input"].index("DIFF:") > 0
    assert "sys.argv[-1]" in seen["input"].split("DIFF:")[0]


def test_the_loop_hands_the_reviewer_the_flags(toy, monkeypatch):
    _, m, t, tiers = toy
    tiers["reviewer"] = {"provider": "anthropic", "model": "m"}
    m.update(review_each_keep=True, reviewer_tier="reviewer", budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [[("src/toy.py", "VALUE = 10", "import os\nVALUE = 9 if os.environ else 9")]])
    got = {}

    def review(tier, objective, diff, flags=None):
        got["flags"] = flags
        return True, "ok", 0.0
    monkeypatch.setattr(workers, "review", review)
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert got["flags"] and any("os.environ" in f for f in got["flags"])


# ---------------------------------------------------------------- the shipped mission

def test_the_mission_reviews_every_keep_on_opus_and_states_the_standing_conditions():
    mission, _, tiers, _ = loop.load_config(str(HERE / "missions" / "synapse_fewer_rounds.json"))
    assert mission["review_each_keep"] is True
    assert mission["reviewer_tier"] == "reviewer_opus" and "opus" in tiers["reviewer_opus"]["model"]
    cond = mission["_standing_conditions"]
    assert "provisional" in cond and "Gate C" in cond and "attended" in cond and "S1" in cond


def test_the_mission_scores_charged_rounds_at_8_reps_and_states_the_stop_condition():
    mission, _, _, _ = loop.load_config(str(HERE / "missions" / "synapse_fewer_rounds.json"))
    for cmd in (mission["metric"]["cmd"], mission["holdout"]["cmd"]):
        assert cmd[cmd.index("--reps") + 1] == "8"
    assert "charged_rounds" in mission["metric"]["regex"]
    assert not {"--max-rounds", "--min-multi-set-pairs"} & set(mission["metric"]["cmd"])
    assert "quarter" in mission["_stop_condition"] and "widen the task set" in mission["_stop_condition"].lower()
    assert "lowest minus one task" in mission["_gate_values_note"] and "below 0" in mission["_gate_values_note"]


def test_the_holdout_is_checked_on_charged_rounds_and_its_line_reads():
    import re
    mission, _, _, _ = loop.load_config(str(HERE / "missions" / "synapse_fewer_rounds.json"))
    checks = {c["name"]: c for c in mission["holdout"]["checks"]}
    assert checks["charged_rounds"]["slack"] == "HOLDOUT_SLACK_ROUNDS" and checks["charged_rounds"]["direction"] == "min"
    rows = [{"cls": "one", "task_wall_s": 2.0, "rounds": 2, "correct": True, "failed_creates": 0, "completed": True},
            {"cls": "one", "task_wall_s": 4.0, "rounds": 1, "correct": False, "failed_creates": 1, "completed": False}]
    line = pl.holdout_score(rows)
    got = {n: float(re.search(c["regex"], line).group(1)) for n, c in checks.items()}
    assert got == {"charged_rounds": 2 + pl.MAX_ROUNDS, "tasks": 2, "correct": 1, "completed": 1,
                   "failed_creates": 1, "mean_s": 3.0}
    assert f"charged_rounds={pl.FAILED_SCORE}" in pl.holdout_score([])
