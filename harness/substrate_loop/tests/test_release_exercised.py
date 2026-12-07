"""A target is released only if a probe actually ran its code (decision of
2026-12-07 16:37). At least one required headline must come from a scorecard
part that recorded calls into the target module during recall, on both cards,
for the module the card says it imported. Moneta's is recall_moneta (a scratch
Moneta store behind the recall questions). Hanish and Octavius have no such
probe yet, so they refuse "not exercised".

    python -m pytest harness/substrate_loop/tests -q
"""
import json

import pytest

from test_release_and_caps import (_plan, card, exercised, release, remote, sh,  # noqa: F401
                                   store_baseline, tgt)
from test_release_evidence import _head, _stamp
from test_release_gate import _refused

REPO = "C:/subs/Moneta"


def _cards(tmp_path, base_ex="auto", cand_ex="auto", name="moneta", part="recall"):
    t = tgt(REPO, "a" * 40, name=name)
    base = card(tmp_path / "b.json", target=t, ex=base_ex)
    cand = card(tmp_path / "c.json", target={**t, "head": "b" * 40}, ex=cand_ex)
    b, c = (json.loads(x.read_text()) for x in (base, cand))
    if part != "recall":  # move the record to the part the real table names
        for d in (b, c):
            if "exercised" in d["parts"]["recall"]:
                d["parts"][part] = {"exercised": d["parts"]["recall"].pop("exercised")}
    return b, c, t


# ---------------------------------------------------------------- the real table

def test_moneta_is_exercised_by_recall_moneta_and_requires_its_headlines(real_required, real_exercised):
    assert real_required["moneta"] == {"recall_first_try_rate_moneta", "false_recall_moneta"}
    part, produces = real_exercised["moneta"]
    assert part == "recall_moneta" and produces & real_required["moneta"]


def test_hanish_and_octavius_have_no_exercising_probe_yet(real_exercised):
    assert set(real_exercised) == {"moneta"}


def test_the_moneta_counts_are_lower_is_better():
    for k in ("false_recall_moneta", "roundtrip_false_recall_moneta", "empty_replies_moneta"):
        assert k in release.LOWER_IS_BETTER
    assert release.headline_regressions({"false_recall_moneta": 0}, {"false_recall_moneta": 1})
    assert release.headline_regressions({"recall_first_try_rate_moneta": 0.8},
                                         {"recall_first_try_rate_moneta": 0.6})
    assert not release.headline_regressions({"false_recall_moneta": 1, "recall_first_try_rate_moneta": 0.6},
                                            {"false_recall_moneta": 0, "recall_first_try_rate_moneta": 0.8})


@pytest.mark.parametrize("name", ["hanish", "octavius"])
def test_a_target_no_probe_exercises_refuses(tmp_path, monkeypatch, real_exercised, real_required, name):
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", real_required)
    b, c, _ = _cards(tmp_path, name=name)
    with pytest.raises(release.ReleaseRefused, match="not exercised: no scorecard probe calls into " + name):
        release.check_exercised(name, b, c)


def test_moneta_with_the_real_table_passes_on_a_recall_moneta_record(tmp_path, monkeypatch,
                                                                     real_exercised, real_required):
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", real_required)
    b, c, _ = _cards(tmp_path, part="recall_moneta")
    assert release.check_exercised("moneta", b, c) == "recall_moneta"


def test_a_record_under_the_jsonl_recall_part_does_not_count_for_moneta(tmp_path, monkeypatch,
                                                                       real_exercised, real_required):
    """The plain recall part runs jsonl: calls recorded there are not the part the table names."""
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", real_required)
    b, c, _ = _cards(tmp_path, part="recall")
    with pytest.raises(release.ReleaseRefused, match="has no recall_moneta record"):
        release.check_exercised("moneta", b, c)


def test_a_part_that_produces_no_required_headline_does_not_count(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "EXERCISED_BY", {"moneta": ("recall", frozenset({"something_else"}))})
    b, c, _ = _cards(tmp_path)
    with pytest.raises(release.ReleaseRefused, match="none of moneta's required headlines"):
        release.check_exercised("moneta", b, c)


# ---------------------------------------------------------------- the record itself

@pytest.mark.parametrize("role", ["base", "cand"])
@pytest.mark.parametrize("bad, match", [
    (None, "has no recall record"),
    ({"calls": 0, "calls_by_phase": {"recall": 0}}, "recorded 0 call"),
    ({"calls": 30, "calls_by_phase": {"store": 30}}, "None during recall"),
    ({"calls": 30, "calls_by_phase": {"store": 30, "recall": 0}}, "0 during recall"),
    ({"calls": True, "calls_by_phase": {"recall": True}}, "recorded True call"),
    ({"calls": "12", "calls_by_phase": {"recall": "12"}}, "recorded '12' call"),
])
def test_a_card_that_never_reached_the_module_is_not_exercised(tmp_path, role, bad, match):
    t = tgt(REPO, "a" * 40)
    rec = None if bad is None else {**exercised(t), **bad}
    b, c, _ = _cards(tmp_path, **{f"{role}_ex": rec})
    with pytest.raises(release.ReleaseRefused, match="not exercised: .*" + match):
        release.check_exercised("moneta", b, c)


def test_calls_into_another_copy_of_the_module_do_not_count(tmp_path):
    """The probe ran Moneta, but not the checkout the card's target block imported."""
    t = tgt(REPO, "a" * 40)
    stray = exercised(t, module_file="C:/site-packages/moneta/__init__.py")
    b, c, _ = _cards(tmp_path, cand_ex=stray)
    with pytest.raises(release.ReleaseRefused, match="not exercised: the candidate card's recall called"):
        release.check_exercised("moneta", b, c)


# ---------------------------------------------------------------- the seam with the scorecard

def test_what_the_probe_records_is_what_the_gate_accepts(tmp_path, remote, monkeypatch,
                                                         real_exercised, real_required):
    """No hand-built record: run.resolve_target writes each card's target block, a
    probe_recall.CallCounter counts a call landing in that module during recall,
    run.headline reads the _moneta numbers, and the real tables judge the result."""
    import sys
    sys.path.insert(0, str(release.Path(release.__file__).resolve().parents[1] / "scorecard"))
    import probe_recall
    import run as scorecard
    monkeypatch.setattr(release, "EXERCISED_BY", real_exercised)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", real_required)
    _, repo, base = remote
    p = _plan(tmp_path, repo, base)
    head = _head(repo, p)
    built = {}
    for role, commit in (("baseline", base), ("candidate", head)):
        wt = tmp_path / f"wt_{role}"
        sh(repo, "git", "worktree", "add", "-q", "--detach", str(wt), commit)
        monkeypatch.setattr(scorecard, "TARGET_PYTHONPATH", [str(wt / "src")])
        block = scorecard.resolve_target("moneta", str(wt), "moneta", cwd=str(scorecard.HERE))
        counter = probe_recall.CallCounter(release.Path(block["module_file"]).parent)
        ns = {}  # a function whose code lives in the module the card imported
        exec(compile("def search():\n    return 1\n", block["module_file"], "exec"), ns)
        counter.start()
        try:
            counter.phase = "recall"
            ns["search"]()
        finally:
            counter.stop()
        summary = {"positives": 5, "hits": 4, "false_recall": 0, "empty_replies": 0}
        c = {"head": "5" * 40, "target": block,
             "parts": {"recall_moneta": {"handler": {"summary": summary}, "model": {"per_run": [summary]},
                                         "exercised": counter.record(block["module_file"])}}}
        c["headline"] = scorecard.headline(c)
        built[role] = c
    assert release.check_exercised("moneta", built["baseline"], built["candidate"]) == "recall_moneta"
    assert not release.headline_regressions(built["baseline"]["headline"], built["candidate"]["headline"])
    assert real_required["moneta"] <= set(built["baseline"]["headline"])


# ---------------------------------------------------------------- end to end

def test_a_release_whose_candidate_never_exercised_moneta_pushes_nothing(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    store_baseline(tmp_path, repo, p)
    cand = card(tmp_path / "cand.json", target=tgt(repo, _head(repo, p)), ex=None)
    ev = _stamp(tmp_path, repo, p, cand)  # stamping binds the cards; the gate judges them
    _refused(tmp_path, repo, p, ev, "not exercised", origin=origin, base=base)


def test_a_release_whose_baseline_never_exercised_moneta_pushes_nothing(tmp_path, remote):
    origin, repo, base = remote
    p = _plan(tmp_path, repo, base)
    store_baseline(tmp_path, repo, p, ex=None)
    cand = card(tmp_path / "cand.json", target=tgt(repo, _head(repo, p)))
    ev = _stamp(tmp_path, repo, p, cand)
    _refused(tmp_path, repo, p, ev, "not exercised: the baseline", origin=origin, base=base)
