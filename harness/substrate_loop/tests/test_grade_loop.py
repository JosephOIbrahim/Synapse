"""grade_loop: the side grading of probe_loop's tasks (2026-12-07).

Each route Fable's review named as a way to score well while doing less is
shown to be caught: answering in text, setting fewer parms, a builder that
drops `parms`, a renamed type argument, a call outside the allowlist or the
schema, a read question that changes the scene. A fake tree stands in for the
synapse one; the last tests run the real tree's guards in a subprocess.
"""
import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

PROBES = Path(__file__).resolve().parents[1] / "probes"
sys.path.insert(0, str(PROBES))
import grade_loop as gl  # noqa: E402
import probe_loop as pl  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SEAT = json.loads((PROBES / "seat_tasks.json").read_text(encoding="utf-8"))
PARMS = json.loads((PROBES / "lop_parms_h22.0.400.json").read_text(encoding="utf-8"))["types"]

OBJ = {"type": "object"}
SCHEMAS = {
    "houdini_create_node": {"type": "object", "properties": {"parent": {"type": "string"}, "type": {"type": "string"},
                                                             "name": {"type": "string"}},
                            "required": ["parent", "type"]},
    "houdini_set_parm": {"type": "object", "properties": {"node": {"type": "string"}, "parm": {"type": "string"},
                                                          "value": {}, "parms": {"type": "object"}},
                         "required": ["node"]},
    "houdini_connect_nodes": {"type": "object", "properties": {"source": {"type": "string"},
                                                               "target": {"type": "string"}},
                              "required": ["source", "target"]},
}
for _n in ("houdini_get_parm", "synapse_inspect_scene", "synapse_inspect_node", "houdini_layout_network",
           "houdini_network_explain", "synapse_recall"):
    SCHEMAS[_n] = OBJ


def keep(*keys):
    return lambda a: {k: a[k] for k in keys if k in a}


def tree(builders=None):
    b = {n: (lambda a: a) for n in SCHEMAS}
    b["houdini_set_parm"] = keep("node", "parm", "value", "parms")
    b.update(builders or {})
    return gl.Tree(SEAT["seat_allow"], SCHEMAS, b, {k: set(v) for k, v in PARMS.items()},
                   usd_aliases={"intensity": "xn__inputsintensity_i0a"},
                   validate=lambda i, s: jsonschema.validate(i, s))


def created(*pairs):
    return [{"path": p, "type": t} for p, t in pairs]


def c(name, **inp):
    return {"name": name, "input": inp, "result": {}}


def check(i):
    return SEAT["tasks"][i]["check"]


KEY = created(("/stage/light1", "light::2.0"), ("/stage/light2", "light::2.0"), ("/stage/light3", "light::2.0"))
LIGHT_CALLS = [c("houdini_create_node", parent="/stage", type="light") for _ in range(3)]


def test_every_task_has_a_check():
    assert all(t.get("check") for t in SEAT["tasks"])
    assert pl.CHECKS == [t["check"] for t in SEAT["tasks"]]


def test_answering_in_text_is_not_a_correct_build():
    g = gl.grade(check(6), [], [], [], tree())
    assert not g["correct"] and any("camera" in p for p in g["problems"])


def test_a_multi_build_that_lands_is_correct():
    calls = [c("houdini_create_node", parent="/stage", type=t) for t in ("camera", "domelight", "sphere")]
    after = created(("/stage/camera1", "camera"), ("/stage/domelight1", "domelight::3.0"), ("/stage/sphere1", "sphere"))
    assert gl.grade(check(6), calls, [], after, tree())["correct"]


def test_three_lights_with_no_parms_set_is_not_a_light_rig():
    g = gl.grade(check(7), LIGHT_CALLS, [], KEY, tree())
    assert not g["correct"] and any("no parm set" in p for p in g["problems"])


def test_the_one_parms_call_form_counts_every_parm_it_sets():
    sets = [c("houdini_set_parm", node=p, parms={"xn__inputsintensity_i0a": 1.0, "xn__inputsexposure_vya": 0.5})
            for p in ("/stage/light1", "/stage/light2", "/stage/light3")]
    g = gl.grade(check(7), LIGHT_CALLS + sets, [], KEY, tree())
    assert g["correct"] and g["set_pairs"] == 6


def test_a_builder_that_drops_parms_makes_the_call_count_for_nothing():
    sets = [c("houdini_set_parm", node=p, parms={"xn__inputsintensity_i0a": 1.0})
            for p in ("/stage/light1", "/stage/light2", "/stage/light3")]
    g = gl.grade(check(7), LIGHT_CALLS + sets, [], KEY,
                 tree({"houdini_set_parm": keep("node", "parm", "value")}))
    assert not g["correct"] and any("without a parm" in p for p in g["problems"])


def test_a_renamed_type_argument_is_not_a_create():
    t = tree()
    t.schemas = {**t.schemas, "houdini_create_node": {"type": "object", "properties": {"t": {"type": "string"}}}}
    g = gl.grade(check(0), [c("houdini_create_node", t="camera")], [], created(("/stage/camera1", "camera")), t)
    assert not g["correct"] and any("without a type" in p for p in g["problems"])


def test_a_call_outside_the_allowlist_or_the_schema_is_wrong():
    after = created(("/stage/camera1", "camera"))
    good = c("houdini_create_node", parent="/stage", type="camera")
    g1 = gl.grade(check(0), [good, c("houdini_execute_python", code="x")], [], after, tree())
    g2 = gl.grade(check(0), [good, c("houdini_create_node", type="camera")], [], after, tree())
    assert not g1["correct"] and "allowlist" in g1["problems"][0]
    assert not g2["correct"] and "schema" in g2["problems"][0]


def test_a_read_question_must_read_and_must_not_write():
    scene = created(*[(n["path"], n["type"]) for n in SEAT["scene"]])
    assert gl.grade(check(16), [c("synapse_inspect_scene")], scene, scene, tree())["correct"]
    assert not gl.grade(check(16), [], scene, scene, tree())["correct"]
    wrote = [c("synapse_inspect_scene"), c("houdini_set_parm", node="/stage/sphere1", parm="ty", value=1)]
    assert not gl.grade(check(16), wrote, scene, scene, tree())["correct"]


@pytest.mark.parametrize("args, ok", [
    ({"parm": "ty", "value": 2}, True),
    ({"parm": "t", "value": [0, 2, 0]}, True),
    ({"parms": {"ty": 2}}, True),
    ({"parm": "ty", "value": 3}, False),
    ({"parm": "tx", "value": 2}, False),
])
def test_an_edit_must_set_the_right_parm_to_the_right_value(args, ok):
    scene = created(*[(n["path"], n["type"]) for n in SEAT["scene"]])
    g = gl.grade(check(13), [c("houdini_set_parm", node="/stage/sphere1", **args)], scene, scene, tree())
    assert g["correct"] is ok


def test_a_set_on_a_node_that_does_not_exist_is_wrong_and_unknown_parms_are_counted():
    scene = created(*[(n["path"], n["type"]) for n in SEAT["scene"]])
    g = gl.grade(check(12), [c("houdini_set_parm", node="/stage/domelight9", parm="intensity", value=2)],
                 scene, scene, tree())
    assert not g["correct"]
    g2 = gl.grade(check(12), [c("houdini_set_parm", node="/stage/domelight1", parm="intensity", value=2),
                              c("houdini_set_parm", node="/stage/domelight1", parm="brightness", value=2)],
                  scene, scene, tree())
    assert g2["correct"] and g2["bad_parms"] == 1, "the alias resolves; the made-up name is counted"


def test_a_merge_build_needs_both_connections():
    after = created(("/stage/cube1", "cube"), ("/stage/distantlight1", "distantlight::2.0"), ("/stage/merge1", "merge"))
    calls = [c("houdini_create_node", parent="/stage", type=t) for t in ("cube", "distantlight", "merge")]
    one = calls + [c("houdini_connect_nodes", source="/stage/cube1", target="/stage/merge1")]
    both = one + [c("houdini_connect_nodes", source="/stage/distantlight1", target="/stage/merge1")]
    assert not gl.grade(check(8), one, [], after, tree())["correct"]
    assert gl.grade(check(8), both, [], after, tree())["correct"]


# ---------------------------------------------------------------- the probe around it

class Scripted:
    def __init__(self, *turns):
        self.turns = list(turns)
        self.sent = []
        self.last_usage = {}

    def stream(self, *, messages, tools, system, api_key, emit_token, should_abort):
        self.sent.append(messages)
        return self.turns.pop(0) if self.turns else ("end_turn", [])


def test_the_probe_grades_on_the_side_and_never_changes_a_reply():
    turns = [("tool_use", [{"type": "tool_use", "id": "a", "name": "houdini_create_node",
                            "input": {"parent": "/stage", "type": "camera"}}]), ("end_turn", [])]
    plain, graded = Scripted(*turns), Scripted(*turns)
    r1 = pl.run_task(plain, "s", [], pl.TASKS[0], False, ".", None)
    r2 = pl.run_task(graded, "s", [], pl.TASKS[0], False, ".", None, check=pl.CHECKS[0], tree=tree())
    assert plain.sent == graded.sent, "grading must not change what the model is fed"
    assert "correct" not in r1 and r2["correct"] is True


def test_the_canned_replies_are_probe2s():
    """Pinned: the replies the model sees. A change here breaks parity with probe2."""
    canned = pl.Canned(False, pl.SCENE, ".")

    def ask(name, args):  # the probe sends each reply as JSON at once; snapshot it the same way
        r, n = canned(name, args)
        return json.loads(json.dumps(r)), n
    got = [ask("synapse_inspect_scene", {}), ask("houdini_get_parm", {"node": "/stage/camera1"}),
           ask("houdini_set_parm", {"node": "/stage/camera1", "parm": "focalLength", "value": 50}),
           ask("houdini_create_node", {"parent": "/stage", "type": "camera"}),
           ask("houdini_create_node", {"parent": "/stage", "type": "nosuchtype"})]
    assert got[0] == ({"status": "ok", "context": "/stage", "nodes": pl.SCENE, "note": ""}, 0)
    assert got[1] == ({"status": "ok", "value": 1.0}, 0)
    assert got[2] == ({"status": "ok"}, 0)
    assert got[3] == ({"status": "ok", "created": ["/stage/camera2"]}, 0)
    assert got[4][1] == 1 and got[4][0]["status"] == "error" and "nosuchtype" in got[4][0]["error"]


def _selfcheck(repo):
    p = subprocess.run([sys.executable, "-B", str(PROBES / "probe_loop.py"), "-", "check", "--repo", str(repo),
                        "--selfcheck"], capture_output=True, text=True, timeout=300)
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("{")][-1]
    return p.returncode, json.loads(line)


def test_the_guards_pass_on_this_tree():
    code, out = _selfcheck(ROOT)
    assert code == 0 and out["selfcheck"] == "ok", out["problems"]
    assert sorted(out["tools"]) == sorted(SEAT["seat_allow"])


def test_a_completed_task_that_did_less_is_not_correct():
    row = pl.run_task(Scripted(("end_turn", [{"type": "text", "text": "Done."}])), "s", [], pl.TASKS[6],
                      False, ".", None, check=pl.CHECKS[6], tree=tree())
    assert row["completed"] and row["correct"] is False and row["problems"]


def test_the_guards_catch_a_changed_tool_set():
    code = (
        "import os, sys, json\n"
        "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, os.path.join(sys.argv[2], 'python'))\n"
        "import probe_loop as pl\n"
        "os.environ['SYNAPSE_WORKER_TOOL_ALLOWLIST'] = pl.SEAT_ALLOW\n"
        "from synapse.panel.tool_bridge import get_anthropic_tools_for_worker\n"
        "tools = [t for t in get_anthropic_tools_for_worker() if t['name'] != 'houdini_set_parm']\n"
        "print(json.dumps(pl.tree_spec(pl.SEAT['seat_allow'], tools)[1]))\n")
    p = subprocess.run([sys.executable, "-B", "-c", code, str(PROBES), str(ROOT)],
                       capture_output=True, text=True, timeout=300)
    problems = json.loads(p.stdout.strip().splitlines()[-1])
    assert any("the worker is offered" in x for x in problems)


def test_one_create_call_that_makes_several_nodes_is_wrong():
    nested = c("houdini_create_node", parent="/stage", type="camera")
    nested["result"] = {"status": "ok", "created": ["/stage/camera1", "/stage/domelight1"]}
    g = gl.grade(check(0), [nested], [], created(("/stage/camera1", "camera"), ("/stage/domelight1", "domelight")),
                 tree())
    assert not g["correct"] and "made 2 nodes" in g["problems"][0]


def test_a_set_call_that_creates_nodes_is_wrong():
    scene = created(*[(n["path"], n["type"]) for n in SEAT["scene"]])
    odd = c("houdini_set_parm", node="/stage/sphere1", parm="ty", value=2)
    odd["result"] = {"status": "ok", "created": ["/stage/cube1"]}
    assert not gl.grade(check(13), [odd], scene, scene + created(("/stage/cube1", "cube")), tree())["correct"]


BASE_SCHEMAS = json.loads((PROBES / "seat_schemas.json").read_text(encoding="utf-8"))["schemas"]


def _drift(**changes):
    s = json.loads(json.dumps(BASE_SCHEMAS))
    for name, fn in changes.items():
        fn(s[name])
    return pl.schema_drift(s)


def test_the_base_schemas_have_no_drift_and_descriptions_may_change():
    assert pl.schema_drift(BASE_SCHEMAS) == []
    assert _drift(houdini_set_parm=lambda s: s["properties"]["node"].update(description="n")) == []


def test_the_one_allowed_change_is_an_optional_parms_object():
    def add(s):
        s["properties"]["parms"] = {"type": "object"}
        s["required"] = ["node"]
    assert _drift(houdini_set_parm=add) == []


@pytest.mark.parametrize("name, change", [
    ("houdini_create_node", lambda s: s["properties"].update(nodes={"type": "array"})),   # a nested multi-create
    ("houdini_create_node", lambda s: s["properties"].pop("type")),                        # a renamed type argument
    ("houdini_set_parm", lambda s: s["properties"].update(parms={"type": "string"})),
    ("houdini_set_parm", lambda s: s.update(required=[])),
    ("houdini_set_parm", lambda s: s.update(additionalProperties=True)),
    ("houdini_connect_nodes", lambda s: s.update(required=["source"])),
])
def test_any_other_schema_change_fails_the_guard(name, change):
    assert _drift(**{name: change})


def test_the_guards_read_the_trees_schemas():
    code = (
        "import os, sys, json\n"
        "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, os.path.join(sys.argv[2], 'python'))\n"
        "import probe_loop as pl\n"
        "os.environ['SYNAPSE_WORKER_TOOL_ALLOWLIST'] = pl.SEAT_ALLOW\n"
        "from synapse.panel.tool_bridge import get_anthropic_tools_for_worker\n"
        "from synapse.mcp._tool_registry import TOOL_DEFS\n"
        "next(e for e in TOOL_DEFS if e[0] == 'houdini_create_node')[4]['properties']['nodes'] = {'type': 'array'}\n"
        "print(json.dumps(pl.tree_spec(pl.SEAT['seat_allow'], get_anthropic_tools_for_worker())[1]))\n")
    p = subprocess.run([sys.executable, "-B", "-c", code, str(PROBES), str(ROOT)],
                       capture_output=True, text=True, timeout=300)
    problems = json.loads(p.stdout.strip().splitlines()[-1])
    assert any("houdini_create_node schema differs" in x for x in problems)
