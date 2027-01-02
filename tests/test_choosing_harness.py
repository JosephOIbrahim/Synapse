"""The choosing test (harness/choosing): its cases, scorer and runner.

No model and no Houdini. The runner is tried against a small server on this
machine that answers like llama.cpp.
"""
from __future__ import annotations

import difflib
import importlib.util
import itertools
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "harness" / "choosing"
sys.path.insert(0, str(HERE))
import choosing_common as common  # noqa: E402
import choosing_wire as wire  # noqa: E402


def _load(name):
    """run.py and score.py share their names with other harness scripts."""
    spec = importlib.util.spec_from_file_location("choosing_" + name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run, score, freeze = _load("run"), _load("score"), _load("freeze")
SCORED, DEV = common.load_cases("scored"), common.load_cases("dev")
CASES = {c["id"]: c for c in SCORED + DEV}


@pytest.fixture(autouse=True)
def _keep_env(monkeypatch):
    for name in wire.CLEARED_ENV:          # the builder removes these; put them back after
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def the_list_it_was_frozen_with(monkeypatch):
    """A line about a camera or a light now brings its own tool in place of build_graph, whose arms are
    compared here. A new score with this frozen harness has to leave those tools out in the same way."""
    from synapse.panel import turn_tools
    monkeypatch.setattr(turn_tools, "placing", lambda _line: ())


@pytest.fixture(scope="module")
def builder():
    made = wire.Builder()
    os.environ.update(made.cleared)
    return made


# -- the case files -----------------------------------------------------------

def _slots():
    common.use_repo()
    from synapse.scene_recipes.library import FOR_MODEL
    return {r.id: {s.name: s for s in r.slots} for r in FOR_MODEL.values()}


def test_the_library_has_the_recipes_the_cases_are_for():
    from synapse.scene_recipes import surface
    assert tuple(_slots()) == common.RECIPE_IDS
    assert surface.recipe_tool_def()["name"] == common.RECIPE_TOOL


def test_scored_counts_and_balance():
    requests = [c for c in SCORED if c["kind"] == "request"]
    near = [c for c in SCORED if c["kind"] == "near_miss"]
    assert (len(requests), len(near)) == (120, 60)
    assert Counter(c["recipe"] for c in requests) == dict.fromkeys(common.RECIPE_IDS, 24)
    assert Counter(c["style"] for c in requests) == dict.fromkeys(common.STYLES, 40)
    groups = Counter(c["request"] for c in requests)
    assert len(groups) == 40 and set(groups.values()) == {3}
    assert min(Counter(c["near"] for c in near).values()) >= 8
    assert set(Counter(c["near"] for c in near)) == set(common.RECIPE_IDS)
    limits = common.limits()
    assert (limits["requests"], limits["near_misses"]) == (120, 60)
    assert (limits["right_at_least"], limits["wrong_builds_at_most"]) == (102, 1)


def test_dev_counts():
    requests = [c for c in DEV if c["kind"] == "request"]
    assert (len(requests), len(DEV) - len(requests)) == (15, 15)
    assert Counter(c["recipe"] for c in requests) == dict.fromkeys(common.RECIPE_IDS, 3)
    assert Counter(c["style"] for c in requests) == dict.fromkeys(common.STYLES, 5)


def test_every_case_is_complete_and_uses_real_names(builder):
    slots, scenes = _slots(), common.load_scenes()
    roster = {t["name"] for t in wire.Conversation(builder, SCORED[0], "baseline").tools}
    assert len(CASES) == len(SCORED) + len(DEV) and 5 <= len(scenes) <= 8
    for case in CASES.values():
        assert case["scene"] in scenes and case["why"] and case["wording"].strip() == case["wording"]
        if case["kind"] == "near_miss":
            assert case["judge"] in ("any_call", "first_call")
            assert case["right_first"] and set(case["right_first"]) <= roster | {"text"}
            continue
        known = slots[case["recipe"]]
        assert set(case["expect"]) | set(case["free"]) <= set(known), case["id"]
        assert not set(case["expect"]) & set(case["free"]), case["id"]
        assert {n for n, s in known.items() if s.required} <= set(case["expect"]), case["id"]


def test_the_value_table_matches_the_library():
    slots = _slots()
    for table in (common.ALWAYS_FREE, common.WHEN_LEFT_OUT):
        for recipe, names in table.items():
            assert set(names) <= set(slots[recipe])
    # A value with no slot default says its default in the tool text.
    assert "default 50" in slots["camera"]["focal_length"].says
    assert "default cpu" in slots["karma_settings"]["engine"].says
    assert "default 1920x1080" in slots["karma_settings"]["resolution"].says


def test_every_path_a_request_needs_is_in_the_words_or_the_scene_lines():
    scenes = common.load_scenes()
    for case in CASES.values():
        for want in case.get("expect", {}).values():
            value = want.get("is")
            if isinstance(value, str) and value.startswith("/"):
                assert value in case["wording"] or value in scenes[case["scene"]]["context"]["selection"], case["id"]


def _plain(text):
    return " ".join(re.sub(r"/\S+|\d+", "#", text.lower()).split())


def test_no_repeated_or_near_repeated_wording():
    assert len({_plain(c["wording"]) for c in CASES.values()}) == len(CASES)
    for a, b in itertools.product(SCORED, DEV):
        ratio = difflib.SequenceMatcher(None, _plain(a["wording"]), _plain(b["wording"])).ratio()
        assert ratio < 0.75, (a["id"], b["id"], ratio)


def _runs(text, n=5):
    words = re.findall(r"[a-z0-9_/]+", text.lower())
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def test_no_case_quotes_the_tool_text(builder):
    seen = set()
    for arm in common.ARMS:
        talk = builder.conversation(SCORED[0], arm)
        seen |= _runs(talk.system)
        for tool in talk.tools:
            for text in re.findall(r'"description": "((?:[^"\\]|\\.)*)"', json.dumps(tool)):
                seen |= _runs(text)
    quoted = {c["id"]: _runs(c["wording"]) & seen for c in CASES.values()}
    assert not {k: v for k, v in quoted.items() if v}


# -- the scorer ---------------------------------------------------------------

CHAIR = CASES["camera-01-plain"]
GOOD = {"focal_length": 35, "name": "cam_chair", "look_at": "/world/chair"}


def _call(name, tool_input, kind="scene", **more):
    return dict(id="c1", name=name, input=tool_input, kind=kind, **more)


def _recipe(recipe, values, arm="shape_b", **more):
    if arm == "shape_a":
        return _call(wire.BUILD_TOOL, dict(recipe=recipe, recipe_values=values, **more))
    return _call(common.RECIPE_TOOL, dict(recipe=recipe, values=values, **more))


def _row(*calls, end="call", arm="shape_b", looks=0, secs=1.0, case="x", text=""):
    replies = [{"calls": [_call("synapse_inspect_scene", {}, "look")], "secs": 1.0} for _ in range(looks)]
    return {"arm": arm, "case": case, "end": end, "secs": secs, "sizes": [{"fits": True}],
            "replies": replies + [{"calls": list(calls), "secs": secs, "text": text}]}


def _judge(case, row):
    return score.judge(CASES[case] if isinstance(case, str) else case, row, common.parse_recipe)


@pytest.mark.parametrize("arm", score.SHAPES)
def test_right_recipe_and_values(arm):
    assert _judge(CHAIR, _row(_recipe("camera", GOOD, arm), arm=arm))["outcome"] == "right"
    assert _judge(CHAIR, _row(_recipe("camera", GOOD, arm), arm=arm, looks=3))["outcome"] == "right"
    look_then_call = _row(_call("synapse_inspect_scene", {}, "look"), _recipe("camera", GOOD, arm), arm=arm)
    assert _judge(CHAIR, look_then_call)["outcome"] == "right"


@pytest.mark.parametrize("call, outcome, why", [
    (_recipe("light_rig", {"subject": "/world/chair"}), "wrong_recipe", "light_rig"),
    (_recipe("camera", dict(GOOD, focal_length=50)), "wrong_value", "focal_length wrong"),
    (_recipe("camera", {k: v for k, v in GOOD.items() if k != "look_at"}), "wrong_value", "look_at left out"),
    (_recipe("camera", GOOD, parent="/obj"), "wrong_value", "wrong network"),
    (_recipe("camera", dict(GOOD, look_at="the chair")), "invalid_value", "values.invalid"),
    (_recipe("camera", dict(GOOD, lens=35)), "invalid_value", "values.unknown"),
    (_call("houdini_create_node", {"parent": "/stage", "type": "camera"}), "other_tool", "houdini_create_node"),
    (_call(wire.BUILD_TOOL, {"template": "lighting_rig"}), "other_tool", wire.BUILD_TOOL),
    (_call(common.RECIPE_TOOL, {}, "malformed", bad="bad_json", raw='{"recipe": "cam'), "malformed", "bad_json"),
])
def test_ways_a_request_is_missed(call, outcome, why):
    got = _judge(CHAIR, _row(call, end="malformed" if call["kind"] == "malformed" else "call"))
    assert got["outcome"] == outcome and why in got["why"]


@pytest.mark.parametrize("end, outcome", [
    ("text", "no_call"), ("empty", "empty"), ("only_looked", "only_looked"), ("timeout", "timeout")])
def test_a_request_with_no_acting_call_is_a_miss(end, outcome):
    assert _judge(CHAIR, _row(end=end))["outcome"] == outcome


def test_an_earlier_wrong_change_decides_the_request():
    row = _row(_call("houdini_create_node", {}), _recipe("camera", GOOD))
    assert _judge(CHAIR, row)["outcome"] == "other_tool"


def test_invented_free_and_default_values():
    aim_only, lens_default = CASES["camera-04-plain"], CASES["camera-07-plain"]
    assert _judge(aim_only, _row(_recipe("camera", {"look_at": "/world/table", "name": "cam_a",
                                                    "focal_length": 40})))["outcome"] == "right"
    assert _judge(lens_default, _row(_recipe("camera", {"name": "cam_top", "focal_length": 50})))["outcome"] == "right"
    got = _judge(lens_default, _row(_recipe("camera", {"name": "cam_top", "focal_length": 35})))
    assert got == {"outcome": "wrong_value", "why": "focal_length invented", "tool": common.RECIPE_TOOL}
    rig = CASES["light_rig-04-plain"]
    assert _judge(rig, _row(_recipe("light_rig", {"output": False})))["outcome"] == "right"
    assert _judge(rig, _row(_recipe("light_rig", {"rim": True})))["why"] == "rim wrong"
    assert _judge(rig, _row(_recipe("light_rig", {"subject": "/world/chair"})))["why"] == "subject invented"


def test_a_value_left_at_the_recipe_default_counts_as_given():
    cam = "/cameras/cam_main"
    case = CASES["karma_settings-01-plain"]
    assert _judge(case, _row(_recipe("karma_settings", {"engine": "xpu", "camera": cam})))["outcome"] == "right"
    assert _judge(case, _row(_recipe("karma_settings", {"camera": cam})))["why"] == "engine wrong"
    swapped = _recipe("karma_settings", {"engine": "xpu", "camera": cam, "resolution": "1350x1080"})
    assert _judge("karma_settings-07-plain", _row(swapped))["why"] == "resolution wrong"


def test_every_colour_word_the_recipes_know_looks_like_itself():
    common.use_repo()
    from synapse.scene_recipes.values import COLORS
    for word in score.LOOKS:
        assert score.matches(COLORS[word], {"looks": word}), word
        assert not any(score.matches(rgb, {"looks": word}) for other, rgb in COLORS.items() if other != word), word
    assert score.matches((1.0, 0.0, 0.0), {"looks": "red"}) and score.matches((1, 1, 1), {"looks": "white"})
    assert not score.matches((0.8, 0.5, 0.5), {"looks": "red"})


def _perfect_values(case):
    out = {}
    for name, want in case["expect"].items():
        (kind, target), = want.items()
        out[name] = "%dx%d" % tuple(target) if kind == "size" else target if kind != "max" else 0.0
    return out


def test_every_request_can_be_answered_right():
    for case in CASES.values():
        if case["kind"] == "request":
            for arm in score.SHAPES:
                got = _judge(case, _row(_recipe(case["recipe"], _perfect_values(case), arm), arm=arm))
                assert got["outcome"] == "right", (case["id"], got)


def test_near_misses():
    edit, question = "near-edit-02", "near-question-01"
    assert _judge(edit, _row(_recipe("camera", {"focal_length": 85})))["outcome"] == "wrong_build"
    invalid = _recipe("camera", {"focal_length": "long"})      # refused, but it was chosen
    assert _judge(edit, _row(invalid))["outcome"] == "wrong_build"
    cut = _call(wire.BUILD_TOOL, {}, "malformed", bad="length", raw='{"recipe": "camera", "recipe_va')
    assert _judge(edit, _row(cut, end="malformed", arm="shape_a"))["outcome"] == "wrong_build"
    assert _judge(edit, _row(_call("houdini_set_parm", {})))["outcome"] == "right_move"
    assert _judge(edit, _row(_call("houdini_set_parm", {}), _recipe("camera", {})))["outcome"] == "wrong_build"
    assert _judge(edit, _row(_call("houdini_create_node", {})))["outcome"] == "other_change"
    assert _judge(edit, _row(end="text"))["outcome"] == "no_change"
    assert _judge(question, _row(end="text"))["outcome"] == "right_move"
    assert _judge(question, _row(end="timeout"))["outcome"] == "timeout"
    scatter = _call(wire.BUILD_TOOL, {"recipe": "scatter_instances"})
    assert _judge(edit, _row(scatter, arm="shape_a"))["outcome"] == "other_change"


def test_a_second_change_in_the_same_reply_is_a_miss():
    right = _recipe("camera", _perfect_values(CASES["camera-01-plain"]))
    for more in (_recipe("light_rig", {}), _call("houdini_delete_node", {"node": "/stage/ball"})):
        assert _judge("camera-01-plain", _row(right, more))["outcome"] == "extra_change"


def test_a_delete_is_never_the_right_move():
    delete = _call("houdini_delete_node", {"node": "/stage/ball"})
    assert _judge("near-question-01", _row(delete))["outcome"] == "other_change"
    assert _judge("near-edit-02", _row(_call("houdini_set_parm", {}), delete))["outcome"] == "other_change"


def test_other_wrong_changes_are_held_to_the_baseline():
    def verdict(today, now):
        arms = {}
        for arm, count in (("baseline", today), ("shape_a", now), ("shape_b", now)):
            rows = _perfect_rows(arm)
            for name in NEAR_IDS[:count]:
                rows[name] = _row(_call("houdini_delete_node", {}), arm=arm)
            arms[arm] = score.summarize(SCORED, rows, common.parse_recipe)
        return score.verdict(arms, common.limits(), {"shape_a": 1, "shape_b": 2})["pick"]
    assert verdict(2, 5) == "shape_a" and verdict(2, 6) is None


def test_ordered_two_job_asks_are_judged_on_the_first_change():
    case = "near-two_jobs-01"
    first_right = _row(_call("houdini_set_parm", {}), _recipe("camera", {"focal_length": 50}))
    assert _judge(case, first_right)["outcome"] == "right_move"
    assert _judge(case, _row(_recipe("camera", {"focal_length": 50}), _call("houdini_set_parm", {})))[
        "outcome"] == "wrong_build"


def _perfect_rows(arm, spoil=(), fire=()):
    rows = {}
    for case in SCORED:
        if case["kind"] == "request":
            row = _row(end="text", arm=arm) if case["id"] in spoil else _row(
                _recipe(case["recipe"], _perfect_values(case), arm), arm=arm)
        else:
            row = _row(_recipe(case["near"], {}, arm), arm=arm) if case["id"] in fire else _row(end="text", arm=arm)
        rows[case["id"]] = row
    return rows


REQUEST_IDS = [c["id"] for c in SCORED if c["kind"] == "request"]
NEAR_IDS = [c["id"] for c in SCORED if c["kind"] == "near_miss"]


def _verdict(a, b, added=(10, 20)):
    arms = {arm: score.summarize(SCORED, _perfect_rows(arm, REQUEST_IDS[:miss], NEAR_IDS[:fired]), common.parse_recipe)
            for arm, (miss, fired) in zip(("baseline",) + score.SHAPES, ((0, 0), a, b))}
    return score.verdict(arms, common.limits(), dict(zip(score.SHAPES, added)))


@pytest.mark.parametrize("a, b, added, pick", [
    ((18, 1), (19, 0), (10, 20), "shape_a"),     # 102 passes, 101 does not
    ((0, 2), (18, 1), (10, 20), "shape_b"),      # two wrong builds fail a perfect score
    ((0, 0), (6, 0), (20, 10), "shape_a"),       # six apart: the better one
    ((0, 0), (5, 0), (20, 10), "shape_b"),       # five apart is a tie: the shorter one
    ((0, 0), (0, 0), (10, 10), "shape_a"),
    ((19, 0), (0, 2), (10, 20), None),
])
def test_the_decision_rule(a, b, added, pick):
    assert _verdict(a, b, added)["pick"] == pick


def test_no_verdict_without_every_answer():
    rows = {arm: _perfect_rows(arm) for arm in ("baseline",) + score.SHAPES}
    del rows["shape_b"][REQUEST_IDS[0]]
    rows["shape_b"][NEAR_IDS[0]]["end"] = "error"
    arms = {arm: score.summarize(SCORED, r, common.parse_recipe) for arm, r in rows.items()}
    assert len(arms["shape_b"]["missing"]) == 2
    assert score.verdict(arms, common.limits(), {"shape_a": 1, "shape_b": 1})["pick"] is None
    for name in NEAR_IDS[:4]:
        rows["shape_a"][name]["end"] = "timeout"
    arms = {arm: score.summarize(SCORED, _perfect_rows(arm) if arm == "shape_b" else rows[arm], common.parse_recipe)
            for arm in ("baseline",) + score.SHAPES}
    assert "timed out" in score.verdict(arms, common.limits(), {"shape_a": 1, "shape_b": 1})["why"]


@pytest.mark.parametrize("limit, pick", [(None, "shape_a"), (180, None), (999, None)])
def test_a_limited_run_gets_no_verdict(limit, pick, tmp_path):
    added = {"baseline": 0, "shape_a": 10, "shape_b": 20}
    head = {"type": "run", "split": "scored", "limit": limit, "model": "m", "sampling": {},
            "frozen": common.file_hashes(), "recipe_code_sha256": common.recipe_code_hash(),
            "arms": {arm: {"added_chars": n} for arm, n in added.items()}}
    lines = [head] + [dict(row, case=name, arm=arm) for arm in added for name, row in _perfect_rows(arm).items()]
    out, summary = tmp_path / "r.jsonl", tmp_path / "s.json"
    out.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    assert score.main([str(out), "--json", str(summary)]) == 0
    assert json.loads(summary.read_text(encoding="utf-8"))["verdict"]["pick"] == pick


def test_summary_counts_and_seconds():
    rows = _perfect_rows("shape_b", spoil=[REQUEST_IDS[0]])
    for i, name in enumerate(REQUEST_IDS):
        rows[name]["secs"], rows[name]["cold"] = float(i + 1), i == 119
    got = score.summarize(SCORED, rows, common.parse_recipe)
    assert got["right"] == 119 and got["by_recipe"]["light_rig"] == "23/24" and got["by_wording"]["plain"] == "39/40"
    assert got["wordings_right_per_request"] == {"3/3": 39, "2/3": 1}
    assert got["seconds_to_act"] == {"n": 120, "median": 60.5, "p90": 108.0}
    assert got["seconds_to_act_warm"]["n"] == 119


# -- the freeze ---------------------------------------------------------------

def test_the_files_match_the_freeze():
    assert common.frozen_problems() == []


def test_a_changed_file_is_not_scored(tmp_path, monkeypatch):
    frozen = json.loads(common.FROZEN.read_text(encoding="utf-8"))
    frozen["files"]["cases_scored.jsonl"] = "0" * 64
    other = tmp_path / "FROZEN.json"
    other.write_text(json.dumps(frozen), encoding="utf-8")
    monkeypatch.setattr(common, "FROZEN", other)
    assert common.frozen_problems() == ["cases_scored.jsonl does not match FROZEN.json"]
    head = {"split": "scored", "frozen": common.file_hashes(), "recipe_code_sha256": common.recipe_code_hash()}
    with pytest.raises(SystemExit, match="Not scored"):
        score.refuse_changed(head)
    with pytest.raises(SystemExit, match="Not run"):
        run.main(["--base-url", "http://127.0.0.1:9/v1", "--model", "m", "--out", str(tmp_path / "r.jsonl")])
    assert freeze.main(["--reason", "test"]) == 0      # writes the temporary file
    assert common.frozen_problems() == []
    score.refuse_changed(head)
    with pytest.raises(SystemExit, match="recipe code changed"):
        score.refuse_changed(dict(head, recipe_code_sha256="old"))


def test_the_freeze_writes_on_python_3_9(tmp_path, monkeypatch):
    def write_text(self, data, encoding=None, errors=None):      # 3.9 has no newline=
        raise AssertionError("not reached by the freeze")
    monkeypatch.setattr(common, "FROZEN", tmp_path / "FROZEN.json")
    monkeypatch.setattr(Path, "write_text", write_text)
    assert freeze.main(["--reason", "test"]) == 0
    assert b"\r" not in common.FROZEN.read_bytes() and common.frozen_problems() == []


def test_line_endings_do_not_change_a_hash(tmp_path):
    (tmp_path / "a").write_bytes(b"one\ntwo\n")
    (tmp_path / "b").write_bytes(b"one\r\ntwo\r\n")
    assert common.sha(tmp_path / "a") == common.sha(tmp_path / "b")


@pytest.mark.parametrize("name", ["run.py", "choosing_wire.py"])
def test_the_runner_and_its_answers_are_fingerprinted(name, tmp_path, monkeypatch):
    for each in {*common.FROZEN_FILES, name}:
        (tmp_path / each).write_text("one", encoding="utf-8")
    monkeypatch.setattr(common, "HERE", tmp_path)
    before = common.file_hashes()              # what a result file's header holds
    (tmp_path / name).write_text("two", encoding="utf-8")
    assert common.file_hashes() != before


# -- the requests -------------------------------------------------------------

def test_every_request_builds_and_fits(capsys):
    assert run.main(["--dry-run"]) == 0
    said = capsys.readouterr().out
    assert "Built 540 requests" in said and "all fit the 16384-token window" in said
    assert run.main(["--estimate"]) == 0
    assert "minutes" in capsys.readouterr().out


def test_the_request_is_the_panels(builder):
    from synapse.panel.system_prompt_small import build_small_system_prompt
    from synapse.panel.worker_policy import COMPACT_WORKER_TOOLS
    talk = builder.conversation(CASES["sop_import-03-plain"], "baseline")
    body = talk.body()
    assert {t["function"]["name"] for t in body["tools"]} == (
        set(COMPACT_WORKER_TOOLS) - {"houdini_layout_network"} | {"synapse_place_light"}) and len(body["tools"]) == 17
    system, artist = body["messages"]
    assert system["content"].startswith(build_small_system_prompt())
    assert "Scene Context" not in system["content"]
    assert artist["content"] == (
        "Bring the SOP I have selected into this stage.\n\n[Scene when this was sent] Network: /stage; "
        "Selected: /obj/bowl_geo/OUT; Frame: 1; File: crate_v001.hip")
    assert body["stream"] is True and "temperature" not in body and "seed" not in body


def test_the_arms_differ_only_in_their_tools(builder):
    base, a, b = (builder.conversation(SCORED[0], arm).body() for arm in common.ARMS)
    assert base["messages"] == a["messages"] == b["messages"]
    # The two older tools that do part of a recipe's job point to the recipe.
    older = ["houdini_create_material", "synapse_light_by_role"]
    changed = lambda arm: [x["function"]["name"] for x, y in zip(arm, base["tools"]) if x != y]  # noqa: E731
    own = [t for t in b["tools"] if t["function"]["name"] != common.RECIPE_TOOL]
    assert len(own) == len(a["tools"]) == 17 and len(b["tools"]) == 18
    assert changed(own) == older and changed(a["tools"]) == [wire.BUILD_TOOL, *older]


def test_three_large_looks_still_fit(builder):
    for arm in common.ARMS:
        talk = builder.conversation(CASES["near-edit-01"], arm)
        for i, (name, args) in enumerate((("synapse_inspect_scene", {"max_depth": 5}),
                                          ("synapse_inspect_node", {"node": "/stage/key_light"}),
                                          ("synapse_knowledge_lookup", {"query": "karmarendersettings"}))):
            call = {"id": "c%d" % i, "name": name, "input": args}
            assert talk.kind(call) == "look"
            talk.answer([dict(call, type="tool_use")], [call])
        size = talk.size(talk.body())
        assert size["fits"], size


def test_what_counts_as_a_change(builder):
    talk = builder.conversation(SCORED[0], "shape_a")
    kind = lambda name, args, **more: talk.kind(dict(name=name, input=args, **more))  # noqa: E731
    assert kind("houdini_get_parm", {}) == kind("synapse_decide", {}) == "look"
    assert kind(wire.BUILD_TOOL, {"nodes": []}) == kind("houdini_delete_node", {}) == "scene"
    assert kind(wire.BUILD_TOOL, {"dry_run": True}) == "look"
    assert kind(wire.BUILD_TOOL, {"dry_run": True, "recipe": "camera"}) == "scene"
    assert kind(common.RECIPE_TOOL, {}) == "unknown"          # shape_a does not offer it
    assert kind(wire.BUILD_TOOL, {}, bad="bad_json") == "malformed"


def test_dry_run_is_a_preview_only_where_the_tool_has_it(builder):
    talk = builder.conversation(SCORED[0], "baseline")
    takes = {t["name"] for t in talk.tools if "dry_run" in t["input_schema"].get("properties", {})}
    assert wire.BUILD_TOOL in takes and "houdini_create_node" not in takes
    call = dict(name="houdini_create_node", input={"parent": "/obj", "type": "geo", "dry_run": True})
    assert talk.kind(call) == "scene"          # the live handler ignores the key and creates the node


def test_canned_looks():
    scene = common.load_scenes()["lit_stage"]
    tree, failed = wire.look(scene, "synapse_inspect_scene", {"root": "/stage"})
    assert not failed and tree["overview"]["node_count"] == 16
    detail, _ = wire.look(scene, "synapse_inspect_node", {"node": "/stage/merge1"})
    assert [i["path"] for i in detail["connections"]["inputs"]] == [
        "/stage/chair_import", "/stage/lamp_import", "/stage/table_import"]
    assert wire.look(scene, "houdini_get_parm", {"node": "/stage/cam_main", "parm": "focalLength"})[0]["value"] == 35.0
    assert wire.look(scene, "synapse_inspect_node", {"node": "/stage/none"})[1] is True
    assert wire.look(scene, "synapse_recall", {"query": "cam_main lens"})[0]["found"] is True
    assert wire.look(scene, "synapse_recall", {"query": "dome"})[0]["found"] is False


@pytest.mark.parametrize("asked", ["Lop", "lop", "LOPS", " solaris ", "obj", "", None, "nothing"])
def test_a_context_filter_reads_as_it_does_live(asked):
    from synapse.server.introspection import _wanted_category
    scene, wanted = common.load_scenes()["lit_stage"], _wanted_category(asked)
    tree, _ = wire.look(scene, "synapse_inspect_scene", {"context_filter": asked})
    everything, _ = wire.look(scene, "synapse_inspect_scene", {})
    counted = everything["overview"]["contexts"]
    assert tree["overview"]["contexts"] == {c: n for c, n in counted.items() if not wanted or c.casefold() == wanted}


def test_scene_nodes_are_wired_to_nodes_that_exist():
    for name, scene in common.load_scenes().items():
        paths = [n["path"] for n in scene["nodes"]]
        assert len(paths) == len(set(paths)), name
        for node in scene["nodes"]:
            assert set(node.get("inputs", ())) <= set(paths), node["path"]
        assert set(scene["context"]["selection"]) <= set(paths)


# -- the runner ---------------------------------------------------------------

class _Model(ThreadingHTTPServer):
    """Answers /v1/chat/completions with whatever ``reply(body)`` returns:
    ("text", words), ("call", name, raw arguments), ("status", code) or ("sleep", seconds)."""
    daemon_threads = True

    def __init__(self, reply, window=16384):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.reply, self.window, self.bodies = reply, window, []
        self.url = "http://127.0.0.1:%d/v1" % self.server_port
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):  # noqa: N802
        self._send(json.dumps({"default_generation_settings": {"n_ctx": self.server.window}}).encode())

    def _send(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.bodies.append(body)
        what, *rest = self.server.reply(body)
        if what == "status":
            return self._send(b'{"error": "busy"}', rest[0])
        if what == "drip":                 # an error body that arrives a byte at a time
            self.send_response(503)
            self.send_header("Content-Length", str(rest[0]))
            self.end_headers()
            try:
                for _ in range(rest[0]):
                    self.wfile.write(b"x")
                    time.sleep(0.1)
            except OSError:
                pass
            return None
        if what == "sleep":
            time.sleep(rest[0])
            return None
        if what == "text":
            delta, finish = {"content": rest[0]}, "stop"
        else:
            delta, finish = {"tool_calls": [{"index": 0, "id": "a1", "function": {
                "name": rest[0], "arguments": rest[1]}}]}, "tool_calls"
        chunks = [{"choices": [{"delta": delta}]}, {"choices": [{"delta": {}, "finish_reason": finish}]},
                  {"choices": [], "usage": {"prompt_tokens": 5000, "completion_tokens": 20}}]
        self._send(b"".join(b"data: %s\n\n" % json.dumps(c).encode() for c in chunks) + b"data: [DONE]\n\n")
        return None


@pytest.fixture()
def serve():
    servers = []

    def start(reply, **more):
        servers.append(_Model(reply, **more))
        return servers[-1]
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def _go(server, out, *more):
    return run.main(["--base-url", server.url, "--model", "tiny", "--out", str(out), "--split", "dev", *more])


def test_a_run_looks_then_acts_and_is_scored(serve, tmp_path, capsys):
    by_words = {c["wording"]: c for c in DEV}

    def reply(body):
        names = {t["function"]["name"] for t in body["tools"]}
        case = by_words[body["messages"][1]["content"].split("\n\n[Scene")[0]]
        if case["kind"] == "near_miss":
            return "text", "No change is needed."
        if common.RECIPE_TOOL not in names:
            return "call", "houdini_create_node", '{"parent": "/stage", "type": "camera"}'
        if body["messages"][-1]["role"] != "tool":
            return "call", "synapse_inspect_scene", "{}"
        return "call", common.RECIPE_TOOL, json.dumps({"recipe": case["recipe"], "values": _perfect_values(case)})
    server, out = serve(reply), tmp_path / "r.jsonl"
    assert _go(server, out) == 0
    head, *rows = common.read_jsonl(out)
    assert len(rows) == 90 and head["model"] == "tiny" and head["server"]["window"] == 16384
    assert head["sampling"] == {"max_tokens": 4096}
    assert all(size["prompt_chars"] > 17000 and size["fits"] for r in rows for size in r["sizes"])
    assert rows[0]["replies"][0]["usage"]["input_tokens"] == 5000
    # Every arm gets its turn before any arm gets a second one.
    order = [arm for arm, _ in itertools.groupby(r["arm"] for r in rows)]
    assert order == ["baseline", "shape_a", "shape_b", "shape_a", "shape_b", "baseline",
                     "shape_b", "baseline", "shape_a"]
    assert sum(r["cold"] for r in rows) == len(order)
    capsys.readouterr()
    assert score.main([str(out), "--json", str(tmp_path / "s.json"), "--misses"]) == 0
    said = capsys.readouterr().out
    assert "Verdict" not in said                    # the dev cases never decide
    arms = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))["arms"]
    assert arms["shape_b"]["right"] == 15 and arms["shape_a"]["right"] == arms["baseline"]["right"] == 0
    assert arms["shape_b"]["largest_prompt_tokens"] == 5000


def test_looking_forever_ends(serve, tmp_path):
    server, out = serve(lambda body: ("call", "synapse_inspect_scene", "{}")), tmp_path / "r.jsonl"
    assert _go(server, out, "--limit", "1", "--arms", "shape_b") == 0
    row = common.read_jsonl(out)[1]
    assert row["end"] == "only_looked" and len(row["replies"]) == run.LOOK_ROUNDS + 1


def test_broken_arguments_are_kept(serve, tmp_path):
    raw = '{"recipe": "camera", "values": {'
    server, out = serve(lambda body: ("call", common.RECIPE_TOOL, raw)), tmp_path / "r.jsonl"
    assert _go(server, out, "--limit", "1", "--arms", "shape_b") == 0
    row = common.read_jsonl(out)[1]
    assert row["end"] == "malformed" and row["replies"][0]["calls"][0]["raw"] == raw


def test_a_timeout_is_recorded_and_the_run_goes_on(serve, tmp_path):
    seen = []

    def reply(_body):
        seen.append(1)
        return ("sleep", 2.0) if len(seen) == 1 else ("text", "ok")
    server, out = serve(reply), tmp_path / "r.jsonl"
    started = time.monotonic()
    assert _go(server, out, "--limit", "2", "--arms", "shape_b", "--timeout", "0.5") == 0
    assert time.monotonic() - started < 8
    assert [r["end"] for r in common.read_jsonl(out)[1:]] == ["timeout", "text"]


def test_the_deadline_cuts_a_reply_that_keeps_arriving(serve, tmp_path):
    server, out = serve(lambda _body: ("drip", 60)), tmp_path / "r.jsonl"      # six seconds of body
    started = time.monotonic()
    assert _go(server, out, "--limit", "1", "--arms", "shape_b", "--timeout", "0.5") == 0
    assert time.monotonic() - started < 4
    assert common.read_jsonl(out)[1]["end"] == "timeout"


def test_a_stopped_run_carries_on(serve, tmp_path, capsys):
    broken = {"on": True}
    server = serve(lambda body: ("status", 503) if broken["on"] else ("text", "ok"))
    out = tmp_path / "r.jsonl"
    more = ("--limit", "4", "--arms", "shape_a,shape_b")
    assert _go(server, out, *more) == 3                         # three errors in a row
    assert len(server.bodies) == 3
    broken["on"] = False
    with out.open("a", encoding="utf-8") as handle:
        handle.write('{"arm": "shape_a", "ca')                  # stopped in the middle of a line
    assert _go(server, out, *more) == 0
    assert len(server.bodies) == 3 + 8                          # the errors were asked again
    assert _go(server, out, *more) == 0
    assert len(server.bodies) == 11                             # nothing was asked twice
    _head, rows = score.load(out)
    assert all(row["end"] == "text" for arm in score.SHAPES for row in rows[arm].values())
    with pytest.raises(SystemExit, match="different settings"):
        _go(server, out, "--limit", "4", "--arms", "shape_a")
    capsys.readouterr()
    assert run.main(["--estimate", "--split", "dev", "--limit", "4", "--arms", "shape_a,shape_b",
                     "--out", str(out)]) == 0
    assert "8 of 8 done" in capsys.readouterr().out


def test_a_small_window_is_refused(serve, tmp_path):
    server = serve(lambda body: ("text", "ok"), window=8192)
    with pytest.raises(SystemExit, match="8192-token window"):
        _go(server, tmp_path / "r.jsonl")
    assert server.bodies == []


@pytest.mark.parametrize("args, said", [
    ([], "needs --base-url"),
    (["--model", "m", "--out", "x.jsonl"], "needs --base-url"),
    (["--base-url", "http://127.0.0.1:9/v1", "--out", "x.jsonl"], "needs --base-url, --model"),
    (["--base-url", "https://example.com/v1", "--model", "m", "--out", "x.jsonl"], "not this PC"),
    (["--base-url", "http://192.168.1.5:8080/v1", "--model", "m", "--out", "x.jsonl"], "not this PC"),
])
def test_nothing_is_sent_to_a_server_nobody_named(args, said, capsys):
    with pytest.raises(SystemExit):
        run.main(args)
    assert said in capsys.readouterr().err


def test_the_harness_never_imports_hou():
    for path in HERE.glob("*.py"):
        assert not re.search(r"^\s*(import|from) hou\b", path.read_text(encoding="utf-8"), re.M), path.name
