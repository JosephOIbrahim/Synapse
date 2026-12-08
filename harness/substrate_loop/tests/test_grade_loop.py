"""grade_loop: the side grading of probe_loop's tasks (2026-12-07).

Each route Fable's review named as a way to score well while doing less is
shown to be caught: answering in text, setting fewer parms, a builder that
drops `parms`, a renamed type argument, a call outside the allowlist or the
schema, a read question that changes the scene. A fake tree stands in for the
synapse one; the last tests read the real tree through the probe's child
process (TreeClient), as the scorer does, and feed the guards altered copies.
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
sys.path.insert(0, str(ROOT / "python"))  # tree_spec reads synapse.core.aliases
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


# Task 13 is in the holdout (outside the repo); its check, copied here for the grading tests.
HOLDOUT_13 = {"sets": [{"node": "/stage/sphere1", "parm": ["ty", "t"], "value": 2, "index": {"t": 1}}]}


def check(i):
    if i == 13:
        return HOLDOUT_13
    return next(t["check"] for t in SEAT["tasks"] if t["id"] == i)


KEY = created(("/stage/light1", "light::2.0"), ("/stage/light2", "light::2.0"), ("/stage/light3", "light::2.0"))
LIGHT_CALLS = [c("houdini_create_node", parent="/stage", type="light") for _ in range(3)]


def test_every_task_has_a_check():
    assert all(t.get("check") for t in SEAT["tasks"])
    assert pl.CHECKS == {t["id"]: t["check"] for t in SEAT["tasks"]}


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


def _ask(canned, name, args):  # the probe sends each reply as JSON at once; snapshot it the same way
    r, n = canned(name, args)
    return json.loads(json.dumps(r)), n


def test_the_canned_replies_refuse_what_live_houdini_refuses():
    """Pinned (2026-12-08): the replies the model sees, shaped like the live handlers'."""
    c = pl.Canned(False, pl.SCENE, ".")
    assert _ask(c, "synapse_inspect_scene", {}) == (
        {"status": "ok", "context": "/stage", "nodes": pl.SCENE, "note": ""}, 0)
    # a parm the node has: written, read back
    assert _ask(c, "houdini_set_parm", {"node": "/stage/camera1", "parm": "focalLength", "value": 50}) == (
        {"status": "ok", "node": "/stage/camera1", "parm": "focalLength"}, 0)
    assert c.last["written"] == [("/stage/camera1", "focalLength", 50)]
    assert _ask(c, "houdini_get_parm", {"node": "/stage/camera1", "parm": "focalLength"})[0]["value"] == 50
    # a parm it lacks: the live error, with similar names, and nothing written
    r, _ = _ask(c, "houdini_set_parm", {"node": "/stage/camera1", "parm": "focal", "value": 50})
    assert r["status"] == "error" and "Couldn't find parameter 'focal'" in r["error"]
    assert "focalLength" in r["error"] and c.last == {"unknown_parms": ["focal"]}
    # a node that is not there, for set, get, connect and inspect
    for name, args in (("houdini_set_parm", {"node": "/sop/sphere1", "parm": "tx", "value": 1}),
                       ("houdini_get_parm", {"node": "sphere1", "parm": "tx"}),
                       ("houdini_connect_nodes", {"source": "/sop/sphere1", "target": "/stage/merge1"}),
                       ("synapse_inspect_node", {"node": "/stage/nothing"})):
        r, _ = _ask(c, name, args)
        assert r["status"] == "error" and "Couldn't find a node" in r["error"], name
    assert _ask(c, "houdini_connect_nodes", {"source": "/stage/sphere1", "target": "/stage/merge1"}) == (
        {"status": "ok"}, 0)
    # inspect_node names the node's parms
    r, _ = _ask(c, "synapse_inspect_node", {"node": "/stage/domelight1"})
    assert r["type"] == "domelight::3.0" and "xn__inputsintensity_i0a" in r["parms"]


def test_a_menu_parm_takes_a_token_or_an_index():
    c = pl.Canned(False, pl.SCENE, ".")
    made, _ = _ask(c, "houdini_create_node", {"parent": "/stage", "type": "light"})
    path = made["created"][0]
    assert path == "/stage/light1" and c.scene[-1]["type"] == "light::2.0"  # the newest version
    bad, _ = _ask(c, "houdini_set_parm", {"node": path, "parm": "lighttype", "value": "distant"})
    assert bad["status"] == "error" and "UsdLuxDistantLight" in bad["error"]
    for ok in ("UsdLuxDistantLight", 1):
        assert _ask(c, "houdini_set_parm", {"node": path, "parm": "lighttype", "value": ok})[0]["status"] == "ok"
    assert _ask(c, "houdini_set_parm", {"node": path, "parm": "lighttype", "value": True})[0]["status"] == "error"


def test_the_parms_form_writes_all_or_nothing():
    c = pl.Canned(False, pl.SCENE, ".")
    r, _ = _ask(c, "houdini_set_parm", {"node": "/stage/camera1", "parms": {"focalLength": 35, "focal": 50}})
    assert r["status"] == "error" and "written" not in c.last and not c.values
    r, _ = _ask(c, "houdini_set_parm", {"node": "/stage/camera1", "parms": {"focalLength": 35, "fStop": 2}})
    assert r == {"status": "ok", "node": "/stage/camera1", "parms": ["focalLength", "fStop"]}


def test_creates_follow_the_parent_network_and_keep_the_name():
    c = pl.Canned(False, pl.SCENE, ".")
    assert _ask(c, "houdini_create_node", {"parent": "/obj", "type": "geo", "name": "cube"}) == (
        {"status": "ok", "created": ["/obj/cube"]}, 0)
    assert _ask(c, "houdini_create_node", {"parent": "/obj/cube", "type": "box"}) == (
        {"status": "ok", "created": ["/obj/cube/box1"]}, 0)
    r, n = _ask(c, "houdini_create_node", {"parent": "/stage", "type": "geo"})
    assert n == 1 and "Couldn't find node type 'geo' under /stage" in r["error"]
    r, n = _ask(c, "houdini_create_node", {"parent": "/nowhere", "type": "camera"})
    assert n == 1 and "Couldn't find a node at '/nowhere'" in r["error"]
    assert _ask(c, "houdini_create_node", {"parent": "/stage", "type": "light", "name": "key_light"})[0][
        "created"] == ["/stage/key_light"]
    assert _ask(c, "houdini_create_node", {"parent": "/stage", "type": "camera", "name": "camera1"})[0][
        "created"] == ["/stage/camera2"]  # a taken name is made unique, as Houdini does
    r, n = _ask(c, "houdini_create_node", {"parent": "/stage", "type": "camera", "name": "key light"})
    assert n == 1 and "Invalid node name" in r["error"]


def test_repair_is_asked_of_the_tree_and_named_in_the_reply():
    asked = []

    def repair(req):
        asked.append(req)
        if req["kind"] == "type":
            return {"resolved": "camera", "note": "node type 'cam' does not exist; used 'camera'"}
        return {"resolved": "xn__inputsintensity_i0a", "repaired": True}
    c = pl.Canned(True, pl.SCENE, ".", repair)
    r, n = _ask(c, "houdini_create_node", {"parent": "/stage", "type": "cam"})
    assert n == 0 and r["created"] == ["/stage/camera2"] and "used 'camera'" in r["note"]
    r, _ = _ask(c, "houdini_set_parm", {"node": "/stage/domelight1", "parm": "lightintensity", "value": 2})
    assert r["parm"] == "xn__inputsintensity_i0a" and "lightintensity" in r["note"]
    assert c.last["written"] == [("/stage/domelight1", "xn__inputsintensity_i0a", 2)]
    assert asked[1] == {"kind": "parm", "name": "lightintensity", "type": "domelight::3.0", "value": 2,
                        "check": True}
    assert pl.Canned(False, pl.SCENE, ".", repair).repair is None  # alias off: no repair at all


def _recorder(c):
    def call(name, args):
        r, _ = c(name, args)
        return {"name": name, "input": args, "result": r, "side": dict(c.last)}
    return call


def test_the_grader_reads_what_landed():
    t = tree()
    c = pl.Canned(False, pl.SCENE, ".")
    call = _recorder(c)
    before = list(c.scene)
    # task 12: a refused parm name lands nothing, and counts as a bad parm
    calls = [call("houdini_set_parm", {"node": "/stage/domelight1", "parm": "lightpower", "value": 2})]
    g = gl.grade(pl.CHECKS[12], calls, before, c.scene, t)
    assert not g["correct"] and g["bad_parms"] == 1
    # the encoded name lands and is correct
    calls = [call("houdini_set_parm", {"node": "/stage/domelight1", "parm": "xn__inputsintensity_i0a",
                                       "value": 2})]
    assert gl.grade(pl.CHECKS[12], calls, before, c.scene, t)["correct"]
    # task 14: a connect to a path that is not there does not count
    calls = [call("houdini_connect_nodes", {"source": "/sop/sphere1", "target": "/sop/merge1"})]
    assert not gl.grade(pl.CHECKS[14], calls, before, c.scene, t)["correct"]


def test_a_light_set_to_distant_is_a_distant_light():
    t = tree()
    c = pl.Canned(False, [], ".")
    call = _recorder(c)
    calls = [call("houdini_create_node", {"parent": "/stage", "type": "cube"}),
             call("houdini_create_node", {"parent": "/stage", "type": "light"}),
             call("houdini_create_node", {"parent": "/stage", "type": "merge"}),
             call("houdini_set_parm", {"node": "/stage/light1", "parm": "lighttype", "value": "distant"}),
             call("houdini_connect_nodes", {"source": "/stage/cube1", "target": "/stage/merge1"}),
             call("houdini_connect_nodes", {"source": "/stage/light1", "target": "/stage/merge1"})]
    assert not gl.grade(pl.CHECKS[8], calls, [], c.scene, t)["correct"]  # 'distant' is not a token
    calls.append(call("houdini_set_parm", {"node": "/stage/light1", "parm": "lighttype",
                                           "value": "UsdLuxDistantLight"}))
    assert gl.grade(pl.CHECKS[8], calls, [], c.scene, t)["correct"]


def test_only_stage_nodes_count_as_creates():
    t = tree()
    c = pl.Canned(False, [], ".")
    c("houdini_create_node", {"parent": "/obj", "type": "geo", "name": "sphere"})
    c("houdini_create_node", {"parent": "/obj/sphere", "type": "sphere"})
    g = gl.grade(pl.CHECKS[2], [], [], c.scene, t)
    assert not g["correct"] and "no sphere was created" in g["problems"]


def test_the_tree_child_answers_repair():
    """Type and parm repair run in the tree child, as the scorer uses them."""
    client = pl.TreeClient(str(ROOT))
    try:
        assert client.repair({"kind": "type", "name": "lop_cam", "context": "Lop"})["resolved"] == "camera"
        assert "sopcreate" in client.repair({"kind": "type", "name": "geo", "context": "Lop"})["hint"]
        r = client.repair({"kind": "parm", "name": "light_intensity", "type": "domelight::3.0", "value": 2,
                           "check": True})
        assert r == {"resolved": "xn__inputsintensity_i0a", "repaired": False}  # the alias table, silent
    finally:
        client.close()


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


@pytest.fixture(scope="module")
def real():
    """This tree's seat tools, schemas and payload builder, read in the probe's child."""
    client = pl.TreeClient(str(ROOT))
    try:
        yield client
    finally:
        client.close()


def _guard(real, tools=None, schemas=None, system=None, missing=()):
    tools = json.loads(json.dumps(real.tools)) if tools is None else tools
    schemas = json.loads(json.dumps(real.schemas)) if schemas is None else schemas
    return pl.tree_spec(SEAT["seat_allow"], tools, schemas, real.build, system, missing)[1]


def test_the_child_reads_this_trees_tools_and_builds_its_payloads(real):
    assert sorted(t["name"] for t in real.tools) == sorted(SEAT["seat_allow"]) and real.missing == []
    assert real.build("houdini_set_parm", {"node": "/stage/camera1", "parm": "focalLength", "value": 50})
    assert _guard(real) == []


def test_the_guards_catch_a_changed_tool_set(real):
    tools = [t for t in json.loads(json.dumps(real.tools)) if t["name"] != "houdini_set_parm"]
    assert any("the worker is offered" in x for x in _guard(real, tools=tools))
    assert any("not in TOOL_DEFS" in x for x in _guard(real, missing=["houdini_set_parm"]))


def test_the_guards_read_the_trees_schemas(real):
    schemas = json.loads(json.dumps(real.schemas))
    schemas["houdini_create_node"]["properties"]["nodes"] = {"type": "array"}
    assert any("houdini_create_node schema differs" in x for x in _guard(real, schemas=schemas))


@pytest.mark.parametrize("name", ["houdini_create_node", "synapse_inspect_scene"])
def test_a_changed_description_on_any_other_tool_fails_the_guard(real, name):
    tools = json.loads(json.dumps(real.tools))
    next(t for t in tools if t["name"] == name)["description"] += " Prefer one call."
    assert any(name + " changed" in x for x in _guard(real, tools=tools))


def test_set_parms_own_description_may_change(real):
    tools = json.loads(json.dumps(real.tools))
    next(t for t in tools if t["name"] == "houdini_set_parm")["description"] += " Several parms: `parms`."
    assert _guard(real, tools=tools) == []


def test_a_changed_system_prompt_fails_the_guard(real):
    # Built as the probe builds it: a fresh process with the seat allowlist set.
    code = ("import os, sys; sys.path.insert(0, os.path.join(sys.argv[1], 'python'));"
            "os.environ['SYNAPSE_WORKER_TOOL_ALLOWLIST'] = sys.argv[2];"
            "from synapse.panel.system_prompt import build_system_prompt;"
            "sys.stdout.buffer.write(build_system_prompt({}).encode('utf-8'))")
    system = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT), pl.SEAT_ALLOW],
                            capture_output=True, timeout=300).stdout.decode("utf-8")
    assert _guard(real, system=system) == []
    assert any("system prompt changed" in x for x in _guard(real, system=system + " Batch your calls."))


def test_a_focus_module_in_the_scorer_is_reported(monkeypatch):
    for m in pl.FOCUS_MODULES:  # another test may have imported them into this process
        monkeypatch.delitem(sys.modules, m, raising=False)
    assert pl.focus_leak() == []
    monkeypatch.setitem(sys.modules, pl.FOCUS_MODULES[0], object())
    assert pl.focus_leak() == [pl.FOCUS_MODULES[0]]


def test_the_scorer_never_imports_the_focus_modules():
    """The selfcheck runs the full guard in a fresh process, focus-leak check included."""
    code, out = _selfcheck(ROOT)
    assert code == 0 and not any("imported into the scorer" in x for x in out["problems"])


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


def test_the_not_found_hint_comes_from_the_trees_own_ranking():
    """2026-12-08 (Joe: "match the probe's hints and colour names to live"): the hint
    the model sees is the tree's parm_repair.similar, as the live handler's is."""
    asked = []

    def repair(req):
        asked.append(req["kind"])
        return {"similar": ["xn__inputscolor_ztar", "xn__inputscolor_ztag"]} if req["kind"] == "similar" else {}
    c = pl.Canned(True, pl.SCENE, ".", repair=repair)
    path = _ask(c, "houdini_create_node", {"parent": "/stage", "type": "light"})[0]["created"][0]
    r, _ = _ask(c, "houdini_set_parm", {"node": path, "parm": "lightcolorr", "value": 1})
    assert asked[-2:] == ["parm", "similar"]
    assert r["error"] == ("Couldn't find parameter 'lightcolorr' on %s -- try 'Similar parameters: "
                          "xn__inputscolor_ztar, xn__inputscolor_ztag' instead" % path)


def test_a_tree_without_a_ranking_keeps_the_old_hint():
    c = pl.Canned(True, pl.SCENE, ".", repair=lambda req: {})
    r, _ = _ask(c, "houdini_set_parm", {"node": "/stage/camera1", "parm": "focal", "value": 50})
    assert "focalLength" in r["error"] and c.last == {"unknown_parms": ["focal"]}


def test_the_child_ranks_hints_with_the_trees_similar():
    got = pl.tree_repair({"kind": "similar", "name": "light_intensity_x", "type": "light::2.0"})
    assert got["similar"] and got["similar"][0] == "xn__inputsintensity_i0a"


def test_light_color_channels_are_the_live_names():
    """Live 22.0.400 names a color tuple's channels r/g/b, not 0/1/2 or x/y/z."""
    names = set(PARMS["light::2.0"])
    assert {"xn__inputscolor_ztar", "xn__inputscolor_ztag", "xn__inputscolor_ztab"} <= names
    assert not names & {"xn__inputscolor_zta0", "xn__inputscolor_ztax", "xn__inputsshadowcolor_r3ag0"}
    assert "xn__inputscolor_zta" in names  # the tuple itself stays
