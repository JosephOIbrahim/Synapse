"""Scene recipes built through the real build_graph handler on the stand-in /stage."""
from __future__ import annotations

import pytest

import scene_recipe_stand_in as stand_in
from synapse.scene_recipes import engine
from synapse.scene_recipes.contract import BuildPlan, NodeFact, PrimFact, Refusal, SceneFacts
from synapse.scene_recipes.library import RECIPES, get
from synapse.scene_recipes.values import validate

SURFACE = "mtlxstandard_surface"


@pytest.fixture()
def hou(monkeypatch):
    hou = stand_in.scene()
    stand_in.install(monkeypatch, hou)
    return hou


@pytest.fixture()
def handler(hou):
    from synapse.server.handlers_solaris_graph import SolarisGraphMixin
    return SolarisGraphMixin()


def read(hou, look=()):
    """SceneFacts from the stand-in. The package's own reader has its own tests."""
    UsdGeom = pytest.importorskip("pxr.UsdGeom")
    from pxr import Usd
    parent = hou.node("/stage")
    shown = parent.displayNode()
    stage = shown.stage() if shown else None
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])

    def box(prim):
        found = cache.ComputeWorldBound(prim).ComputeAlignedRange()
        return None if found.IsEmpty() else (tuple(found.GetMin()), tuple(found.GetMax()))

    def source(path):
        node = hou.node(path)
        return {"exists": node is not None, "category": node and node.type().category().name(), "has_geometry": True}

    return SceneFacts(
        parent="/stage", parent_exists=True, category="Lop", editable=True,
        display=shown and shown.path(), display_known=True,
        nodes=tuple(NodeFact(n.path(), n.type().name(), tuple(
            (c.inputIndex(), c.inputNode().path(), c.outputIndex()) for c in n.inputConnections()), n._display)
            for n in parent.children()),
        prims=stage and tuple(PrimFact(str(p.GetPath()), str(p.GetTypeName())) for p in stage.Traverse()),
        bounds=stage and box(stage.GetPseudoRoot()),
        prim_bounds={p: box(stage.GetPrimAtPath(p)) for p in look if stage and stage.GetPrimAtPath(p)},
        sources={p: source(p) for p in look}, up_axis=stage and str(UsdGeom.GetStageUpAxis(stage)))


def planned(hou, recipe_id, **raw):
    values = validate(get(recipe_id), raw)
    look = [v for v in values.values() if isinstance(v, str) and v.startswith("/")]
    return get(recipe_id).prepare(read(hou, look), values)


def build(hou, handler, recipe_id, **raw):
    plan = planned(hou, recipe_id, **raw)
    assert isinstance(plan, BuildPlan), plan
    result = engine.build(hou, handler, plan)
    assert result["ok"], result
    return plan, result


def wrong(hou, plan):
    """The plan's checks that the scene does not meet, judged independently of the package."""
    from pxr import UsdGeom, UsdShade

    def same(a, b):
        if isinstance(b, (tuple, list)):
            return len(a) == len(b) and all(map(same, a, b))
        return a == pytest.approx(b, rel=1e-4, abs=1e-6) if isinstance(b, (int, float)) else str(a) == str(b)

    def met(kind, p):
        node = hou.node(p.get("path") or p.get("at") or p.get("target") or "/stage")
        prim = node.stage().GetPrimAtPath(p["prim"]) if "prim" in p else None
        if kind == "node":
            return node is not None and node.type().name().split("::")[0] == p["type"]
        if kind == "wire":
            return node.input(p["input"]).path() == p["source"]
        if kind == "parm":
            return same(node.parm(p["parm"]).eval(), p["value"])
        if kind == "display":
            return node.parent().displayNode() == node
        if kind == "no_errors":
            return not any(hou.node(path).errors() for path in p["paths"])
        if kind == "prim":
            return prim.IsDefined() and prim.GetTypeName() == p["type"]
        if kind == "prim_attr":
            return same(prim.GetAttribute(p["attr"]).Get(), p["value"])
        if kind == "rel":
            return [str(t) for t in prim.GetRelationship(p["rel"]).GetTargets()] == [p["target"]]
        if kind == "bound":
            material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
            return str(material.GetPath()) == p["material"]
        if kind == "geometry":
            return any(UsdGeom.PointBased(x) and UsdGeom.PointBased(x).GetPointsAttr().Get()
                       for x in node.stage().Traverse() if str(x.GetPath()).startswith(p["root"] + "/"))
        if kind == "copies":
            return p["count"] == sum(len(UsdGeom.PointInstancer(x).GetPositionsAttr().Get())
                                     for x in node.stage().Traverse() if x.IsA(UsdGeom.PointInstancer)
                                     and str(x.GetPath()).startswith(p["root"] + "/"))
        if kind == "kept":
            return all(node.stage().GetPrimAtPath(x) for x in p["prims"])
        raise AssertionError(kind)

    return [c.says for c in plan.checks if not met(c.kind, c.params)]


CALLS = {"one_light": {"role": "rim", "subject": "/ball"}, "light_rig": {"subject": "/ball", "rim": True}, "camera": {"look_at": "/ball", "focal_length": 35},
         "karma_settings": {"engine": "xpu"}, "material": {"target": "/ball", "base_color": "red"},
         "sop_import": {"source": "/obj/geo1/OUT", "prim_path": "/world/chair"},
         "scatter_copies": {"object": "/ball", "surface": "/geo1", "count": 25}}


def ready(hou, handler, recipe_id):
    if recipe_id == "karma_settings":
        build(hou, handler, "camera")
        hou._undo.clear()
    if recipe_id == "scatter_copies":
        build(hou, handler, "sop_import", source="/obj/geo1")
        hou._undo.clear()


@pytest.mark.parametrize("recipe_id", list(RECIPES))
def test_each_recipe_builds_meets_its_checklist_and_undoes_in_one_step(hou, handler, recipe_id):
    ready(hou, handler, recipe_id)
    before = hou.state()
    plan, result = build(hou, handler, recipe_id, **CALLS[recipe_id])
    assert wrong(hou, plan) == []
    assert result["undo_label"] == "SYNAPSE: " + get(recipe_id).title
    assert all(hou.node(path) for path in result["made"])
    assert len(result["made"]) == len(plan.nodes) - 1 + len(plan.inner)
    old = before["stage"]["children"]
    assert {n: s for n, s in hou.state()["stage"]["children"].items() if n in old} == {
        n: dict(s, display=False) for n, s in old.items()}
    assert len(hou._undo) == 1
    hou.undos.performUndo()
    assert hou.state() == before


@pytest.mark.parametrize("recipe_id", ["light_rig", "camera", "sop_import"])
def test_recipes_that_need_no_scene_build_in_an_empty_network(monkeypatch, handler, hou, recipe_id):
    hou.node("/stage/ball").destroy()
    raw = {"source": "/obj/geo1"} if recipe_id == "sop_import" else {}
    plan, _result = build(hou, handler, recipe_id, **raw)
    assert wrong(hou, plan) == []


def test_the_rig_on_the_stage_aims_at_the_subject(hou, handler):
    plan, _ = build(hou, handler, "light_rig", subject="/ball", rim=True)
    from pxr import Gf, UsdGeom
    stage = hou.node("/stage/" + plan.display).stage()
    for name in ("key_light", "fill_light", "rim_light"):
        m = UsdGeom.Xformable(stage.GetPrimAtPath("/lights/" + name)).ComputeLocalToWorldTransform(0)
        here = m.ExtractTranslation()
        assert here.GetLength() > 1
        assert Gf.Dot(m.TransformDir(Gf.Vec3d(0, 0, -1)), -here.GetNormalized()) == pytest.approx(1, abs=1e-6)


def test_recipes_follow_one_another(hou, handler):
    plans = [build(hou, handler, r, **raw)[0] for r, raw in (
        ("sop_import", {"source": "/obj/geo1"}), ("material", {"target": "/geo1", "name": "oak"}),
        ("light_rig", {"subject": "/geo1"}), ("camera", {"look_at": "/geo1"}), ("karma_settings", {}))]
    # Every earlier check but the display flag still holds.
    for plan in plans:
        assert [w for w in wrong(hou, plan) if not w.endswith("is displayed")] == []
    assert planned(hou, "sop_import", source="/obj/geo1").code == "sop_import.again"


@pytest.mark.parametrize("recipe_id, raw", [
    ("light_rig", {}), ("karma_settings", {}), ("material", {"target": "/gone"}),
    ("sop_import", {"source": "/obj/gone"}), ("camera", {"name": "ball"})])
def test_a_refusal_changes_nothing(hou, handler, recipe_id, raw):
    if recipe_id == "light_rig":
        build(hou, handler, "light_rig")
    before, steps = hou.state(), len(hou._undo)
    assert isinstance(planned(hou, recipe_id, **raw), Refusal)
    assert hou.state() == before and len(hou._undo) == steps


# failures

def fail_on(monkeypatch, type_name):
    real = stand_in.Node.createNode

    def create(self, kind, *args, **kwargs):
        if kind == type_name:
            raise stand_in.OperationFailed("no licence for " + kind)
        return real(self, kind, *args, **kwargs)

    monkeypatch.setattr(stand_in.Node, "createNode", create)


@pytest.mark.parametrize("recipe_id, breaks", [("light_rig", "null"), ("material", SURFACE)])
def test_a_failure_inside_the_panels_undo_group_is_taken_back_out(hou, handler, monkeypatch, recipe_id, breaks):
    plan = planned(hou, recipe_id, **CALLS[recipe_id])
    before = hou.state()
    fail_on(monkeypatch, breaks)
    undone = []
    monkeypatch.setattr(engine, "_clean", lambda *a, real=engine._clean: undone.append(
        hou._nested_undo_calls) or real(*a))
    with hou.undos.group("SYNAPSE: panel turn"):
        result = engine.build(hou, handler, plan)
    assert result["ok"] is False and result["cleaned"] is True and result["made"] == []
    assert "no licence" in result["error"] and "as it was" in result["error"]
    assert hou.state() == before
    assert hou._nested_undo_calls == undone[0]      # the engine itself never undoes


@pytest.mark.parametrize("where", ["graph", "shader"])
def test_a_parameter_houdini_does_not_have_fails_the_build(hou, handler, monkeypatch, where):
    plan = planned(hou, "material", **CALLS["material"])
    before = hou.state()
    if where == "graph":
        monkeypatch.setitem(stand_in._PARMS["assignmaterial"], "names", ["primpattern#"])
    else:
        monkeypatch.setattr(stand_in, "_SURFACE", stand_in._SURFACE - {"metalness"})
    result = engine.build(hou, handler, plan)
    assert not result["ok"] and result["cleaned"] is True
    assert ("matspecpath1" if where == "graph" else "metalness") in result["error"]
    assert hou.state() == before


def test_a_clean_up_that_does_not_work_is_admitted(hou, handler, monkeypatch):
    plan = planned(hou, "light_rig")
    fail_on(monkeypatch, "null")

    def stuck(self, **_kwargs):
        raise stand_in.OperationFailed("locked")

    monkeypatch.setattr(stand_in.Node, "destroy", stuck)
    with hou.undos.group("panel"):
        result = engine.build(hou, handler, plan)
    assert result["cleaned"] is False and "/stage/key_light" in result["made"]
    assert "could not be put back" in result["error"] and "/stage/key_light" in result["error"]


def test_an_unreadable_network_after_a_failure_is_not_called_clean(hou, handler, monkeypatch):
    plan = planned(hou, "light_rig")
    fail_on(monkeypatch, "null")
    real, reads = engine._read, []

    def once(*args):
        reads.append(1)
        if len(reads) > 1:
            raise stand_in.OperationFailed("gone")
        return real(*args)

    monkeypatch.setattr(engine, "_read", once)
    with hou.undos.group("panel"):
        result = engine.build(hou, handler, plan)
    assert result["cleaned"] is None and "could not confirm" in result["error"]


@pytest.mark.parametrize("change", ["name", "display"])
def test_a_scene_that_changed_after_it_was_read_is_left_alone(hou, handler, change):
    plan = planned(hou, "light_rig")
    late = hou.node("/stage").createNode("light", "key_light" if change == "name" else "sun")
    if change == "display":
        late._set_display(True)
    before = hou.state()
    result = engine.build(hou, handler, plan)
    assert not result["ok"] and result["cleaned"] is True and "Nothing was built" in result["error"]
    assert hou.state() == before


def test_a_build_inside_another_undo_group_does_not_claim_its_own_step(hou, handler):
    plan = planned(hou, "camera")
    with hou.undos.group("SYNAPSE: panel turn"):
        result = engine.build(hou, handler, plan)
    assert result["ok"] and result["undo_label"] is None


def test_the_request_scope_reaches_the_handler(hou):
    seen = []

    class Handler:
        def _handle_solaris_build_graph(self, payload):
            seen.append(payload)
            raise RuntimeError("stop")

    result = engine.build(hou, Handler(), planned(hou, "camera"), scope="token")
    assert not result["ok"] and result["cleaned"] is True
    assert seen[0]["_synapse_request_scope"] == "token"


def test_losing_the_main_thread_never_reads_as_clean(hou, handler, monkeypatch):
    from synapse.server import main_thread
    for started, cleaned in ((True, None), (False, True)):
        def late(*_args, started=started, **_kwargs):
            error = main_thread.MainThreadTimeout("no answer")
            error.started = started
            raise error
        monkeypatch.setattr(main_thread, "run_on_main", late)
        result = engine.build(hou, handler, planned(hou, "camera"))
        assert not result["ok"] and result["cleaned"] is cleaned


def test_karma_height_is_set_after_the_resolution_menus_callback_runs(hou, handler):
    ready(hou, handler, "karma_settings")
    plan, result = build(hou, handler, "karma_settings", resolution="1280x720", engine="cpu")
    assert result["ok"] and wrong(hou, plan) == []
    node = hou.node(next(p for p in result["made"] if "karma_settings" in p))
    assert (node.parm("resolutionx").eval(), node.parm("resolutiony").eval()) == (1280, 720)


def test_a_value_that_stays_locked_fails_the_build_and_names_it(hou, handler, monkeypatch):
    ready(hou, handler, "karma_settings")
    before = hou.state()
    monkeypatch.setattr(stand_in._Parm, "pressButton", lambda self: None)
    result = engine.build(hou, handler, planned(hou, "karma_settings"))
    assert not result["ok"] and result["cleaned"] is True and "resolutiony on" in result["error"]
    assert hou.state() == before


@pytest.mark.parametrize("raw, asked, text", [
    ("hou.frame() * 2", 0, "hou.frame() * 2"), ("bezier", 0, "bezier"), ("bezier()", 1, "2 keys: a key with no plain value; a key with no plain value. a; b")])
def test_only_an_animated_parm_is_asked_for_its_keys(raw, asked, text):
    from types import SimpleNamespace

    from synapse.scene_recipes import reader
    calls = []
    keys = [SimpleNamespace(asCode=lambda c=c: c) for c in "ab"]
    parm = SimpleNamespace(isAtDefault=lambda **_: False, rawValue=lambda: raw,
                           keyframes=lambda: calls.append(1) or keys,
                           parmTemplate=lambda: SimpleNamespace(type=lambda: "parmTemplateType.Float"))
    assert reader._authored(parm) == text and len(calls) == asked


def test_a_key_is_named_by_its_frame_and_value():
    from types import SimpleNamespace

    from synapse.scene_recipes import reader
    code = "# Code for a keyframe.\nhou_keyframe = hou.Keyframe()\nhou_keyframe.setTime(0.95)\n"
    key = SimpleNamespace(asCode=lambda: code, frame=lambda: 24.0, value=lambda: 1.5)
    head, code = reader._key(key)
    assert head == "frame 24 = 1.5" and code.startswith("hou_keyframe") and "#" not in code


def test_two_long_values_that_differ_at_the_end_are_not_shown_as_the_same_text():
    from synapse.scene_recipes import reader
    now, was = reader._two("a" * 400 + " new", "a" * 400 + " old")
    assert now != was and "new" in now and "old" in was
    # One edited key moves the slope before it too: the frame and value still show.
    keys = "2 keys: frame 1 = 0; frame 24 = %s. " + "x" * 80 + " setSlope(%s)"
    now, was = reader._two(keys % (3.75, 3.9), keys % (1.5, 1.6))
    assert "frame 24 = 3.75" in now and "frame 24 = 1.5" in was
    assert reader._two(None, "x") == ("at its default", '"x"')
