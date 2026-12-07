"""The loop scores a releasable run's base at run start (decision D4, 2026-12-07)
and its last kept commit at `evidence` time, the same way both times; the caller
names no baseline, no candidate card and no commit. The scorer itself is stubbed.

    python -m pytest harness/substrate_loop/tests -q
"""
import json

import pytest

from test_release_and_caps import card, release, tgt
from test_substrate_loop import edit, loop, script, sh, toy  # noqa: F401

SC = {"model": "qwen3-vl-synapse-demo:8b-8k"}


def _releasable(t):
    return {**t, "release": {"branch": "main"}, "import_name": "toy", "downstream_pythonpath": ["{worktree}/src"]}


def test_settings_need_an_explicit_model(toy):
    _, _, t, _ = toy
    with pytest.raises(SystemExit, match="explicit"):
        loop.release_scorecard_settings({"split": "evolve"}, _releasable(t))
    assert loop.release_scorecard_settings(SC, _releasable(t))["model"] == SC["model"]


def test_settings_refuse_a_target_that_cannot_release_or_be_imported(toy):
    _, _, t, _ = toy
    with pytest.raises(SystemExit, match="only for a target"):
        loop.release_scorecard_settings(SC, t)
    with pytest.raises(SystemExit, match="import_name"):
        loop.release_scorecard_settings(SC, {**t, "release": {"branch": "main"}})


def test_the_scorer_gets_the_candidate_first_on_its_path(toy, tmp_path, monkeypatch):
    _, _, t, _ = toy
    seen = {}

    def fake_run_cmd(cmd, cwd, env=None, timeout=900):
        seen["cmd"] = cmd
        out = tmp_path / "out"
        out.mkdir(exist_ok=True)
        (out / "scorecard_evolve.json").write_text("{}")
        return True, ""
    monkeypatch.setattr(loop, "run_cmd", fake_run_cmd)
    sc = loop.release_scorecard_settings(SC, _releasable(t))
    loop.score_release_card("toy", _releasable(t), sc, "C:/wt", tmp_path / "out")
    cmd = seen["cmd"]
    assert cmd[cmd.index("--model") + 1] == SC["model"]
    assert cmd[cmd.index("--target-repo") + 1] == "C:/wt"
    assert cmd[cmd.index("--target-pythonpath") + 1] == "C:/wt/src"


def test_a_releasable_run_scores_and_stores_its_base_at_start(toy, monkeypatch):
    repo, m, t, tiers = toy
    t = _releasable(t)
    m = {**m, "release_scorecard": loop.release_scorecard_settings(SC, t)}
    scored = []

    def fake_score(name, target, sc, checkout, out_dir):
        scored.append((name, checkout, sh(checkout, "git", "rev-parse", "HEAD")))
        out_dir.mkdir(parents=True, exist_ok=True)
        return card(out_dir / "scorecard_evolve.json", target=tgt(checkout, scored[-1][2], name="toy"))
    monkeypatch.setattr(loop, "score_release_card", fake_score)
    run = loop.Run(m, t, tiers, {})
    run.setup()
    assert scored == [("toy", run.wt, run.base)], "the base, in the run's own worktree, before any change"
    stored = run.dir / release.BASELINE_CARD
    state = json.loads((run.dir / "state.json").read_text())
    assert state["baseline_card_sha256"] == release.sha256_file(stored)
    assert state["release_scorecard"]["model"] == SC["model"]


def test_a_run_without_release_settings_records_that_it_cannot_release(toy):
    _, m, t, tiers = toy
    run = loop.Run(m, _releasable(t), tiers, {})
    run.setup()
    state = json.loads((run.dir / "state.json").read_text())
    assert "cannot release" in state["release_baseline"] and "baseline_card_sha256" not in state


@pytest.mark.parametrize("flag", ["--candidate-card", "--baseline-card"])
def test_evidence_takes_no_card_from_the_caller(flag):
    with pytest.raises(SystemExit):  # argparse: unrecognized argument
        loop.main(["evidence", "--run", "x", flag, "card.json"])


def test_a_target_a_part_exercises_gets_that_part_by_default(toy, monkeypatch, real_exercised):
    """Decision 2026-12-07 16:37: Moneta's card must carry recall_moneta, or it can never release."""
    _, _, t, _ = toy
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    parts = loop.release_scorecard_settings(SC, _releasable(t), name="moneta")["parts"].split(",")
    assert parts == ["recall", "utility", "recall_moneta"]


def test_parts_that_leave_out_the_exercising_part_are_refused(toy, monkeypatch, real_exercised):
    _, _, t, _ = toy
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    with pytest.raises(SystemExit, match="must include recall_moneta"):
        loop.release_scorecard_settings({**SC, "parts": "recall,utility"}, _releasable(t), name="moneta")
    ok = loop.release_scorecard_settings({**SC, "parts": "recall_moneta"}, _releasable(t), name="moneta")
    assert ok["parts"] == "recall_moneta"


def test_a_target_no_part_exercises_keeps_the_plain_defaults(toy, monkeypatch, real_exercised):
    _, _, t, _ = toy
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    assert loop.release_scorecard_settings(SC, _releasable(t), name="hanish")["parts"] == "recall,utility"


def test_evidence_refuses_a_branch_that_moved_past_its_last_kept_commit(tmp_path, monkeypatch, capsys):
    """loop.py evidence scores nothing when the run branch is not the last kept commit
    (something was committed after the run): no worktree, no scorer, no evidence."""
    run_dir = tmp_path / "moneta-x"
    run_dir.mkdir()
    (run_dir / "state.json").write_text(json.dumps({
        "target": "moneta", "branch": "substrate-loop/moneta-x/1", "last_kept": "a" * 40,
        "release_scorecard": SC}))
    calls = []
    monkeypatch.setattr(loop, "RUNS", tmp_path)
    monkeypatch.setattr(release, "verify_repo", lambda *a, **k: "JosephOIbrahim/Moneta")

    def fake_git(repo, *args, check=True):
        calls.append(args)
        return "b" * 40 if args[:1] == ("rev-parse",) else ""
    monkeypatch.setattr(loop, "git", fake_git)
    monkeypatch.setattr(loop, "score_release_card", lambda *a, **k: calls.append(("scored",)))
    rc = loop.main(["evidence", "--run", "moneta-x"])
    assert rc == 2 and "not its last kept commit" in capsys.readouterr().out
    assert not [c for c in calls if c[:1] in (("worktree",), ("scored",))]
    assert not (run_dir / "release_evidence.json").exists()
