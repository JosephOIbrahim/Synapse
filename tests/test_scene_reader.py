"""The scene reader against a stand-in /stage and a real composed USD stage.

The acceptance limit for receipts lives here: on 10 deliberately broken builds,
the rendered text names the break.
"""
import copy
import types

import pytest

pytest.importorskip("pxr")

from scene_recipe_stand_in import OperationFailed, scene  # noqa: E402
from synapse.scene_recipes import reader, receipt  # noqa: E402
from synapse.scene_recipes.contract import MET, NOT_MET, UNKNOWN, BuildPlan, Check  # noqa: E402

S = "/stage/"
CHAIR, KEY, CLAY = "/world/chair", "/lights/key", "/materials/clay"


def _checks():
    end = S + "assign"
    return (
        Check("node", "The key light node exists", {"path": S + "key", "type": "light"}),
        Check("wire", "The chair feeds the merge", {"source": S + "chair", "target": S + "mix", "input": 0}),
        Check("wire", "The key light feeds the merge", {"source": S + "key", "target": S + "mix", "input": 1}),
        Check("parm", "Key exposure is set", {"path": S + "key", "parm": "xn__inputsexposure_vya", "value": 2.5}),
        Check("parm", "Key position is set", {"path": S + "key", "parm": "t", "value": (1.0, 2.0, 3.0)}),
        Check("display", "The result is displayed", {"path": end}),
        Check("no_errors", "The new nodes cook", {"paths": tuple(S + n for n in ("chair", "key", "mix", "clay", "assign"))}),
        Check("prim", "The key light is a rect light", {"at": end, "prim": KEY, "type": "RectLight"}),
        Check("prim_attr", "The key light carries its exposure",
              {"at": end, "prim": KEY, "attr": "inputs:exposure", "value": 2.5}),
        Check("geometry", "The chair has geometry", {"at": end, "root": CHAIR}),
        Check("bound", "The chair uses the clay material", {"at": end, "prim": CHAIR + "/mesh_0", "material": CLAY}),
        Check("kept", "What was there before is still there", {"at": end, "prims": ("/ball",)}),
    )


PLAN = BuildPlan(recipe="test", title="Chair setup", parent="/stage", values={}, nodes=(),
                 connections=(), display="assign", checks=_checks())


def _build(before_wiring=lambda new: None):
    """The network a correct engine would leave for PLAN."""
    hou = scene()
    stage = hou.node("/stage")
    new = {n: stage.createNode(t, n) for n, t in (
        ("chair", "sopimport"), ("key", "light"), ("mix", "merge"), ("clay", "materiallibrary"),
        ("assign", "assignmaterial"))}
    before_wiring(new)
    new["clay"].createNode("mtlxstandard_surface", "clay")
    for name, parms in {
        "chair": {"soppath": "/obj/geo1/OUT", "pathprefix": CHAIR},
        "key": {"primpath": KEY, "lighttype": "UsdLuxRectLight", "xn__inputsexposure_vya": 2.5,
                "tx": 1.0, "ty": 2.0, "tz": 3.0},
        "clay": {"matpathprefix": "/materials/"},
        "assign": {"primpattern1": CHAIR + "/mesh_0", "matspecpath1": CLAY},
    }.items():
        for parm, value in parms.items():
            new[name].parm(parm).set(value)
    new["chair"].setInput(0, stage.node("ball"))
    new["mix"].setInput(0, new["chair"])
    new["mix"].setInput(1, new["key"])
    new["clay"].setInput(0, new["mix"])
    new["assign"].setInput(0, new["clay"])
    new["assign"].setDisplayFlag(True)
    return hou


def _text(hou, plan=PLAN):
    results = reader.judge(hou, plan, {})
    done = {"ok": True, "made": [S + "key", S + "assign"], "error": None, "cleaned": None, "undo_label": "x"}
    r = receipt.for_build(plan, done, results, S + "assign")
    return r, receipt.render_text(r)


def _statuses(results):
    return {r.check.says: r.status for r in results}


# -- the acceptance limit ----------------------------------------------------

def _wire_removed(hou):
    hou.node(S + "mix").setInput(1, None)


def _wrong_wire(hou):
    hou.node(S + "mix").setInput(1, hou.node(S + "ball"))


def _display_elsewhere(hou):
    hou.node(S + "ball").setDisplayFlag(True)


def _prim_missing(hou):
    hou.node(S + "key").parm("primpath").set("/lights/other")


def _wrong_light(hou):
    hou.node(S + "key").parm("lighttype").set("UsdLuxSphereLight")


def _not_bound(hou):
    hou.node(S + "assign").parm("primpattern1").set("")


def _other_material(hou):
    hou.node(S + "clay").createNode("mtlxstandard_surface", "chrome")
    hou.node(S + "assign").parm("matspecpath1").set("/materials/chrome")


def _no_surface(hou):
    end, plain = hou.node(S + "assign"), hou.node(S + "assign").stage

    def stage():
        composed = plain()
        composed.RemovePrim(CLAY + "/mtlxstandard_surface")
        return composed
    end.stage = stage


def _upstream_lost(hou):
    hou.node(S + "chair").setInput(0, None)


def _node_error(hou):
    hou.node(S + "chair")._errors = ("Unable to find SOP",)


def _type_swapped(hou):
    hou.node(S + "key").destroy()
    new = hou.node("/stage").createNode("domelight", "key")
    hou.node(S + "mix").setInput(1, new)


def _stuck(new):
    new["key"]._stuck.add("xn__inputsexposure_vya")


@pytest.mark.parametrize("breaks, line", [
    (_wire_removed, "- The key light feeds the merge: the second input of /stage/mix is empty, not /stage/key"),
    (_wrong_wire, "the second input of /stage/mix holds /stage/ball, not /stage/key"),
    (_display_elsewhere, "the display flag is on /stage/ball, not /stage/assign"),
    ("parm", "- Key exposure is set: xn__inputsexposure_vya on /stage/key is 0, not 2.5"),
    (_prim_missing, "there is no prim at /lights/key"),
    (_wrong_light, "/lights/key is a SphereLight, not RectLight"),
    (_not_bound, "/world/chair/mesh_0 has no material, /materials/clay is not bound to it"),
    (_other_material, "/world/chair/mesh_0 uses /materials/chrome, not /materials/clay"),
    (_no_surface, "/materials/clay has no surface shader connected"),
    (_upstream_lost, "1 of 1 earlier prims no longer reach /stage/assign: /ball"),
    (_node_error, '- The new nodes cook: /stage/chair reports "Unable to find SOP"'),
    (_type_swapped, "/stage/key is a domelight, not a light"),
], ids=lambda v: getattr(v, "__name__", None))
def test_the_receipt_names_the_break(breaks, line):
    if breaks == "parm":
        hou = _build(_stuck)
    else:
        hou = _build()
        breaks(hou)
    r, text = _text(hou)
    assert r.outcome == "partial"
    assert line in text.partition("Not met")[2]
    assert "of 12 checks not met" in text
    assert "One Ctrl+Z takes the build back" in text


# -- judging -----------------------------------------------------------------

def test_a_clean_build_is_fully_met_and_the_scene_is_untouched():
    hou = _build()
    before = copy.deepcopy(hou.state())
    r, text = _text(hou)
    assert [x.found for x in r.results if x.status != MET] == []
    assert r.outcome == "built" and "Built, 12 of 12 checks met" in text
    reader.scene_facts(hou, "/stage", ("/ball",), ("/obj/geo1",))
    reader.snapshot(hou)
    assert hou.state() == before


def _raises(*_a, **_k):
    raise RuntimeError("no licence")


@pytest.mark.parametrize("stage", [_raises, lambda: None], ids=["raises", "none"])
def test_no_stage_is_unknown_and_never_all_met(stage):
    hou = _build()
    calls = []
    hou.node(S + "assign").stage = lambda: (calls.append(1), stage())[1]
    r, text = _text(hou)
    assert len(calls) == 1                       # a slow failing cook is not repeated per check
    seen = {x.check.kind: x.status for x in r.results}
    assert {seen[k] for k in ("prim", "prim_attr", "geometry", "bound", "kept")} == {UNKNOWN}
    assert seen["node"] == seen["wire"] == MET
    assert r.outcome == "partial" and "Built, 5 of 12 checks not confirmed." in text


def test_no_pxr_is_unknown():
    hou = _build()
    hou.node(S + "assign").stage = lambda: (_ for _ in ()).throw(ImportError("pxr"))
    assert _statuses(reader.judge(hou, PLAN, {}))["The chair uses the clay material"] == UNKNOWN


def test_a_stage_from_a_node_in_error_is_not_evidence():
    hou = _build()
    hou.node(S + "assign")._errors = ("bad pattern",)
    seen = _statuses(reader.judge(hou, PLAN, {}))
    assert seen["The new nodes cook"] == NOT_MET
    assert seen["The key light is a rect light"] == UNKNOWN


def test_a_render_node_is_never_cooked():
    hou = scene()
    rop = hou.node("/stage").createNode("usdrender_rop", "render")
    rop.cook = rop.stage = lambda *a, **k: pytest.fail("this would render")
    checks = (Check("no_errors", "Nodes are clean", {"paths": (rop.path(), S + "ball")}),
              Check("no_errors", "Render node is clean", {"paths": (rop.path(),)}),
              Check("geometry", "Has geometry", {"at": rop.path(), "root": "/"}))
    plan = BuildPlan("t", "T", "/stage", {}, (), (), "", checks)
    assert [r.status for r in reader.judge(hou, plan, {})] == [MET, UNKNOWN, UNKNOWN]


def test_a_mesh_with_its_own_material_is_not_covered_by_its_parent():
    from pxr import UsdShade
    hou = _build()
    end, plain = hou.node(S + "assign"), hou.node(S + "assign").stage

    def stage():
        composed = plain()
        root, other = composed.GetPrimAtPath(CHAIR), UsdShade.Material.Define(composed, "/materials/own")
        UsdShade.MaterialBindingAPI.Apply(root).Bind(UsdShade.Material(composed.GetPrimAtPath(CLAY)))
        mesh = composed.GetPrimAtPath(CHAIR + "/mesh_0")
        UsdShade.MaterialBindingAPI.Apply(mesh).Bind(other)
        return composed
    end.stage = stage
    plan = BuildPlan("t", "T", "/stage", {}, (), (), "", (
        Check("bound", "Bound", {"at": end.path(), "prim": CHAIR, "material": CLAY}),))
    (result,) = reader.judge(hou, plan, {})
    assert result.status == NOT_MET and "uses /materials/own" in result.found


def test_values_compare_the_way_houdini_stores_them():
    assert reader._same(2.50001, 2.5) and not reader._same(2.51, 2.5)
    assert reader._same(0.0, 1e-9) and reader._same(1, True)
    assert not reader._same(float("nan"), 1.0) and not reader._same("ab", ("a", "b"))
    menu = types.SimpleNamespace(eval=lambda: 1, evalAsString=lambda: "xpu", unexpandedString=lambda: "xpu")
    hou = scene()
    hou.node(S + "ball").parm = lambda _n: menu
    plan = BuildPlan("t", "T", "/stage", {}, (), (), "", tuple(
        Check("parm", v, {"path": S + "ball", "parm": "engine", "value": v}) for v in ("xpu", "cpu")))
    assert [r.status for r in reader.judge(hou, plan, {})] == [MET, NOT_MET]


# -- facts -------------------------------------------------------------------

def test_facts_of_a_displayed_scene():
    hou = _build()
    facts = reader.scene_facts(hou, "/stage", (CHAIR, KEY, "/nope"), ("/obj/geo1", "/obj/none"))
    assert (facts.category, facts.editable, facts.display, facts.up_axis) == ("Lop", True, S + "assign", "Y")
    assert (KEY, "RectLight") in {(p.path, p.type) for p in facts.prims}
    # the ball and the chair; the light sits at z=3 and must not stretch the box
    assert facts.bounds == ((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))
    assert facts.prim_bounds == {CHAIR: ((0.0, 0.0, 0.0), (1.0, 1.0, 0.0)), KEY: None, "/nope": None}
    assert facts.sources["/obj/geo1"] == {"exists": True, "category": "Sop", "has_geometry": True,
                                          "sop": "/obj/geo1/OUT"}
    assert facts.sources["/obj/none"]["exists"] is False


def test_facts_that_cannot_be_read_are_unknown(monkeypatch):
    hou = scene()
    monkeypatch.setattr(reader, "MAX_PRIMS", 0)
    facts = reader.scene_facts(hou, "/stage", ("/ball",))
    assert facts.prims is None and facts.bounds is None and facts.prim_bounds == {"/ball": None}
    hou.node("/stage").children = _raises
    facts = reader.scene_facts(hou, "/stage")
    assert not facts.display_known and facts.editable is None and facts.prims is None
    empty = reader.scene_facts(scene(with_geometry=False), "/stage")
    assert empty.display_known and empty.display is None and empty.prims == ()


# -- a turn without a recipe -------------------------------------------------

def test_diff_catches_each_kind_of_change_and_cooks_nothing(monkeypatch):
    from scene_recipe_stand_in import Node
    hou = _build()
    monkeypatch.setattr(Node, "cook", lambda *a, **k: pytest.fail("cooked"))
    before = reader.snapshot(hou)
    assert reader.diff(before, reader.snapshot(hou)) == ()
    stage = hou.node("/stage")
    stage.node("mix").setInput(1, stage.node("ball"))
    stage.node("key").parm("xn__inputsexposure_vya").set(4.0)
    stage.node("ball").setDisplayFlag(True)
    lib = stage.createNode("materiallibrary", "wood")
    lib.createNode("mtlxstandard_surface", "wood")
    stage.node("assign").destroy()
    after = reader.snapshot(hou)
    assert before.complete and after.complete
    assert {(c.kind, c.path, c.detail) for c in reader.diff(before, after)} == {
        ("rewired", S + "mix", "second input is /stage/ball, was /stage/key"),
        ("parm", S + "key", 'xn__inputsexposure_vya is "4.0", was "2.5"'),
        ("display", S + "ball", "has the display flag now"),
        ("added", S + "wood", "materiallibrary, with 1 node inside"),
        ("removed", S + "assign", ""),
    }


def test_a_bypassed_node_is_a_change():
    """5.108.0 and before: "No change found to nodes, wires, flags or parameters"."""
    hou = _build()
    key, ball = hou.node(S + "key"), hou.node(S + "ball")
    on = {"bypass": False, "template": False, "render": True}
    key.isBypassed, key.isTemplateFlagSet = lambda: on["bypass"], lambda: on["template"]
    ball.isRenderFlagSet, key.isRenderFlagSet = lambda: on["render"], lambda: not on["render"]
    before = reader.snapshot(hou)
    assert reader.diff(before, reader.snapshot(hou)) == ()
    on.update(bypass=True, template=True, render=False)
    after = reader.snapshot(hou)
    assert [(c.kind, c.path, c.detail) for c in reader.diff(before, after)] == [
        ("flag", S + "key", "is bypassed now"), ("flag", S + "key", "has the render flag now"),
        ("flag", S + "key", "has the template flag now")]
    text = receipt.render_text(receipt.for_turn(reader.diff(before, after), True))
    assert "Flag: /stage/key is bypassed now" in text and "No change found" not in text
    assert ("flag", "is no longer bypassed") in {(c.kind, c.detail) for c in reader.diff(after, before)}


def test_a_rename_is_not_a_removal():
    hou = _build()
    before = reader.snapshot(hou)
    stage, key = hou.node("/stage"), hou.node(S + "key")
    del stage._children["key"]
    key._name = "rim"
    stage._children["rim"] = key
    assert [(c.kind, c.path, c.detail) for c in reader.diff(before, reader.snapshot(hou))] == [
        ("added", S + "rim", "renamed from /stage/key")]


def test_a_partial_snapshot_says_so_and_invents_nothing():
    hou = _build()
    whole, part = reader.snapshot(hou), reader.snapshot(hou, max_nodes=2)
    assert whole.complete and not part.complete
    for pair in ((whole, part), (part, whole)):
        changes = reader.diff(*pair)
        assert changes == ()
        text = receipt.render_text(receipt.for_turn(changes, all(s.complete for s in pair)))
        assert "No change found in the part that was read." in text
        assert "Only part of the scene could be read" in text


def test_a_node_that_cannot_cook_or_be_read_is_not_a_pass():
    hou = _build()

    def cook(**_k):
        raise OperationFailed("licence lost")
    hou.node(S + "mix").cook = cook
    result = next(r for r in reader.judge(hou, PLAN, {}) if r.check.kind == "no_errors")
    assert result.status == UNKNOWN and "/stage/mix could not be cooked" in result.found


def test_an_edit_to_a_lone_key_is_seen():
    class Key:
        def __init__(self, value):
            self._value = value

        def frame(self):
            return 1.0

        def value(self):
            return self._value

        def asCode(self):
            return "hkey = hou.Keyframe()\nhkey.setValue(%s)" % self._value

    class Parm:
        def __init__(self, value):
            self._keys = (Key(value),)

        def isAtDefault(self, **_kw):
            return False

        def parmTemplate(self):
            raise AttributeError("not needed")

        def rawValue(self):
            return "bezier()"

        def keyframes(self):
            return self._keys

    assert reader._authored(Parm(1.0)) != reader._authored(Parm(2.0))
    assert reader._authored(Parm(2.0)).startswith("1 key: frame 1 = 2")


def test_a_new_node_between_two_others_says_so():
    def row(ident, *sources):
        return reader.NodeRow("light", "Lop", ident, tuple((i, S + s, 0) for i, s in enumerate(sources)), False, {})
    grade, render, new = S + "grade", S + "render", S + "glow"
    before = reader.NetSnapshot({grade: row(1), render: row(2, "grade")}, True)

    def said(**nodes):
        after = reader.NetSnapshot({S + name: r for name, r in nodes.items()}, True)
        return next(c.detail for c in reader.diff(before, after) if c.kind == "added" and c.path == new)
    assert said(grade=row(1), glow=row(3, "grade"), render=row(2, "glow")) == "light, between grade and render"
    assert said(grade=row(1), glow=row(3, "grade"), render=row(2, "grade")) == "light, fed by /stage/grade"
    assert said(grade=row(1), glow=row(3, "grade", "render"), render=row(2)) == "light, fed by /stage/grade, /stage/render"
    assert said(grade=row(1), glow=row(3), render=row(2, "glow")) == "light"


def test_a_render_node_made_in_out_is_in_the_receipt():
    """The receipt said "No change found" after a Karma node was made in /out."""
    class Net:
        def __init__(self, rows):
            self.rows = rows

        def children(self):
            return self.rows
    hou = types.SimpleNamespace(node=lambda path: Net([]), hipFile=types.SimpleNamespace(path=lambda: "a.hip"))
    before = reader.snapshot(hou)
    row = reader.NodeRow("karma", "Driver", 7, (), None, {}, {})
    after = reader.NetSnapshot({"/out/karma_render": row}, before.complete, before.scene)
    text = receipt.render_text(receipt.for_turn(reader.diff(before, after), True))
    assert reader.ROOTS == ("/stage", "/obj", "/out") and "Changes this turn in /stage, /obj and /out" in text
    assert "/out/karma_render" in text and "No change found" not in text
