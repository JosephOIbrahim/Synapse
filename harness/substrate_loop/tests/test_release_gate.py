"""The release gate (fix b): only machine evidence for this run, this commit and
these three repos ever releases. Each test is a way a release used to slip
through or could: free text, a wrong SHA, a SALUS or SYNAPSE target, a
regressed headline, stale or edited evidence, gates judging another commit.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
from datetime import timedelta

import pytest

from test_release_and_caps import (GIT, NOW, _plan, _runner, card, evidence, release, remote,  # noqa: F401
                                   sh)


def _call(tmp_path, repo, p, ev, gates_ok=lambda wt: (True, ""), now=NOW, calls=None):
    return release.execute(p, gates_ok=gates_ok, evidence_path=ev, runs_dir=tmp_path / "runs",
                           run=_runner([] if calls is None else calls), today="20261205", now=now)


def _refused(tmp_path, repo, p, ev, match, origin=None, base=None, **kw):
    calls = []
    with pytest.raises(release.ReleaseRefused, match=match):
        _call(tmp_path, repo, p, ev, calls=calls, **kw)
    assert not [c for c in calls if "push" in c], "nothing may be pushed after a refusal"
    if origin is not None:
        assert sh(origin, "git", "rev-parse", "main") == base
        assert "v1.3.1" not in sh(origin, "git", "tag", "--list").split()


# ---------------------------------------------------------------- free text and forgery

def test_free_text_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    note = tmp_path / "note.txt"
    note.write_text("recall 18/30 -> 18/30, looks fine", encoding="utf-8")
    _refused(tmp_path, repo, p, note, "free text", origin, base)


def test_json_that_is_not_evidence_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    fake = tmp_path / "fake.json"
    fake.write_text(json.dumps({"scorecard_ok": True}), encoding="utf-8")
    _refused(tmp_path, repo, p, fake, "not substrate-release-evidence", origin, base)


def test_wrong_sha_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    data = json.loads(ev.read_text())
    data["commit"] = base  # a real SHA, just not the candidate's
    ev.write_text(json.dumps(data))
    _refused(tmp_path, repo, p, ev, "candidate is", origin, base)


def test_a_new_commit_after_scoring_is_refused(tmp_path, remote):
    """The run branch moved after the evidence was stamped: the new head was never scored."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    sh(repo, "git", "checkout", "-q", p["state"]["branch"])
    (repo / "src" / "moneta" / "api.py").write_text("X = 3\n")
    sh(repo, *GIT, "commit", "-qam", "unscored change")
    sh(repo, "git", "checkout", "-q", "main")
    _refused(tmp_path, repo, p, ev, "last kept commit", origin, base)


def test_another_runs_evidence_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    data = json.loads(ev.read_text())
    data["run"] = "moneta-other-20261201"
    ev.write_text(json.dumps(data))
    _refused(tmp_path, repo, p, ev, "evidence is for run", origin, base)


def test_stale_evidence_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p), "stale", origin, base, now=NOW + timedelta(days=2))


def test_a_card_edited_after_stamping_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p, recall_first_try_rate=0.4)
    stored = ev.parent / "scorecard" / "candidate.json"
    card(stored, recall_first_try_rate=0.9)  # someone "fixes" the number by hand
    _refused(tmp_path, repo, p, ev, "changed after it was stamped", origin, base)


def test_cards_from_different_scorers_are_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    stored = ev.parent / "scorecard" / "candidate.json"
    data = json.loads(stored.read_text())
    data["scorer"]["sha256"]["run.py"] = "bb"
    stored.write_text(json.dumps(data))
    rec = json.loads(ev.read_text())
    rec["candidate_card"]["sha256"] = release.sha256_file(stored)
    ev.write_text(json.dumps(rec))
    _refused(tmp_path, repo, p, ev, "different scorer", origin, base)


# ---------------------------------------------------------------- regressions

@pytest.mark.parametrize("headline,why", [
    ({"recall_first_try_rate": 0.6}, "recall_first_try_rate: 0.8 -> 0.6"),
    ({"false_recall": 2}, "false_recall: 1 -> 2"),
    ({"rig_wired_s_small": 11.5}, "rig_wired_s_small"),
    ({"recall_first_try_rate": None}, "unmeasured"),
])
def test_a_regressed_headline_is_refused(tmp_path, remote, headline, why):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p, **headline), why, origin, base)


def test_regression_rules():
    base = {"recall_first_try_rate": 0.8, "false_recall": 1, "rig_wired_s_small": 10.0, "label": "4/5"}
    assert release.headline_regressions(base, {**base, "recall_first_try_rate": 0.9, "false_recall": 0,
                                               "rig_wired_s_small": 10.9}) == []  # better, or inside 10%
    assert release.headline_regressions(base, {**base, "rig_wired_s_small": 11.1})
    assert release.headline_regressions({"mystery_score": 3}, {"mystery_score": 3}) == [
        "mystery_score: no comparison rule for this headline"]  # fail closed on an unknown headline
    assert release.headline_regressions({}, {}) == ["the baseline card has no numeric headline to compare"]


# ---------------------------------------------------------------- targets

@pytest.mark.parametrize("name,repo,why", [
    ("salus", "C:/repos/SALUS", "not Moneta, Hanish or Octavius"),
    ("salus-moneta-shim", "C:/repos/Moneta", "not Moneta, Hanish or Octavius"),
    ("moneta", "C:/repos/salus-moneta-shim", "not Moneta, Hanish or Octavius"),
    ("moneta", "C:/repos/SYNAPSE", "not Moneta, Hanish or Octavius"),
    ("synapse", "C:/Users/User/SYNAPSE", "Gate C"),
])
def test_only_three_repos_can_release(name, repo, why):
    with pytest.raises(release.ReleaseRefused, match=why):
        release.refuse_unreleasable(name, repo)


def test_a_release_block_added_to_salus_still_refuses(tmp_path):
    d = tmp_path / "runs" / "salus-x"
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps({"status": "DONE", "kept": 1}))
    with pytest.raises(release.ReleaseRefused, match="not Moneta, Hanish or Octavius"):
        release.plan("salus", {"repo": "C:/repos/SALUS", "release": {"branch": "main"}}, d)


def test_execute_refuses_a_salus_plan_even_if_handed_one(tmp_path, remote):
    origin, repo, base = remote
    p = dict(_plan(tmp_path, repo, base), target="salus")
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, _plan(tmp_path / "x", repo, base)),
             "not Moneta, Hanish or Octavius", origin, base)


# ---------------------------------------------------------------- gates judge the pushed commit

def test_gates_that_change_the_tree_are_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)

    def dirty_gates(wt):
        (__import__("pathlib").Path(wt) / "README.md").write_text("changed by a gate\n")
        return True, ""
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p), "unjudged tree", origin, base, gates_ok=dirty_gates)


def test_gates_that_move_head_are_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)

    def committing_gates(wt):
        sh(wt, *GIT, "commit", "-q", "--allow-empty", "-m", "sneaky")
        return True, ""
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p), "HEAD moved", origin, base, gates_ok=committing_gates)


def test_clean_evidence_releases(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    res = _call(tmp_path, repo, p, evidence(tmp_path, repo, p, recall_first_try_rate=0.9))
    assert res["tag"] == "v1.3.1" and sh(origin, "git", "rev-parse", "main") == res["release_commit"]
