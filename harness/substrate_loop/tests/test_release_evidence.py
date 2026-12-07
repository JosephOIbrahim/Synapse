"""Forged, replayed and stale evidence (refuter review 2; decisions D1, D3, D4 of
2026-12-07). A card counts only for the substrate it imported (its "target"
block): the baseline for the run's base, scored and stored by the loop at run
start, the candidate for the run's last kept commit. Both must come from the
same SYNAPSE tree, scorer, fixtures, parts and repeats, with the GPU parts clear.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
import math
from datetime import timedelta

import pytest

from test_release_and_caps import (GIT, NOW, _plan, _runner, card, evidence, release, remote,  # noqa: F401
                                   sh, store_baseline, tgt)
from test_release_gate import _refused


def _head(repo, p):
    return sh(repo, "git", "rev-parse", p["state"]["branch"])


def _stamp(tmp_path, repo, p, cand, commit=None):
    return release.write_evidence(tmp_path / "runs" / p["state"]["run_dir"], commit or _head(repo, p), cand,
                                  now=NOW - timedelta(hours=1), repo=repo)


def _good(tmp_path, repo, p, **kw):
    """A stored baseline plus a candidate card that would pass; kw overrides the candidate."""
    store_baseline(tmp_path, repo, p)
    return card(tmp_path / "cand.json", **{"target": tgt(repo, _head(repo, p)), **kw})


# ---------------------------------------------------------------- D1: the card names the substrate it imported

def test_a_card_that_names_no_target_is_refused(tmp_path, remote):
    """Before D1 every card looked like this: SYNAPSE only, no substrate."""
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    store_baseline(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="names no target"):
        _stamp(tmp_path, repo, p, card(tmp_path / "bad.json"))


def test_a_card_whose_target_is_a_synapse_commit_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    bad = _good(tmp_path, repo, p, target=tgt(repo, "c07b36cc" + "0" * 32))
    with pytest.raises(release.ReleaseRefused, match="never measured this repo's code"):
        _stamp(tmp_path, repo, p, bad)


def test_a_card_that_imported_another_repo_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    other = tmp_path / "Moneta-copy"
    sh(tmp_path, "git", "clone", "-q", str(repo), str(other))
    bad = _good(tmp_path, repo, p, target=tgt(other, _head(repo, p)))
    with pytest.raises(release.ReleaseRefused, match="scored the repo at"):
        _stamp(tmp_path, repo, p, bad)


def test_a_card_for_another_target_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    bad = _good(tmp_path, repo, p, target=tgt(repo, _head(repo, p), name="hanish"))
    with pytest.raises(release.ReleaseRefused, match="scored target 'hanish'"):
        _stamp(tmp_path, repo, p, bad)


def test_a_module_imported_from_outside_the_checkout_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    t = dict(tgt(repo, _head(repo, p)), module_file=str(tmp_path / "site-packages" / "moneta" / "__init__.py"))
    with pytest.raises(release.ReleaseRefused, match="imported"):
        _stamp(tmp_path, repo, p, _good(tmp_path, repo, p, target=t))


def test_cards_from_different_synapse_trees_are_refused(tmp_path, remote):
    """A SYNAPSE change between the two cards must not be credited to the substrate."""
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    bad = _good(tmp_path, repo, p, synapse_head="6" * 40)
    with pytest.raises(release.ReleaseRefused, match="different SYNAPSE trees"):
        _stamp(tmp_path, repo, p, bad)


def test_a_card_scored_in_a_worktree_of_the_repo_counts(tmp_path, remote):
    """The loop scores in its own worktree: same git common dir, so the same repo."""
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    head = _head(repo, p)
    wt = tmp_path / "score_wt"
    sh(repo, "git", "worktree", "add", "-q", "--detach", str(wt), head)
    t = dict(tgt(wt, head), git_common_dir=str((repo / ".git").resolve()))
    ev = _stamp(tmp_path, repo, p, _good(tmp_path, repo, p, target=t))
    assert json.loads(ev.read_text())["commit"] == head


# ---------------------------------------------------------------- D4: the loop's baseline, never the caller's

def test_a_run_without_a_stored_baseline_cannot_stamp(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    cand = card(tmp_path / "cand.json", target=tgt(repo, _head(repo, p)))
    with pytest.raises(release.ReleaseRefused, match="no baseline card from its start"):
        _stamp(tmp_path, repo, p, cand)


def test_a_baseline_swapped_after_the_loop_stored_it_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    cand = _good(tmp_path, repo, p)
    stored = tmp_path / "runs" / p["state"]["run_dir"] / release.BASELINE_CARD
    card(stored, at="2026-12-05T09:00:00Z", target=tgt(repo, base), recall_first_try_rate=0.1)
    with pytest.raises(release.ReleaseRefused, match="changed after the loop stored it"):
        _stamp(tmp_path, repo, p, cand)


def test_a_baseline_swapped_after_stamping_is_refused_at_release(tmp_path, remote):
    """Even with the evidence's own hash recomputed, state.json still holds the loop's."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    stored = ev.parent / release.BASELINE_CARD
    card(stored, at="2026-12-05T09:00:00Z", target=tgt(repo, base), recall_first_try_rate=0.1)
    rec = json.loads(ev.read_text())
    rec["baseline_card"]["sha256"] = release.sha256_file(stored)
    ev.write_text(json.dumps(rec))
    _refused(tmp_path, repo, p, ev, "changed after the loop stored it", origin, base)


def test_evidence_naming_another_baseline_file_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    other = ev.parent / "scorecard" / "my_baseline.json"
    card(other, at="2026-12-05T09:00:00Z", target=tgt(repo, base))
    rec = json.loads(ev.read_text())
    rec["baseline_card"] = {"path": "scorecard/my_baseline.json", "sha256": release.sha256_file(other)}
    ev.write_text(json.dumps(rec))
    _refused(tmp_path, repo, p, ev, "must be the run's own", origin, base)


def test_the_stored_baseline_cannot_also_be_the_candidate(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    stored = store_baseline(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="both the baseline and the candidate"):
        _stamp(tmp_path, repo, p, stored)


def test_a_commit_added_after_the_run_cannot_be_stamped(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    sh(repo, "git", "checkout", "-q", p["state"]["branch"])
    (repo / "src" / "moneta" / "api.py").write_text("X = 9\n")
    sh(repo, *GIT, "commit", "-qam", "after the run")
    late = sh(repo, "git", "rev-parse", "HEAD")
    sh(repo, "git", "checkout", "-q", "main")
    store_baseline(tmp_path, repo, p)
    cand = card(tmp_path / "late.json", target=tgt(repo, late))
    with pytest.raises(release.ReleaseRefused, match="last kept commit"):
        _stamp(tmp_path, repo, p, cand, commit=late)


# ---------------------------------------------------------------- freshness

def test_an_old_card_restamped_today_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    store_baseline(tmp_path, repo, p, at="2026-11-01T09:00:00Z")
    cand = card(tmp_path / "old.json", at="2026-11-02T09:00:00Z", target=tgt(repo, _head(repo, p)))
    _refused(tmp_path, repo, p, _stamp(tmp_path, repo, p, cand), "candidate card was scored", origin, base)


def test_cards_with_the_same_timestamp_are_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    store_baseline(tmp_path, repo, p, at="2026-12-05T10:00:00Z")
    cand = card(tmp_path / "same.json", target=tgt(repo, _head(repo, p)))
    _refused(tmp_path, repo, p, _stamp(tmp_path, repo, p, cand), "not newer than the baseline", origin, base)


# ---------------------------------------------------------------- comparability

@pytest.mark.parametrize("field,value,why", [
    ("fixtures", {"public": "pp"}, "different fixture sets"),
    ("parts", {"recall": {"model": {"per_run": [{}]}}, "utility": {}}, "different parts or repeat counts"),
    ("parts", {"recall": {"model": {"per_run": [{}, {}, {}]}}}, "different parts or repeat counts"),
    ("gpu_gate", "Houdini GUI is open", "GPU parts held back"),
])
def test_cards_that_ran_differently_are_refused(tmp_path, remote, field, value, why):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    stored = ev.parent / release.CANDIDATE_CARD
    data = json.loads(stored.read_text())
    if field == "fixtures":
        data["scorer"]["fixtures"] = value
    else:
        data[field] = value
    stored.write_text(json.dumps(data))
    rec = json.loads(ev.read_text())
    rec["candidate_card"]["sha256"] = release.sha256_file(stored)
    ev.write_text(json.dumps(rec))
    _refused(tmp_path, repo, p, ev, why, origin, base)


@pytest.mark.parametrize("drop", ["split", "model", "repo", "head", "parts", "gpu_gate"])
def test_a_card_missing_a_field_is_refused(tmp_path, drop):
    path = card(tmp_path / "c.json")
    data = json.loads(path.read_text())
    data.pop(drop)
    path.write_text(json.dumps(data))
    with pytest.raises(release.ReleaseRefused, match="missing"):
        release._load_card(path)


# ---------------------------------------------------------------- D3: required headlines

def test_the_required_headlines_are_the_ones_decided(real_required):
    for name in ("hanish", "octavius"):
        assert real_required[name] == {"recall_first_try_rate", "false_recall"}
    # 2026-12-07 16:37: Moneta's are the same numbers with a Moneta store behind recall.
    assert real_required["moneta"] == {"recall_first_try_rate_moneta", "false_recall_moneta"}
    assert "salus" not in real_required and "synapse" not in real_required


def test_a_thin_baseline_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    stored = store_baseline(tmp_path, repo, p)
    data = json.loads(stored.read_text())
    data["headline"].pop("false_recall")
    stored.write_text(json.dumps(data))
    store_sha = release.sha256_file(stored)
    state_path = stored.parent.parent / "state.json"
    state = json.loads(state_path.read_text())
    state["baseline_card_sha256"] = store_sha
    state_path.write_text(json.dumps(state))
    cand = card(tmp_path / "cand.json", target=tgt(repo, _head(repo, p)))
    _refused(tmp_path, repo, p, _stamp(tmp_path, repo, p, cand), "missing required headline", origin, base)


def test_a_target_with_no_required_set_cannot_release(tmp_path, remote, monkeypatch):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", {})
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p), "no required headline set", origin, base)


def test_a_regressed_headline_outside_the_required_set_still_refuses(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p, rig_wired_s_small=20.0), "rig_wired_s_small",
             origin, base)


# ---------------------------------------------------------------- numbers that are not numbers

def test_nan_and_infinity_never_pass():
    base = {"recall_first_try_rate": 0.8, "false_recall": 1}
    assert release.headline_regressions(base, {**base, "recall_first_try_rate": math.nan})
    assert release.headline_regressions(base, {**base, "false_recall": math.inf})
    assert release.headline_regressions({**base, "false_recall": math.inf}, base)
    assert release.headline_regressions({**base, "false_recall": math.nan}, base)
    assert release.headline_regressions(base, {**base, "recall_first_try_rate": 1.5})


def test_nan_in_a_card_file_is_refused(tmp_path, remote):
    """json.loads accepts NaN; the gate must not."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p, recall_first_try_rate=math.nan),
             "recall_first_try_rate", origin, base)


# ---------------------------------------------------------------- the seam with the scorecard

def test_what_the_scorecard_records_is_what_the_gate_accepts(tmp_path, remote, monkeypatch):
    """No hand-built target block: harness/scorecard/run.py resolves the substrate in a
    worktree at each commit, and the gate binds exactly that to the release."""
    sys_path = __import__("sys").path
    sys_path.insert(0, str(release.Path(release.__file__).resolve().parents[1] / "scorecard"))
    import run as scorecard  # noqa: E402
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    head = _head(repo, p)
    blocks = {}
    for role, commit in (("baseline", base), ("candidate", head)):
        wt = tmp_path / f"wt_{role}"
        sh(repo, "git", "worktree", "add", "-q", "--detach", str(wt), commit)
        monkeypatch.setattr(scorecard, "TARGET_PYTHONPATH", [str(wt / "src")])
        blocks[role] = scorecard.resolve_target("moneta", str(wt), "moneta", cwd=str(scorecard.HERE))
    release._bind_cards({"target": blocks["baseline"], "head": "5" * 40},
                        {"target": blocks["candidate"], "head": "5" * 40},
                        name="moneta", repo=repo, commit=head, base_commit=base)
    with pytest.raises(release.ReleaseRefused, match="never measured"):
        release._bind_cards({"target": blocks["candidate"], "head": "5" * 40},
                            {"target": blocks["candidate"], "head": "5" * 40},
                            name="moneta", repo=repo, commit=head, base_commit=base)
