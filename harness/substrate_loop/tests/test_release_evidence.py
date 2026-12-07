"""Forged, replayed and stale evidence (refuter review 2). A card counts only for
the commit and the repo it scored, the baseline only for the run's base, the
candidate only for the run's last kept commit, and only when both cards ran
the same scorer, fixtures, parts and repeats with the GPU parts clear.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
import math
from datetime import timedelta

import pytest

from test_release_and_caps import (GIT, NOW, _plan, _runner, card, evidence, release, remote,  # noqa: F401
                                   sh)
from test_release_gate import _refused


def _stamp(tmp_path, repo, p, cand, base, commit=None):
    head = commit or sh(repo, "git", "rev-parse", p["state"]["branch"])
    return release.write_evidence(tmp_path / "runs" / p["state"]["run_dir"], head, cand, base,
                                  now=NOW - timedelta(hours=1), repo=repo)


def _cards(tmp_path, repo, p, cand_kw=None, base_kw=None):
    head = sh(repo, "git", "rev-parse", p["state"]["branch"])
    base = card(tmp_path / "b.json", **{"at": "2026-12-05T09:00:00Z", "repo": repo, "head": p["state"]["base"],
                                         **(base_kw or {})})
    cand = card(tmp_path / "c.json", **{"repo": repo, "head": head, **(cand_kw or {})})
    return cand, base


# ---------------------------------------------------------------- binding

def test_a_card_that_scored_synapse_is_refused_for_a_substrate_commit(tmp_path, remote):
    """Today's scorecard records the SYNAPSE tree it ran in (D1): such a card never
    measured Moneta, so it can never release Moneta."""
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    cand = card(tmp_path / "bad.json", repo="C:/synapse-build/selfimprove-m1", head="c07b36cc" + "0" * 32)
    _, b = _cards(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="never measured this repo's code"):
        _stamp(tmp_path, repo, p, cand, b)


def test_a_card_from_another_repo_is_refused(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    head = sh(repo, "git", "rev-parse", p["state"]["branch"])
    cand = card(tmp_path / "bad.json", repo=tmp_path / "SYNAPSE", head=head)
    _, b = _cards(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="scored the repo at"):
        _stamp(tmp_path, repo, p, cand, b)


def test_one_card_cannot_be_both_baseline_and_candidate(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    c, _ = _cards(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="both the baseline and the candidate"):
        _stamp(tmp_path, repo, p, c, c)
    copy = tmp_path / "copy.json"
    copy.write_text(c.read_text())
    with pytest.raises(release.ReleaseRefused, match="baseline card scored"):
        _stamp(tmp_path, repo, p, c, copy)


def test_a_baseline_from_another_commit_is_refused_at_release(tmp_path, remote):
    """Stamped honestly, then the stored baseline swapped for one scored elsewhere."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    ev = evidence(tmp_path, repo, p)
    stored = ev.parent / "scorecard" / "baseline.json"
    card(stored, at="2026-12-05T09:00:00Z", repo=repo, head="1" * 40)
    rec = json.loads(ev.read_text())
    rec["baseline_card"]["sha256"] = release.sha256_file(stored)
    ev.write_text(json.dumps(rec))
    _refused(tmp_path, repo, p, ev, "baseline card scored", origin, base)


def test_a_commit_added_after_the_run_cannot_be_stamped(tmp_path, remote):
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    sh(repo, "git", "checkout", "-q", p["state"]["branch"])
    (repo / "src" / "moneta" / "api.py").write_text("X = 9\n")
    sh(repo, *GIT, "commit", "-qam", "after the run")
    late = sh(repo, "git", "rev-parse", "HEAD")
    sh(repo, "git", "checkout", "-q", "main")
    cand = card(tmp_path / "bad.json", repo=repo, head=late)
    _, b = _cards(tmp_path, repo, p)
    with pytest.raises(release.ReleaseRefused, match="last kept commit"):
        _stamp(tmp_path, repo, p, cand, b, commit=late)


# ---------------------------------------------------------------- freshness

def test_an_old_card_restamped_today_is_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    c, b = _cards(tmp_path, repo, p, base_kw={"at": "2026-11-01T09:00:00Z"})
    c = card(c, at="2026-11-02T09:00:00Z", repo=repo, head=sh(repo, "git", "rev-parse", p["state"]["branch"]))
    _refused(tmp_path, repo, p, _stamp(tmp_path, repo, p, c, b), "candidate card was scored", origin, base)


def test_cards_with_the_same_timestamp_are_refused(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    c, b = _cards(tmp_path, repo, p, base_kw={"at": "2026-12-05T10:00:00Z"})
    _refused(tmp_path, repo, p, _stamp(tmp_path, repo, p, c, b), "not newer than the baseline", origin, base)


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
    stored = ev.parent / "scorecard" / "candidate.json"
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


def test_a_thin_baseline_is_refused(tmp_path, remote):
    """A baseline without the required headlines checks almost nothing."""
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    c, b = _cards(tmp_path, repo, p)
    data = json.loads(b.read_text())
    data["headline"].pop("false_recall")
    b.write_text(json.dumps(data))
    _refused(tmp_path, repo, p, _stamp(tmp_path, repo, p, c, b), "missing required headline", origin, base)


def test_a_target_with_no_required_set_cannot_release(tmp_path, remote, monkeypatch):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", {})
    _refused(tmp_path, repo, p, evidence(tmp_path, repo, p), "no required headline set", origin, base)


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
