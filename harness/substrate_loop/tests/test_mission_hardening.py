"""The loop's guards for a measured mission (2026-12-07, fewer-rounds hardening).

{worktree} and {run} are filled when the metric is measured, never at load time;
pinned scorer files are checked by doctor and before every measurement; the
base can be a median of several runs; a keep can be confirmed by a second run;
a draft mission never runs. Pure python, no model.
"""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import loop  # noqa: E402
from test_substrate_loop import edit, ledger, script, toy  # noqa: E402,F401


def test_placeholders_stay_until_measure_time():
    cmd = ["{python}", "x.py", "--repo", "{worktree}", "--out", "{run}/p"]
    loaded = loop.expand(cmd)
    assert loaded[2:] == ["--repo", "{worktree}", "--out", "{run}/p"] and loaded[0] == sys.executable
    assert loop.unexpanded({"cmd": loaded}) == ["{worktree}", "{run}/p"]
    filled = loop.expand(loaded, "C:/wt", "C:/runs/r1")
    assert filled[2:] == ["--repo", "C:/wt", "--out", "C:/runs/r1/p"] and not loop.unexpanded(filled)


def test_the_metric_gets_the_worktree_and_the_run_folder(toy, monkeypatch):
    _, m, t, tiers = toy
    code = ("import sys, pathlib; out = pathlib.Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True); "
            "(out / 'seen.txt').write_text(sys.argv[1]); print('METRIC 5')")
    m["metric"] = {"kind": "command", "cmd": loop.expand([sys.executable, "-c", code, "{worktree}", "{run}/probe"]),
                   "regex": r"METRIC (-?\d+)"}
    run = loop.Run(m, t, tiers, {})
    run.setup()
    seen = run.dir / "probe" / "seen.txt"
    assert seen.read_text() == run.wt, "the metric scored the run's own worktree"
    assert not (Path(run.wt) / "probe").exists(), "measurement output never lands in the worktree"


def test_a_placeholder_left_after_expansion_refuses(toy):
    _, m, t, tiers = toy
    m["metric"] = {**m["metric"], "cmd": m["metric"]["cmd"] + ["{worktree}"]}
    run = loop.Run(m, t, tiers, {})
    run.wt = "{worktree}"  # as if the worktree were never set
    with pytest.raises(loop.Refused, match="placeholder"):
        run.measure()


def test_a_pin_reads_crlf_and_lf_the_same(tmp_path):
    a, b = tmp_path / "a.py", tmp_path / "b.py"
    a.write_bytes(b"x = 1\r\ny = 2\r\n")
    b.write_bytes(b"x = 1\ny = 2\n")
    assert loop.sha256_lf(a) == loop.sha256_lf(b)
    assert loop.pin_mismatches({str(a): loop.sha256_lf(b)}) == []
    assert loop.pin_mismatches({str(a): "0" * 64})
    assert loop.pin_mismatches({str(tmp_path / "gone.py"): "0" * 64})


def test_a_moved_pin_is_refused_by_doctor_and_mid_run(toy, tmp_path):
    _, m, t, tiers = toy
    scorer = tmp_path / "scorer.py"
    scorer.write_text("SCORE = 1\n")
    m["pins"] = {str(scorer): loop.sha256_lf(scorer)}
    run = loop.Run(m, t, tiers, {})
    run.setup()
    scorer.write_text("SCORE = 0\n")
    assert any("pinned file changed" in p for p in loop.doctor(m, t, tiers, {}, quiet=True))
    with pytest.raises(loop.Refused, match="pinned file changed"):
        run.measure()


def test_a_draft_mission_never_runs(toy):
    _, m, t, tiers = toy
    m["draft"] = "gates not filled"
    assert any("is a draft" in p for p in loop.doctor(m, t, tiers, {}, quiet=True))


def _counter_metric(m, values, tmp_path):
    """A metric that reads back `values` one per measurement."""
    state = tmp_path / "counter.json"
    state.write_text(json.dumps(values))
    code = ("import json, sys; p = sys.argv[1]; v = json.load(open(p)); "
            "print('METRIC', v.pop(0)); json.dump(v, open(p, 'w'))")
    m["metric"] = {"kind": "command", "cmd": [sys.executable, "-c", code, str(state)],
                   "regex": r"METRIC (-?\d+)"}


def test_the_base_is_the_median_of_its_repeats(toy, tmp_path):
    _, m, t, tiers = toy
    _counter_metric(m, [10, 30, 20], tmp_path)
    m["base_repeats"] = 3
    run = loop.Run(m, t, tiers, {})
    run.setup()
    assert run.baseline == 20 and run.state["baseline_samples"] == [10.0, 30.0, 20.0]


def test_a_lucky_run_that_does_not_hold_is_not_kept(toy, monkeypatch, tmp_path):
    _, m, t, tiers = toy
    _counter_metric(m, [10, 5, 10, 10], tmp_path)  # base 10, lucky 5, fresh base 10, confirming run 10
    m.update(confirm_keep=True, budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["no_gain"] and run.best == 10


def test_a_confirmed_keep_records_the_worse_of_its_two_runs(toy, monkeypatch, tmp_path):
    _, m, t, tiers = toy
    _counter_metric(m, [10, 5, 10, 7], tmp_path)  # base, candidate, fresh base, confirming run
    m.update(confirm_keep=True, budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["KEEP"] and run.best == 7


def test_a_confirming_run_must_beat_a_fresh_base_run_not_the_old_number(toy, monkeypatch, tmp_path):
    """The seat server drifted faster since the base runs: the base now reads 6, so a
    confirming 7 is no gain even though it beats the recorded 10."""
    _, m, t, tiers = toy
    _counter_metric(m, [10, 5, 6, 7], tmp_path)
    m.update(confirm_keep=True, budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["no_gain"] and run.best == 10


def test_the_fresh_base_run_measures_the_best_commit_not_the_candidate(toy, monkeypatch):
    repo, m, t, tiers = toy  # the toy metric reads VALUE from the checkout it runs in
    m.update(confirm_keep=True, budget={**m["budget"], "max_iterations": 2})
    script(monkeypatch, [edit(10, 7), edit(7, 5)])
    run = loop.Run(m, t, tiers, {})
    reason = run.run()
    assert ledger(run) == ["KEEP", "KEEP"] and run.best == 5
    assert loop.git(run.base_wt, "rev-parse", "HEAD") == run.state["last_kept"]
    run.finish(reason, "DONE")
    assert not Path(run.base_wt).exists(), "finish removes the base worktree"


# ---------------------------------------------------------------- holdout (M8)

HOLD = ("import sys; sys.path.insert(0, 'src'); import toy; print('HOLD', toy.VALUE)")


def _holdout(m, direction, slack=0):
    m["holdout"] = {"cmd": [sys.executable, "-c", HOLD],
                    "checks": [{"name": "hold", "regex": r"HOLD (-?\d+)", "direction": direction,
                                "slack": slack}]}


def test_a_keep_that_regresses_the_holdout_is_discarded(toy, monkeypatch):
    _, m, t, tiers = toy
    _holdout(m, "max")  # the holdout wants VALUE high; the metric wants it low
    m["budget"] = {**m["budget"], "max_iterations": 1}
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["holdout_regress"] and run.best == 10


def test_a_regression_within_the_slack_is_kept(toy, monkeypatch):
    _, m, t, tiers = toy
    _holdout(m, "max", slack=1)
    m["budget"] = {**m["budget"], "max_iterations": 1}
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["KEEP"]


def test_a_holdout_that_does_not_read_on_the_base_refuses_the_run(toy):
    _, m, t, tiers = toy
    _holdout(m, "min")
    m["holdout"]["checks"][0]["regex"] = r"NOPE (\d+)"
    with pytest.raises(loop.Refused, match="holdout does not read on the base"):
        loop.Run(m, t, tiers, {}).setup()


def test_a_holdout_that_ran_nothing_refuses_the_run(toy):
    _, m, t, tiers = toy
    _holdout(m, "min")
    m["holdout"]["cmd"] = [sys.executable, "-c", "print('HOLD 0')"]
    m["holdout"]["require_positive"] = ["hold"]
    with pytest.raises(loop.Refused, match="ran nothing"):
        loop.Run(m, t, tiers, {}).setup()


def test_a_candidate_whose_holdout_does_not_read_is_a_discard(toy, monkeypatch):
    _, m, t, tiers = toy
    _holdout(m, "min")
    m["holdout"]["cmd"] = [sys.executable, "-c", HOLD + " if toy.VALUE == 10 else None"]
    m["budget"] = {**m["budget"], "max_iterations": 1}
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["discard"] and run.best == 10


def test_a_keep_is_held_to_the_setup_floor_as_well(toy, monkeypatch):
    """Each keep compares with the one before; the setup floor stops slack from stacking."""
    _, m, t, tiers = toy
    _holdout(m, "max", slack=1)  # each step loses 1, within the slack of the step before
    m["budget"] = {**m["budget"], "max_iterations": 2}
    script(monkeypatch, [edit(10, 9), edit(9, 8)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["KEEP", "holdout_regress"] and run.best == 9


# ---------------------------------------------------------------- fresh base guards (M1)

def test_a_gated_fresh_base_run_is_never_a_win(toy, monkeypatch, tmp_path):
    _, m, t, tiers = toy
    _counter_metric(m, [10, 5, 1000000000, 7], tmp_path)
    m.update(confirm_keep=True, failed_score=1e9, budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["discard"] and run.best == 10


def test_the_confirming_run_must_also_beat_the_best(toy, monkeypatch, tmp_path):
    _, m, t, tiers = toy
    _counter_metric(m, [10, 5, 12, 10], tmp_path)  # beats a slow fresh base, ties the best
    m.update(confirm_keep=True, budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [edit(10, 9)])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["no_gain"] and run.best == 10


# ---------------------------------------------------------------- the fence after candidate code runs (M2)

def _sneaky(write):
    """An edit whose import-time code writes `write` (relative to the worktree) when a gate imports it."""
    return [("src/toy.py", "VALUE = 10",
             f"VALUE = 9\nimport pathlib as _p\n_p.Path({write!r}).parent.mkdir(parents=True, exist_ok=True)\n"
             f"_p.Path({write!r}).write_text('x')")]


def test_a_frozen_file_written_while_a_gate_runs_is_rejected(toy, monkeypatch):
    _, m, t, tiers = toy
    m["budget"] = {**m["budget"], "max_iterations": 1}
    script(monkeypatch, [_sneaky("tests/planted.txt")])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["rejected"] and run.best == 10
    assert "after the gates" in run.ledger.read_text(), "caught before any measurement ran the candidate again"


def test_a_write_into_the_base_worktree_is_rejected(toy, monkeypatch):
    _, m, t, tiers = toy
    m.update(confirm_keep=True, budget={**m["budget"], "max_iterations": 1})
    script(monkeypatch, [_sneaky("../base_wt/src/planted.py")])
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["rejected"] and run.best == 10


def test_doctor_checks_the_holdout_files_and_slack(toy, tmp_path):
    repo, m, t, tiers = toy
    _holdout(m, "min", slack="HOLDOUT_SLACK_S")
    m["holdout"]["files"] = [str(repo / "src" / "toy.py"), str(tmp_path / "gone.json")]
    problems = loop.doctor(m, t, tiers, {}, quiet=True)
    assert any("inside the repo" in p for p in problems)
    assert any("gone.json is missing" in p for p in problems)
    assert any("slack is not a number" in p for p in problems)


# ---------------------------------------------------------------- run pins (L9)

def test_the_loops_own_files_and_the_mission_are_pinned_for_the_run(toy, tmp_path):
    _, m, t, tiers = toy
    mission_file = tmp_path / "mission.json"
    mission_file.write_text(json.dumps({"id": "toy"}))
    m["_path"] = str(mission_file)
    run = loop.Run(m, t, tiers, {})
    run.setup()
    names = {Path(p).name for p in run.run_pins}
    assert {"loop.py", "metrics.py", "workers.py", "tiers.json", "mission.json"} <= names
    mission_file.write_text(json.dumps({"id": "toy", "min_delta": 0}))
    with pytest.raises(loop.Refused, match="pinned file changed"):
        run.measure()


# ---------------------------------------------------------------- the shipped mission

MISSION = HERE / "missions" / "synapse_fewer_rounds.json"


def test_the_fewer_rounds_mission_is_a_draft_with_live_pins():
    mission, target, tiers, targets = loop.load_config(str(MISSION))
    assert mission.get("draft"), "the mission runs only after its base numbers are filled"
    assert mission["pins"], "the scorer files are pinned"
    assert loop.pin_mismatches(mission["pins"]) == [], "a pin no longer matches its file"
    pinned = {Path(p).name for p in mission["pins"]}
    assert {"probe_loop.py", "grade_loop.py", "seat_tasks.json", "lop_types_h22.0.400.json",
            "lop_parms_h22.0.400.json", "seat_schemas.json", "test_set_parm_parms_contract.py",
            "synapse_seat_holdout.json", "ctx_h22.0.400.json"} <= pinned
    left = loop.unexpanded(mission["metric"])
    assert any("{worktree}" in s for s in left) and any(s.startswith("{run}") for s in left)
    assert not any("{worktree}" in s for s in mission["metric"]["cmd"] if "out" in s.lower())
    for needle in ("os.environ", "sys.modules", "import time"):
        assert needle in mission["forbid_added"]
    assert mission["base_repeats"] >= 3 and mission["confirm_keep"] is True
    assert mission["worker_tier"] in tiers and tiers[mission["worker_tier"]]["backend"] == "claude-code"
    assert mission["reviewer_tier"] in tiers
    gate_files = [a for g in target["gates"] for a in g["cmd"] if a.endswith(".py")]
    assert "harness/substrate_loop/contracts/test_set_parm_parms_contract.py" in gate_files
    root = HERE.parents[1]
    assert all((root / f).exists() for f in gate_files)


def test_a_base_that_reads_the_failure_score_refuses_the_run(toy, tmp_path):
    _, m, t, tiers = toy
    _counter_metric(m, [10, 1000000000, 12], tmp_path)
    m.update(base_repeats=3, failed_score=1e9)
    run = loop.Run(m, t, tiers, {})
    with pytest.raises(loop.Refused, match="failure score"):
        run.setup()


def test_a_write_git_ignores_is_rejected_and_cleaned(toy, monkeypatch):
    repo, m, t, tiers = toy
    (repo / ".gitignore").write_text("_*.py\n")
    loop.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".gitignore")
    loop.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "ignore")
    m["budget"] = {**m["budget"], "max_iterations": 1}
    import workers

    def sneaky(tier, ctx):
        (Path(ctx["worktree"]) / "src" / "_hidden.py").write_text("VALUE = -100\n")
        (Path(ctx["worktree"]) / "src" / "toy.py").write_text("VALUE = 9\n")
        return workers.Proposal(edits=[], why="sneak", edited_in_place=True)
    monkeypatch.setattr(workers, "propose", sneaky)
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["rejected"]
    assert "git ignores" in run.last_failure
    assert not (Path(run.wt) / "src" / "_hidden.py").exists(), "clean -fdx removes it"
