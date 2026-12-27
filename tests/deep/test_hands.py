"""Acting on deep nodes: refusals before a write, paths into unloaded assets,
materials in the library that was named, saved decisions, and Flow's note.

The stand-in has no editable networks inside locked assets and its ``set`` takes
no ``follow_parm_reference``; both are added here (ASSUMPTIONS, not Houdini).
"""
from types import SimpleNamespace

import pytest

from synapse.core import layout_direction
from synapse.core.outcomes import model_error_text
from synapse.core.protocol import SynapseCommand
from synapse.panel import decision_hold
from synapse.server import (deep_hands, deep_path, handlers, handlers_material, handlers_node,
                            handlers_render, handlers_usd, network_flow,
                            parm_authored)


@pytest.fixture
def rig(scene, monkeypatch):
    from stand_in import node as N, parms as P

    editable = set()

    def is_editable(node):
        return node.path() in editable

    plain_set = P.Parm.set
    monkeypatch.setattr(P.Parm, "set", lambda self, v, follow_parm_reference=True: plain_set(self, v))
    monkeypatch.setattr(N.OpNodeBase, "isEditableInsideLockedHDA", is_editable)
    plain_writable = P.Parm._writable

    def writable(self, what):
        if is_editable(self._node):
            self._node._scene._mutating("%s %s" % (what, self.path()))
            return
        plain_writable(self, what)
    monkeypatch.setattr(P.Parm, "_writable", writable)
    for module in (handlers, handlers_node, handlers_material, handlers_usd, handlers_render):
        monkeypatch.setattr(module, "hou", scene.hou, raising=False)
        monkeypatch.setattr(module, "HOU_AVAILABLE", True, raising=False)
    # parm_authored keeps the error classes of whichever hou it was first imported under.
    failed = scene.hou.OperationFailed
    monkeypatch.setattr(parm_authored, "hou", scene.hou)
    monkeypatch.setattr(parm_authored, "_READ_ERRORS", (failed, AttributeError, TypeError))
    handler = handlers.SynapseHandler()

    def call(command, **payload):
        reply = handler.handle(SynapseCommand(type=command, id="t", payload=payload))
        if reply.success:
            return reply.data
        return model_error_text(reply.error, 300)

    return SimpleNamespace(scene=scene, call=call, editable=editable)


# -- locked assets ---------------------------------------------------------

def _tool_build(asset):
    node = asset.createNode("color", "inner")
    node.parm("colorr").setExpression('ch("../tint")')
    node.parm("colorg").setExpression('ch("../glow") * 2')
    node.parm("colorb").set(0.25)


def _tool(scene, parent=None, name="tool", delayed=False, spare=None):
    return scene.asset(parent or scene.geo(), name, "studio::tool::1.0", _tool_build,
                       delayed=delayed, spare=spare or {"tint": 0.5, "glow": 0.5})


def _refused(rig, said, *wanted):
    assert isinstance(said, str), said
    assert len(said) <= 300
    for text in wanted:
        assert text in said, said
    return said


def test_a_plain_link_names_the_slider_and_writes_nothing(rig):
    tool = _tool(rig.scene)
    before = rig.scene.fingerprint()
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorr", value=1.0)
    _refused(rig, said, "inner is inside the locked asset %s. Nothing was written." % tool.path(),
             "Set %s/tint instead." % tool.path())
    assert rig.scene.fingerprint() == before


@pytest.mark.parametrize("mode", ["refuse", "replace", "key_at_frame"])
def test_every_mode_but_write_source_is_refused(rig, mode):
    tool = _tool(rig.scene)
    before = rig.scene.fingerprint()
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorr", value=1.0, mode=mode)
    _refused(rig, said, "Nothing was written.")
    assert rig.scene.fingerprint() == before


def test_write_source_still_moves_the_slider_of_a_plain_link(rig):
    tool = _tool(rig.scene)
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorr", value=0.9, mode="write_source")
    assert said["node"] == tool.path() + "/inner", said
    assert tool.parm("tint").eval() == 0.9


@pytest.mark.parametrize("parm,tail", [
    ("colorg", "It is driven through an expression by {tool}/glow."),
    ("colorb", "No setting on the asset drives it."),
])
def test_arithmetic_and_typed_values_give_no_instruction(rig, parm, tail):
    tool = _tool(rig.scene)
    for mode in ("refuse", "write_source"):
        said = rig.call("set_parm", node=tool.path() + "/inner", parm=parm, value=1.0, mode=mode)
        _refused(rig, said, tail.format(tool=tool.path()))
        assert "Set " not in said


def test_one_slider_driving_two_settings_is_not_offered(rig):
    def build(asset):
        for name in ("one", "two"):
            asset.createNode("color", name).parm("colorr").setExpression('ch("../tint")')
    tool = rig.scene.asset(rig.scene.geo(), "tool", "studio::two::1.0", build, spare={"tint": 0.5})
    said = rig.call("set_parm", node=tool.path() + "/one", parm="colorr", value=1.0)
    _refused(rig, said, "driven through an expression by %s/tint." % tool.path())
    assert "Set " not in said


def _vector_asset(scene, links):
    def build(asset):
        inner = asset.createNode("color", "inner")
        for part, expression in zip("rgb", links):
            if expression:
                inner.parm("color" + part).setExpression(expression)
    return scene.asset(scene.geo(), "tool", "studio::vec::1.0", build,
                       spare={"tintr": 1.0, "tintg": 1.0, "tintb": 1.0, "one": 1.0})


def test_vector_parts_each_name_their_own_slider(rig):
    tool = _vector_asset(rig.scene, ['ch("../tintr")', 'ch("../tintg")', 'ch("../tintb")'])
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorg", value=0.1)
    _refused(rig, said, "Set %s/tintg instead." % tool.path())


@pytest.mark.parametrize("links,tail", [
    (['ch("../one")'] * 3, "driven through an expression by {tool}/one."),
    (['ch("../tintr")', "", ""], "could not be told"),
    (["", "", ""], "No setting on the asset drives it."),
])
def test_a_whole_vector_is_only_offered_when_it_is_one_to_one(rig, links, tail):
    tool = _vector_asset(rig.scene, links)
    before = rig.scene.fingerprint()
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="color", value=[0.1, 0.2, 0.3])
    _refused(rig, said, tail.format(tool=tool.path()))
    assert "Set " not in said
    assert rig.scene.fingerprint() == before


def test_set_parms_is_refused_before_anything(rig):
    tool = _tool(rig.scene)
    before = rig.scene.fingerprint()
    said = rig.call("set_parm", node=tool.path() + "/inner", parms={"colorr": 1.0, "colorb": 1.0})
    _refused(rig, said, "Nothing was written.", "could not be told")
    assert rig.scene.fingerprint() == before


def test_an_asset_inside_an_asset_names_the_outermost_slider(rig):
    def outer(asset):
        inner = rig.scene.asset(asset, "mid", "studio::tool::1.0", _tool_build, spare={"tint": 0.5, "glow": 0.5})
        inner.parm("tint").setExpression('ch("../glow")')
    tool = rig.scene.asset(rig.scene.geo(), "big", "studio::big::1.0", outer, spare={"glow": 0.5})
    said = rig.call("set_parm", node=tool.path() + "/mid/inner", parm="colorr", value=1.0)
    _refused(rig, said, "inside the locked asset %s." % tool.path(), "Set %s/glow instead." % tool.path())
    # The inner asset's own slider sits inside the outer one: it can't be typed either.
    said = rig.call("set_parm", node=tool.path() + "/mid", parm="tint", value=1.0)
    _refused(rig, said, "Set %s/glow instead." % tool.path())


def test_an_editable_network_inside_a_locked_asset_is_written(rig):
    tool = _tool(rig.scene)
    rig.editable.add(tool.path() + "/inner")
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorb", value=0.75)
    assert said["node"] == tool.path() + "/inner", said
    assert rig.scene.hou.node(tool.path() + "/inner").parm("colorb").eval() == 0.75


def test_a_keyframe_inside_a_locked_asset_is_refused(rig):
    tool = _tool(rig.scene)
    before = rig.scene.fingerprint()
    said = rig.call("set_keyframe", node=tool.path() + "/inner", parm="colorr", value=1.0, frame=3)
    _refused(rig, said, "Set %s/tint instead." % tool.path())
    assert rig.scene.fingerprint() == before


def test_a_repair_inside_a_locked_asset_is_refused(rig):
    tool = _tool(rig.scene)
    said = rig.call("set_parm", node=tool.path() + "/inner", repair=True)
    _refused(rig, said, "is inside the locked asset %s. Nothing was written." % tool.path())


def test_six_levels_of_long_names_fit(rig):
    long = "a_rather_long_descriptive_node_name_"
    at = rig.scene.geo()
    for level in range(5):
        at = rig.scene.node(at, "subnet", long + str(level))
    tool = _tool(rig.scene, at, long + "tool")
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorr", value=1.0)
    _refused(rig, said, "inner is inside the locked asset", "Nothing was written.", "Set ")
    node = rig.scene.hou.node(tool.path() + "/inner")
    for kind, setting in ((deep_hands.SET, tool.path() + "/tint"), (deep_hands.NOTHING, "")):
        assert len(deep_hands._refusal_text(node, kind, setting)) <= deep_hands.REFUSAL_CHARS


# -- paths through unloaded assets ----------------------------------------

def test_a_path_into_an_unloaded_asset_is_read_and_refused(rig):
    tool = _tool(rig.scene, delayed=True)
    assert rig.call("get_parm", node=tool.path() + "/inner", parm="colorb")["value"] == 0.25
    other = _tool(rig.scene, rig.scene.geo("geo2"), delayed=True)
    said = rig.call("set_parm", node=other.path() + "/inner", parm="colorr", value=1.0)
    _refused(rig, said, "Set %s/tint instead." % other.path())


@pytest.mark.parametrize("command,payload", [
    ("get_parm", {"parm": "colorb"}), ("set_parm", {"parm": "colorb", "value": 1}),
    ("set_parm", {"parms": {"colorb": 1}}), ("delete_node", {}),
])
def test_a_wrong_name_says_the_last_level_that_exists(rig, command, payload):
    tool = _tool(rig.scene, delayed=True)
    said = rig.call(command, node=tool.path() + "/nope", **payload)
    assert "Couldn't find nope inside %s" % tool.path() in said


def test_an_asset_that_will_not_open_is_said(rig, monkeypatch):
    tool = _tool(rig.scene, delayed=True)
    monkeypatch.setattr(deep_path.walk, "children", lambda node, hou=None: [])
    said = rig.call("get_parm", node=tool.path() + "/inner", parm="colorb")
    assert "could not be opened" in said, said


def test_connect_reaches_into_an_unloaded_asset(rig):
    tool = _tool(rig.scene, delayed=True)
    said = rig.call("connect_nodes", source=tool.path() + "/inner", target=tool.path() + "/gone")
    assert "Couldn't find gone inside %s" % tool.path() in said


# -- three subnets down ------------------------------------------------------

def test_three_nested_subnets_are_written(rig):
    at = rig.scene.geo()
    for name in ("one", "two", "three"):
        at = rig.scene.node(at, "subnet", name)
    node = rig.scene.node(at, "color", "tint")
    said = rig.call("set_parm", node=node.path(), parm="colorr", value=0.2)
    assert said["node"] == node.path() and node.parm("colorr").eval() == 0.2


# -- materials ----------------------------------------------------------------

def _library(scene, parent="/stage"):
    start = scene.node(parent, "null", "start")
    library = scene.node(parent, "materiallibrary", "mats", start)
    sub = scene.node(library, "subnet", "red")
    layers = scene.node(sub, "subnet", "layers")
    surface = scene.node(layers, "mtlxstandard_surface", "surf")
    return library, sub, surface


@pytest.mark.parametrize("which", [0, 1, 2])
def test_a_material_goes_into_the_library_that_is_named(rig, which):
    made = _library(rig.scene)
    library = made[0]
    count = len(rig.scene.hou.node("/stage").children())
    said = rig.call("create_material", node=made[which].path(), name="red", base_color=[0, 1, 0])
    assert isinstance(said, dict), said
    assert len(rig.scene.hou.node("/stage").children()) == count
    assert said["matlib_path"] == library.path() and said["name"] == "red1"
    assert said["shader_path"] == library.path() + "/red1"
    assert "Built in the existing Material Library %s as red1" % library.path() in said["note"]
    assert rig.scene.hou.node(said["shader_path"]).parm("base_colorg").eval() == 1.0


def test_a_material_in_a_locked_network_gets_the_plain_refusal(rig):
    def build(asset):
        start = asset.createNode("null", "start")
        library = asset.createNode("materiallibrary", "mats")
        library.setInput(0, start)
    tool = rig.scene.asset("/stage", "kit", "studio::kit::1.0", build, delayed=True)
    for target in ("mats", "start"):
        said = rig.call("create_material", node="%s/%s" % (tool.path(), target), name="red")
        _refused(rig, said, "is inside the locked asset %s. Nothing was written." % tool.path())
    said = rig.call("assign_material", node=tool.path() + "/start", prim_pattern="/a",
                    material_path="/materials/red")
    _refused(rig, said, "is inside the locked asset %s. Nothing was written." % tool.path())


# -- saved decisions ----------------------------------------------------------

def test_write_source_is_checked_against_a_decision_on_the_slider(rig, monkeypatch):
    from synapse.server import main_thread
    from synapse.session import tracker
    tool = _tool(rig.scene)

    def check(payload):
        return {"conflicts": [
            {"decision": "tint stays", "op": e["op"], "node": e["node"], "parm": e["parm"], "asked": e["value"]}
            for e in payload["edits"] if (e["node"], e["parm"]) == (tool.path(), "tint")]}
    monkeypatch.setattr(tracker, "get_bridge", lambda: SimpleNamespace(handle_decision_check=check))
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    given = {"node": tool.path() + "/inner", "parm": "colorr", "value": 0.9}
    assert decision_hold.conflicts("houdini_set_parm", given) == []
    held = decision_hold.conflicts("houdini_set_parm", {**given, "mode": "write_source"})
    assert [(c["node"], c["parm"]) for c in held] == [(tool.path(), "tint")]


# -- Flow ---------------------------------------------------------------------

def test_flow_counts_the_networks_below_it_left_alone(rig, monkeypatch):
    monkeypatch.setattr(network_flow, "_made", {})
    hou = rig.scene.hou
    g = rig.scene.geo()
    a = rig.scene.node(g, "subnet", "a")
    b = rig.scene.node(a, "subnet", "b")
    made = [rig.scene.node(g, "box", "here"), rig.scene.node(a, "box", "one"), rig.scene.node(b, "box", "two")]
    assert deep_hands.below_line(hou, g.path()) == ""
    network_flow.note_made(hou, [made[0].path()])
    assert deep_hands.below_line(hou, g.path()) == ""
    network_flow.note_made(hou, [made[1].path()])
    assert deep_hands.below_line(hou, g.path()) == "1 network below this one was not arranged."
    network_flow.note_made(hou, [made[2].path()])
    assert deep_hands.below_line(hou, g.path()) == "2 networks below this one were not arranged."


@pytest.mark.parametrize("selected,lines", [([], 1), (["/obj/geo1/here"], 0)])
def test_flow_says_so_only_with_nothing_selected(monkeypatch, tmp_path, selected, lines):
    pytest.importorskip("PySide6.QtWidgets")
    from synapse.panel import flow_button as fb
    monkeypatch.setenv(layout_direction.PATH_ENV, str(tmp_path / "direction.json"))
    arranged, said = [], []
    monkeypatch.setattr(fb, "current_network_path", lambda hou: "/obj/geo1")
    monkeypatch.setattr(fb.network_flow, "owned_nodes", lambda hou, network: ["/obj/geo1/here"])
    monkeypatch.setattr(fb.network_flow, "apply_flow", lambda hou, net, paths, *a, **k: arranged.append(paths))
    monkeypatch.setattr(fb.deep_hands, "below_line", lambda hou, network: "2 networks below this one were not arranged.")
    hou = SimpleNamespace(selectedNodes=lambda: [SimpleNamespace(path=lambda p=p: p) for p in selected])
    controller = SimpleNamespace(_hou=hou, _say=said.append, _flash=lambda word: None)
    fb.FlowController._arrange(controller, "vertical")
    assert arranged == [["/obj/geo1/here"]]
    assert len(said) == lines


# -- the cleanup team's read ---------------------------------------------------

def test_the_lock_named_is_the_one_that_shuts_the_node(rig):
    """A tool inside another asset's editable network is shut by itself, not by that asset."""
    outer = rig.scene.asset(rig.scene.geo(), "sc", "studio::sc::1.0",
                            lambda asset: _tool(rig.scene, parent=asset.createNode("subnet", "create")))
    tool = rig.scene.hou.node(outer.path() + "/create/tool")
    rig.editable.update({outer.path() + "/create", tool.path()})
    said = rig.call("set_parm", node=tool.path() + "/inner", parm="colorb", value=0.9)
    _refused(rig, said, "is inside the locked asset %s. " % tool.path())


@pytest.mark.parametrize("bad", [{"roughness": "rough"}, {"base_color": [1, "x", 0]}, {"base_color": [1, 0]}])
def test_a_value_the_shader_cannot_take_leaves_nothing_in_the_library(rig, bad):
    library = _library(rig.scene)[0]
    before = [kid.name() for kid in library.children()]
    said = rig.call("create_material", node=library.path(), name="chair", **bad)
    assert isinstance(said, str) and "Nothing was made" in said and next(iter(bad)) in said
    assert [kid.name() for kid in library.children()] == before


def test_no_editable_network_is_offered_inside_a_locked_asset(rig, monkeypatch):
    """A SOP Create nested in a locked asset: its own inside is shut too."""
    from synapse.server import locked_hda

    def sop_create(asset):
        asset.createNode("subnet", "sopnet").createNode("subnet", "create")
    kit = rig.scene.asset("/stage", "kit", "studio::kit::1.0", lambda asset: rig.scene.asset(
        asset, "sc", "sopcreate", sop_create))
    inner = rig.scene.hou.node(kit.path() + "/sc")
    with pytest.raises(Exception) as refused:
        locked_hda.plan_parent(inner)
    assert "sopnet/create" not in str(refused.value)
    rig.editable.add(inner.path() + "/sopnet/create")
    assert locked_hda.plan_parent(inner).redirected


def test_a_shader_type_that_does_not_exist_leaves_no_empty_library(rig):
    start = rig.scene.node("/stage", "null", "start")
    said = rig.call("create_material", node=start.path(), name="chair", shader_type="nosuchshader")
    assert isinstance(said, str)
    assert [kid.name() for kid in rig.scene.hou.node("/stage").children()] == ["start"]


# -- one part of a vector changes, another one is driven ----------------------

def test_a_vector_write_keeps_the_link_it_did_not_change(rig):
    box = rig.scene.geo().createNode("box", "crate")
    geo = box.parent()
    lift = geo.createNode("null", "lift")
    box.parm("ty").setExpression("$F*0+2")
    said = rig.call("set_parm", node=box.path(), parm="t", value=[4, 2, 0])
    assert "left_alone" in said, said
    assert box.parm("tx").eval() == 4 and box.parm("ty").expression() == "$F*0+2"
    said = rig.call("set_parm", node=box.path(), parms={"t": [5, 3, 0]})
    assert "$F*0+2" in said and "Nothing was written" in said and box.parm("tx").eval() == 4 and lift
