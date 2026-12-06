"""Self-tests for the frozen scorecard. Pure python: no Ollama, no Houdini, no synapse import.

    python -m pytest harness/scorecard/tests -q

Each test shows one rule biting: the judge's five outcomes, holdout never
reaching an evolve run, unmeasured staying unmeasured (never zero), the worst
model run as the headline, the GUI gate failing closed, and the loop's
scorecard metric refusing holdout and unreadable results.
"""
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[0] / "substrate_loop"))
os.environ["SCORECARD_FIXTURES"] = "public"  # tests read the committed sets, never a private copy

import probe_build as pb  # noqa: E402
import probe_recall as pr  # noqa: E402
import probe_utility as pu  # noqa: E402
import run  # noqa: E402
import metrics  # noqa: E402

QUESTIONS = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
PROMPTS = json.loads((HERE / "prompts.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- the question set

def test_question_set_shape():
    items = QUESTIONS["items"]
    assert len(items) == 40
    assert len({i["id"] for i in items}) == 40
    assert sum(i["split"] == "evolve" for i in items) == 30
    assert sum(i["split"] == "holdout" for i in items) == 10
    assert sum(i["kind"] == "negative" for i in items) == 10
    assert sum(i["id"].startswith("tw-") for i in items) == 15  # the tuned why-questions
    for i in items:
        if i["kind"] == "positive":
            assert i["expect"] in QUESTIONS["decisions"], i["id"]


def test_evolve_never_selects_holdout():
    for pool in (QUESTIONS["items"], PROMPTS["prompts"], PROMPTS["build"]):
        assert all(i["split"] == "evolve" for i in pr.select(pool, "evolve"))
        assert all(i["split"] == "holdout" for i in pr.select(pool, "holdout"))
        assert len(pr.select(pool, "all")) == len(pool)


def test_headline_rig_fixture():
    heads = [c for c in PROMPTS["build"] if c.get("headline")]
    assert len(heads) == 1
    fx = heads[0]
    assert fx["roster"] == "only:synapse_solaris_build_graph"
    assert fx["expect_call"]["args"] == {"template": "lighting_rig"}
    assert fx["expect_nodes"] == ["SCENE_INPUT", "env_light", "key_light", "fill_light",
                                  "karma_settings", "OUTPUT", "render"]
    assert fx["expect_inputs"] == {"render": "karma_settings"}
    runaway = next(c for c in PROMPTS["build"] if c["id"] == "b-runaway")
    assert runaway["diagnostic"] is True


# ---------------------------------------------------------------- the judge

DEC = {"twist": {"decision": "Twist slider drives the asset's parts"}}


@pytest.mark.parametrize("kind,result,want", [
    ("positive", {"found": True, "matches": [{"decision": "Twist slider drives the asset's parts"}]}, "hit"),
    ("positive", {"found": True, "matches": [{"decision": "Something else"}]}, "wrong_match"),
    ("positive", {"found": False, "matches": []}, "store_miss"),
    ("positive", None, "store_miss"),
    ("negative", {"found": True, "matches": [{"decision": "x"}]}, "false_recall"),
    ("negative", {"found": False}, "clean"),
])
def test_judge(kind, result, want):
    assert pr.judge({"kind": kind, "expect": "twist"}, DEC, result) == want


# ---------------------------------------------------------------- utility helpers

def test_args_valid():
    schema = {"required": ["template"], "properties": {"template": {"type": "string"},
                                                      "count": {"type": "integer"}}}
    assert pu.args_valid({"template": "lighting_rig"}, schema) == (True, "")
    assert not pu.args_valid({}, schema)[0]
    assert not pu.args_valid({"template": 3}, schema)[0]
    assert not pu.args_valid({"template": "x", "count": True}, schema)[0]  # bool is not an int here
    assert not pu.args_valid("template=x", schema)[0]


def test_bench_by_split_unknown_is_not_zero():
    manifest = {"split": {"evolve": ["a", "b", "c"], "holdout": ["d"]}}
    res = {"results": [{"id": "a", "verdict": "pass", "weight": 2},
                       {"id": "b", "verdict": "fail", "weight": 1},
                       {"id": "c", "verdict": "inconclusive", "weight": 5},
                       {"id": "d", "verdict": "pass", "weight": 1}]}
    ev = run.bench_by_split(res, manifest, "evolve")
    assert ev["competence"] == round(2 / 3, 4) and ev["inconclusive"] == 1 and ev["missing"] == []
    none = run.bench_by_split({"results": [{"id": "c", "verdict": "inconclusive", "weight": 1}]},
                              manifest, "evolve")
    assert none["competence"] is None  # nothing scored: unknown, not 0
    assert run.bench_by_split(res, manifest, "holdout")["competence"] == 1.0


# ---------------------------------------------------------------- the card

def _card(**parts):
    return {"split": "evolve", "repo": "x", "head": "abc", "parts": parts, "wall_s": {"total": 1.0}}


def test_headline_takes_the_worst_model_run_and_skips_unmeasured():
    card = _card(recall={"handler": {"summary": {"hits": 27, "positives": 30, "false_recall": 3}},
                         "model": {"per_run": [{"hits": 20, "positives": 30, "false_recall": 1, "empty_replies": 0},
                                               {"hits": 17, "positives": 30, "false_recall": 2, "empty_replies": 1}]}},
                 utility={"first_call": {"unmeasured": "Houdini GUI is open"}},
                 latency={"unmeasured": "hython not found"})
    hl = run.headline(card)
    assert hl["recall_first_try"] == "20/30 17/30"
    assert hl["recall_first_try_rate"] == round(17 / 30, 4)
    assert hl["false_recall"] == 2 and hl["empty_replies"] == 1
    assert hl["recall_roundtrip"] == "27/30"
    assert "first_call_rate" not in hl  # unmeasured is absent, never 0
    card["headline"] = hl
    text = run.summary_text(card)
    assert "UNMEASURED" in text
    assert text.splitlines()[-1] == f"SCORECARD recall_first_try_rate={round(17 / 30, 4)}"


def test_headline_unmeasured_recall_prints_unmeasured():
    card = _card(recall={"model": {"unmeasured": "model down"}})
    card["headline"] = run.headline(card)
    assert "recall_first_try_rate" not in card["headline"]
    assert run.summary_text(card).splitlines()[-1] == "SCORECARD recall_first_try_rate=unmeasured"


def _build_row(**kw):
    row = {"id": "b-rig", "split": "evolve", "domain": "solaris", "size": "small", "passed": True,
           "headline": True, "wired_s": 15.3,
           "wall_s": 18.7, "model_s": 18.4, "tools_s": 0.23, "cook_s": 0.0, "overhead_s": 0.07,
           "load_s": 3.7, "prompt_s": 0.7, "gen_s": 14.0, "gen_tokens": 1852, "round_trips": 1}
    row.update(kw)
    return row


def test_build_rows_flatten_and_headline():
    rows = [_build_row(), _build_row(size="large", wall_s=19.0),
            _build_row(id="b-sop-1", domain="sop", passed=False, headline=False),
            _build_row(id="b-runaway", domain="general", passed=None, headline=False),  # diagnostic: not scored
            {"id": "b-sop-2", "domain": "sop", "size": "small", "error": "ollama 500", "passed": None}]
    card = _card(build={"legs": {"local": {"rows": rows},
                                 "claude": {"unmeasured": "no ANTHROPIC_API_KEY in this environment"}}})
    hl = run.headline(card)
    assert hl["build_pass"] == "2/4"  # 2 passes; the failure and the error both count against it
    assert hl["rig_wall_s_small"] == 18.7 and hl["rig_wall_s_large"] == 19.0
    assert hl["rig_wired_s_small"] == 15.3
    assert "1 trip" in hl["rig_split_small"]
    flat = run.flatten(card)
    walls = [r for r in flat if r["metric"] == "build.wall_s"]
    assert len(walls) == 4 and {r["tag"] for r in walls} == {"solaris", "sop", "general"}
    card["headline"] = hl
    text = run.summary_text(card)
    assert "build.claude" in text and "UNMEASURED" in text and "ERROR" in text


def test_gui_gate_fails_closed_and_ignores_hython():
    def boom():
        raise OSError("tasklist unavailable")
    assert run.gui_houdini_open(lister=boom)[0] is True
    assert run.gui_houdini_open(lister=lambda: ["hython", "explorer"])[0] is False
    assert run.gui_houdini_open(lister=lambda: ["houdinifx", "explorer"])[0] is True


def test_child_env_drops_the_seat_allowlist(monkeypatch):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", "a,b")
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", "demo")
    env = run.child_env()
    assert "SYNAPSE_WORKER_TOOL_ALLOWLIST" not in env and "SYNAPSE_WORKER_TOOL_MODE" not in env


def test_scorer_hashes_cover_every_probe():
    probes = {p.name for p in HERE.glob("probe_*.py")}
    assert probes <= set(run.SCORER_FILES)
    rec = run.fixture_record()
    assert set(rec) == {"questions.json", "prompts.json"}
    assert {v["set"] for v in rec.values()} == {"public"}


def test_private_fixture_wins_unless_forced_public(tmp_path, monkeypatch):
    monkeypatch.setattr(pr, "PRIVATE", tmp_path)
    monkeypatch.setattr(pr, "HERE", tmp_path / "pub")
    (tmp_path / "questions.json").write_text("{}")
    monkeypatch.setenv("SCORECARD_FIXTURES", "")
    assert pr.fixture("questions.json") == (tmp_path / "questions.json", "private")
    assert pr.fixture("prompts.json") == (tmp_path / "pub" / "prompts.json", "public")
    monkeypatch.setenv("SCORECARD_FIXTURES", "public")
    assert pr.fixture("questions.json")[1] == "public"


# Words that belong only in fixtures_private/, listed by hash so this test does not quote them.
_PRIVATE_WORD_HASHES = {"98f1b30f0b76", "18d63be10ad5", "fecb03659486", "585e326224a0"}


def test_committed_fixtures_quote_no_private_material():
    import hashlib
    import re
    for f in sorted(HERE.rglob("*")):
        if not f.is_file() or "fixtures_private" in f.parts or "__pycache__" in f.parts:
            continue
        for word in set(re.findall(r"[a-z0-9]+", f.read_text(encoding="utf-8").lower())):
            assert hashlib.sha256(word.encode()).hexdigest()[:12] not in _PRIVATE_WORD_HASHES, (f.name, "private word")
    ignore = (HERE.parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "harness/scorecard/fixtures_private/" in ignore


def test_expected_call_allows_extra_arguments():
    want = {"name": "synapse_solaris_build_graph", "args": {"template": "lighting_rig"}}
    assert pb.call_matches(want, "synapse_solaris_build_graph", {"template": "lighting_rig", "parent": "/stage"})
    assert not pb.call_matches(want, "synapse_solaris_build_graph", {"template": "other"})
    assert not pb.call_matches(want, "houdini_create_node", {"template": "lighting_rig"})


# ---------------------------------------------------------------- the loop's scorecard metric

def test_metric_refuses_holdout():
    with pytest.raises(metrics.MetricUnreadable, match="evolve split only"):
        metrics.measure({"kind": "scorecard", "split": "holdout"}, cwd=".")


def _fake_run(card_or_none, seen):
    def fake(cmd, cwd, env, timeout):
        seen.append(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        if card_or_none is not None:
            (out / "scorecard_evolve.json").write_text(json.dumps(card_or_none), encoding="utf-8")
        return "scorer output"
    return fake


def test_metric_reads_the_headline(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(metrics, "_run", _fake_run({"headline": {"recall_first_try_rate": 0.6}}, seen))
    value, detail = metrics.measure({"kind": "scorecard", "model": "some:tag"}, cwd=str(tmp_path))
    assert value == 0.6 and detail == "scorer output"
    cmd = seen[0]
    assert cmd[cmd.index("--split") + 1] == "evolve"
    assert cmd[cmd.index("--repo") + 1] == str(tmp_path)  # the candidate is what gets scored
    assert cmd[cmd.index("--parts") + 1] == "recall"


@pytest.mark.parametrize("card", [None, {"headline": {}}, {"headline": {"recall_first_try_rate": None}}])
def test_metric_unmeasured_is_unreadable(monkeypatch, tmp_path, card):
    monkeypatch.setattr(metrics, "_run", _fake_run(card, []))
    with pytest.raises(metrics.MetricUnreadable):
        metrics.measure({"kind": "scorecard", "model": "some:tag"}, cwd=str(tmp_path))


def test_metric_takes_the_model_from_the_environment(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(metrics, "_run", _fake_run({"headline": {"recall_first_try_rate": 0.5}}, seen))
    monkeypatch.setenv("SYNAPSE_SCORECARD_MODEL", "env:tag")
    assert metrics.measure({"kind": "scorecard"}, cwd=str(tmp_path))[0] == 0.5
    assert seen[0][seen[0].index("--model") + 1] == "env:tag"
    monkeypatch.delenv("SYNAPSE_SCORECARD_MODEL")
    with pytest.raises(metrics.MetricUnreadable, match="needs the local model"):
        metrics.measure({"kind": "scorecard"}, cwd=str(tmp_path))


def test_no_probe_function_uses_a_name_before_importing_it_locally():
    # An import inside a function makes the name local to all of it, so a use
    # earlier in the same function raises UnboundLocalError at run time.
    import ast
    here = Path(__file__).resolve().parents[1]
    for path in sorted(here.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for imp in [n for n in ast.walk(fn) if isinstance(n, (ast.Import, ast.ImportFrom))]:
                for alias in imp.names:
                    name = alias.asname or alias.name.split(".")[0]
                    early = [n.lineno for n in ast.walk(fn)
                             if isinstance(n, ast.Name) and n.id == name and n.lineno < imp.lineno]
                    assert not early, (path.name, fn.name, name, early)
