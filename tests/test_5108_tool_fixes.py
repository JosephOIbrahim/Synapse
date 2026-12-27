"""The eight tool fixes of 5.108, each from a failure seen on the local model.

Stand-ins hold only what the code calls. What Houdini itself does with a locked
Karma size, a display flag or its undo list is checked on 22.0.508 by
harness/release-5.108/tool_fixes_probe.py, not here.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from types import SimpleNamespace

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from synapse.core.errors import SynapseUserError
from synapse.panel import exposure_hold, model_reply
from synapse.panel.claim_check import change_claim
from synapse.server import handlers_solaris_graph as graph
from synapse.server import parm_write, wiring
from synapse.server.main_thread import quiet_history


# ── stand-ins ────────────────────────────────────────────────────────

class Kind:
    def __init__(self, name, outputs=1):
        self._name, self._outputs = name, outputs

    def name(self):
        return self._name

    def maxNumOutputs(self):
        return self._outputs

    def minNumInputs(self):
        return 0 if self._name.startswith(("box", "new", "sphere")) else 1


class Net:
    def __init__(self, kind="Sop"):
        self.kind, self.shown, self.rendered = kind, None, None

    def childTypeCategory(self):
        return Kind(self.kind)

    def displayNode(self):
        return self.shown

    def renderNode(self):
        return self.rendered


class Node:
    def __init__(self, net, name, *inputs, outputs=1, input_names=(), input_labels=()):
        self.net, self._name, self._inputs, self._outs = net, name, list(inputs), []
        self._type, self._in, self._labels = Kind(name, outputs), input_names, input_labels
        for source in inputs:
            source._outs.append(self)

    def path(self):
        return "/obj/geo1/" + self._name

    def parent(self):
        return self.net

    def type(self):
        return self._type

    def inputs(self):
        return tuple(self._inputs)

    def outputs(self):
        return tuple(self._outs)

    def inputNames(self):
        return self._in

    def inputLabels(self):
        return self._labels

    def wire(self, source):
        self._inputs.append(source)
        source._outs.append(self)

    def setDisplayFlag(self, on):
        self.net.shown = self

    def setRenderFlag(self, on):
        self.net.rendered = self

    def isDisplayFlagSet(self):
        return self.net.shown is self


def connect(source, target, ours):
    before = wiring.watch(target)
    target.wire(source)
    return wiring.follow(before, target, lambda n: n in ours)


# ── 1. new geometry shows up ─────────────────────────────────────────

def test_the_display_and_render_flags_follow_a_new_node():
    net = Net()
    box = Node(net, "box1")
    net.shown = net.rendered = box
    bevel = Node(net, "polybevel1")
    assert connect(box, bevel, [bevel]) == {
        "display": "set", "display_node": bevel.path(), "display_was": box.path()}
    assert net.shown is bevel and net.rendered is bevel


def test_the_display_goes_to_the_end_of_a_chain_wired_backwards():
    net = Net()
    box = net.shown = Node(net, "box1")
    first, last = Node(net, "first"), Node(net, "last")
    assert connect(first, last, [first, last]) == {}
    assert connect(box, first, [first, last])["display_node"] == last.path()


def test_an_artist_node_downstream_ends_the_move():
    net = Net()
    box = net.shown = Node(net, "box1")
    ours, theirs = Node(net, "ours"), Node(net, "theirs")
    theirs.wire(ours)
    assert connect(box, ours, [ours])["display_node"] == ours.path()


def test_a_wire_between_artist_nodes_leaves_the_view_alone():
    net = Net()
    box = net.shown = Node(net, "box1")
    theirs = Node(net, "null1")
    assert connect(box, theirs, []) == {} and net.shown is box


def test_a_side_branch_and_a_render_node_leave_the_view_alone():
    net = Net("Lop")
    look = net.shown = Node(net, "look")
    other, side = Node(net, "other"), Node(net, "side")
    assert connect(other, side, [side]) == {}
    rop = Node(net, "usdrender_rop", outputs=0)
    assert connect(look, rop, [rop]) == {} and net.shown is look


def test_a_render_flag_held_elsewhere_stays_there():
    net = Net()
    box, out = Node(net, "box1"), Node(net, "OUT")
    net.shown, net.rendered = box, out
    new = Node(net, "new")
    connect(box, new, [new])
    assert net.shown is new and net.rendered is out


def test_a_display_that_does_not_move_is_said():
    net = Net()
    box = net.shown = Node(net, "box1")
    new = Node(net, "new")
    new.setDisplayFlag = lambda on: None
    assert connect(box, new, [new]) == {"display": "not_set", "display_node": box.path()}


def test_a_new_loose_node_says_it_is_not_in_view():
    net = Net()
    box = net.shown = Node(net, "box1")
    note = wiring.not_in_view(Node(net, "new"))
    assert note["display"] == "not_set" and note["display_node"] == box.path()
    assert wiring.not_in_view(box) == {}
    stage = Net("Lop")
    look = stage.shown = Node(stage, "look")
    note = wiring.not_in_view(Node(stage, "new"))
    assert note["display_node"] == look.path() and "Not wired in" in note["display_note"]
    assert wiring.not_in_view(look) == {}


def _free(net, name, takes=1):
    node = Node(net, name)
    node._type.maxNumInputs = lambda: takes
    node.setInput = lambda _index, source, _output: node.wire(source)
    return node


def test_a_new_lop_without_a_place_goes_after_what_is_shown():
    stage = Net("Lop")
    look = stage.shown = stage.rendered = Node(stage, "look")
    dome = _free(stage, "dome")
    placed = wiring.into_view(dome)
    assert placed["wired_after"] == placed["display_was"] == look.path() and placed["display"] == "set"
    assert dome.inputs() == (look,) and stage.shown is dome and stage.rendered is dome


def test_into_view_leaves_alone_what_it_cannot_place():
    stage = Net("Lop")
    look = stage.shown = Node(stage, "look")
    assert wiring.into_view(_free(stage, "no_input", takes=0)) == {}
    wired = _free(stage, "wired")
    wired.wire(Node(stage, "other"))
    assert wiring.into_view(wired) == {} and stage.shown is look
    stage.shown = Node(stage, "rop", outputs=0)
    assert wiring.into_view(_free(stage, "dome")) == {}
    geometry = Net()
    geometry.shown = Node(geometry, "box1")
    assert wiring.into_view(_free(geometry, "new")) == {}


def test_a_view_that_does_not_follow_still_tells_the_wire():
    stage = Net("Lop")
    look = stage.shown = Node(stage, "look")
    dome = _free(stage, "dome")

    def refuse(_on):
        raise RuntimeError("no")
    dome.setDisplayFlag = refuse
    assert wiring.into_view(dome) == {"display": "not_set", "display_node": look.path(), "wired_after": look.path()}


@pytest.mark.parametrize("kind, asked, yes", [
    ("light::2.0", "light", True), ("domelight", "light", True), ("xform", "light", False), ("camera", "camera", True),
    ("materiallibrary", "material", True), ("null", "null", True), ("light", None, False), ("light", "camera", False)])
def test_only_the_thing_asked_for_is_placed(kind, asked, yes):
    assert wiring.is_the_one_asked_for(kind, asked) is yes


# ── 2. the stage, in a small window ──────────────────────────────────

def test_a_stage_reply_is_one_line_a_prim_and_counts_the_shading():
    data = {"node": "/stage/x", "prim_count": 3, "limit": 500, "sublayer_total": 0, "prims": [
        {"path": "/World/chair", "type": "Xform"}, {"path": "/materials/m", "type": "Material"},
        {"path": "/materials/m/s", "type": "Shader"}]}
    out = model_reply.budget_value(data, "houdini_stage_info")
    assert out["prims"] == ["/World/chair Xform", "/materials/m Material"]
    assert out["shading_prims_not_listed"] == 1 and "limit" not in out


def test_a_big_stage_keeps_its_top_levels_and_says_what_is_missing():
    prims = [{"path": "/World/set/thing_%03d/geo/mesh" % i, "type": "Mesh"} for i in range(300)]
    prims.append({"path": "/World/rail", "type": "Xform"})
    out = model_reply.budget_value({"node": "/stage/x", "prims": prims}, "houdini_stage_info", 2000)
    assert "/World/rail Xform" in out["prims"]
    assert out["deeper_prims_not_listed"] == len(prims) - len(out["prims"]) > 0
    assert len(json.dumps(out)) <= 2000


# ── 4. a locked render size, 7. menus ────────────────────────────────

class Parm:
    def __init__(self, name, value=0, menu=(), locked=lambda: False, kind="Int"):
        self._name, self.value, self.menu, self._locked, self.kind = name, value, menu, locked, kind
        self.pressed = 0

    def name(self):
        return self._name

    def isLocked(self):
        return self._locked()

    def parmTemplate(self):
        return SimpleNamespace(type=lambda: Kind(self.kind), menuItems=lambda: [t for t, _ in self.menu],
                               menuLabels=lambda: [l for _, l in self.menu])

    def evalAsString(self):
        return self.value if isinstance(self.value, str) else self.menu[self.value][0]

    def set(self, value):
        self.value = value

    def pressButton(self):
        self.pressed += 1


def karma():
    mode = Parm("res_mode", "autoheight", (("autoheight", "Set Width"), ("manual", "Set Width and Height")), kind="String")
    # The lock opens when the menu's callback runs, not when its value changes.
    x = Parm("resolutionx", 1280)
    y = Parm("resolutiony", 720, locked=lambda: not (mode.value == "manual" and mode.pressed))
    parms = {p.name(): p for p in (mode, x, y)}
    node = SimpleNamespace(path=lambda: "/stage/krs", parm=parms.get, type=lambda: Kind("karmarendersettings"))
    return node, mode, x, y


@pytest.fixture
def writer(monkeypatch):
    from synapse.server import parm_authored

    def author(parms, values, mode, **kw):
        for parm, value in zip(parms, values):
            parm.set(value)
        return {"observed": values}
    monkeypatch.setattr(parm_authored, "author_parm_write", author)
    return parm_authored


def test_a_locked_render_size_is_opened_and_the_menu_named(writer):
    node, mode, x, y = karma()
    out = parm_write.write(node, [x, y], [1920, 1080])
    assert (x.value, y.value, mode.value) == (1920, 1080, "manual")
    assert out["also_set"] == {"res_mode": "manual (Set Width and Height)"}


@pytest.mark.parametrize("held, side", [("manual", "y"), ("autoheight", "x")])
def test_a_size_the_artist_locked_stays_locked(writer, held, side):
    node, mode, x, y = karma()
    mode.value, mode.pressed = held, 1
    {"x": x, "y": y}[side]._locked = lambda: True
    with pytest.raises(writer.ParmWriteRefused) as said:
        parm_write.write(node, [x, y], [1920, 1080])
    assert (x.value, y.value, mode.value) == (1280, 720, held)
    assert ("Set res_mode" in str(said.value)) is (held != "manual")


def test_a_failed_size_write_puts_the_menu_back(writer, monkeypatch):
    node, mode, x, y = karma()
    monkeypatch.setattr(writer, "author_parm_write", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no")))
    with pytest.raises(RuntimeError):
        parm_write.write(node, [y], [1080])
    assert mode.value == "autoheight"


def test_any_other_locked_parameter_is_refused_by_name_before_a_write(writer):
    node, _mode, x, _y = karma()
    tint = Parm("tint", 1, locked=lambda: True)
    with pytest.raises(writer.ParmWriteRefused, match="tint on /stage/krs is locked"):
        parm_write.write(node, [x, tint], [5, 5])
    assert x.value == 1280 and tint.value == 1


def test_a_menu_reads_and_writes_by_its_name(writer):
    menu = (("detail", "Detail (only once)"), ("point", "Points"))
    run_over = Parm("class", 0, menu, kind="Menu")
    assert parm_write.choice(run_over) == {"choice": "detail (Detail (only once))"}
    assert parm_write.choice(run_over, listed=True)["choices"][1] == "point (Points)"
    node = SimpleNamespace(path=lambda: "/obj/w", type=lambda: Kind("attribwrangle"))
    assert parm_write.write(node, [run_over], [1])["choice"] == "point (Points)"
    assert parm_write.choice(Parm("tx", 1)) == {}
    assert parm_write.choice(Parm("lod", 1, menu)) == {}      # an int with a menu: token or position?


# ── 5. a new light's starting brightness ─────────────────────────────

def held(node, parm="xn__inputsexposure_vya", value=3):
    worker = SimpleNamespace(_messages=[{"role": "user", "content": "add a rim light to the chair"}],
                             _request_scope=SimpleNamespace(covers=lambda path: path == "/stage/rim"))
    return exposure_hold.blocks(worker, "houdini_set_parm", {"node": node, "parm": parm, "value": value})


def test_exposure_goes_on_a_light_this_request_made_and_no_other():
    assert held("/stage/rim") is False
    assert held("/stage/key") is True
    assert held("/stage/rim", "../key/exposure") is True


def test_the_starting_brightness_is_said_once():
    calls = [{"name": "houdini_set_parm", "is_error": False, "result": {"observed": 3},
              "input": {"node": "/stage/rim", "parm": "xn__inputsexposure_vya", "value": 3}}]
    note = exposure_hold.starting_note("Added a rim light.", calls, lambda n: n == "/stage/rim")
    assert "rim Exposure 3" in note
    assert exposure_hold.starting_note("Rim added, Exposure 3.", calls, lambda n: True) == ""
    assert exposure_hold.starting_note("Added.", calls, lambda n: False) == ""


# ── 6. which input ───────────────────────────────────────────────────

def test_an_input_is_known_by_number_name_or_label():
    node = Node(Net(), "copytopoints1", input_names=("source", "target"),
                input_labels=("Geometry to Copy", "Target Points"))
    assert [wiring.input_index(node, w) for w in (1, "1", "target", "Target Points")] == [1] * 4
    assert wiring.input_facts(node, 1) == {"input": "1 target (Target Points)"}
    assert wiring.input_facts(node, 7) == {}
    with pytest.raises(ValueError, match="no input called 'points'. Its inputs: 0 source, 1 target"):
        wiring.input_index(node, "points")


# ── 8. a graph refusal names the node and what is missing ────────────

CUBE = {"id": "a", "type": "cube"}


@pytest.mark.parametrize("nodes, wires, words", [
    ([CUBE, "camera"], [], ["Node 2 in the list is 'camera'", '"type"']),
    ([{"name": "cam", "type": "camera"}], [], ["Node 1", "name 'cam'", '"id"']),
    ([{"id": "cam"}], [], ["Node 'cam' needs a node type"]),
    ([dict(CUBE, parms=[1])], [], ["Node 'a'", "parms must be an object", "[1]"]),
    ([CUBE], ["a"], ["Connection 1 is 'a'", '"from"']),
    ([CUBE], [{"from": "a"}], ["Connection 1 ('a' -> nothing) is missing \"to\""]),
    ([CUBE, {"id": "b", "type": "xform"}], [{"from": "a", "to": "b", "input": "0"}],
     ["Connection 1 ('a' -> 'b')", "input must be a whole number", "'0'"]),
])
def test_each_graph_refusal_names_the_entry_and_the_gap(nodes, wires, words):
    ok, errors, _ = graph.validate_graph(nodes, wires)
    assert not ok and len(errors) == 1
    for word in words:
        assert word in errors[0]


def test_a_loop_names_its_nodes_and_not_what_hangs_below():
    nodes = [{"id": i, "type": "xform"} for i in "abcd"]
    wires = [{"from": f, "to": t, "input": n} for n, (f, t) in enumerate(("ab", "bc", "ca", "cd"))]
    _ok, errors, _ = graph.validate_graph(nodes, wires)
    assert "'a', 'b', 'c'" in errors[0] and "'d'" not in errors[0]


def test_a_typeless_node_with_a_live_name_gets_the_exact_fix():
    _ok, errors, _ = graph.validate_graph([{"id": "cam"}], [], live={"cam": True})
    assert '{"id": "cam", "existing": true, "name": "cam"}' in errors[0]


def test_a_failure_inside_the_build_says_which_node(monkeypatch):
    class Refused(Exception):
        def instanceMessage(self):
            return "Invalid node type name"
    monkeypatch.setattr(graph, "hou", SimpleNamespace(Error=Refused), raising=False)
    named = graph._name_the_step(Refused("The attempted operation failed."), "creating node 'cam' (type 'x')")
    assert isinstance(named, SynapseUserError)
    assert "creating node 'cam' (type 'x'): Invalid node type name" in str(named)
    own = SynapseUserError("already clear")
    assert graph._name_the_step(own, "x") is own


# ── beside the eight ─────────────────────────────────────────────────

def test_a_scene_read_records_no_undo_step():
    seen = []

    @contextlib.contextmanager
    def disabler():
        seen.append("off")
        yield
        seen.append("on")
    with quiet_history(SimpleNamespace(undos=SimpleNamespace(disabler=disabler))):
        seen.append("read")
    assert seen == ["off", "read", "on"]
    with quiet_history(SimpleNamespace()):
        pass


def test_a_claimed_value_after_a_short_order_is_checked():
    """"radius 1.75 please" reads as neither an edit nor a question."""
    said = [{"role": "user", "content": "radius 1.75 please"}]
    assert change_claim("The radius is now 1.75.", said)
    read = said[:0] + [
        {"role": "user", "content": "radius 1.75 please"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "p", "name": "houdini_get_parm",
                                           "input": {"node": "/obj/geo1/sphere1", "parm": "radx"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p", "is_error": False,
                                      "content": json.dumps({"node": "/obj/geo1/sphere1", "parm": "radx",
                                                             "value": 1.75})}]}]
    assert not change_claim("The radius is now 1.75.", read)


# ── from the shot SYNAPSE built without help ─────────────────────────

RUN_OVER = (("detail", "Detail (only once)"), ("primitive", "Primitives"), ("point", "Points"))


def test_a_wrong_menu_word_is_told_the_entries(writer):
    run_over = Parm("class", 2, RUN_OVER, kind="Menu")
    node = SimpleNamespace(path=lambda: "/obj/w", type=lambda: Kind("attribwrangle"))
    with pytest.raises(writer.ParmWriteRefused, match=r"'primitives' is not an entry of class.*primitive \(Primitives\)"):
        parm_write.write(node, [run_over], ["primitives"])
    assert run_over.value == 2
    parm_write.write(node, [run_over], ["primitive"])
    assert run_over.value == "primitive"


@pytest.mark.parametrize("kind, value", [("String", "my own text"), ("Menu", "1"), ("Menu", "$F"), ("Menu", "Points")])
def test_other_words_are_left_to_houdini(writer, kind, value):
    parm = Parm("mode", 0, RUN_OVER, kind=kind)
    assert parm_write._wrong_entry([parm], [value]) is None


def test_a_scripted_menu_is_left_to_houdini_when_written_with_others(writer):
    grid = Parm("family", "box", (("box", "Box"), ("grid", "Grid")), kind="Menu")
    shape = Parm("shape", "cube", (("cube", "Cube"),), kind="Menu")
    assert "not an entry of shape" in parm_write._wrong_entry([grid, shape], ["grid", "tri"])
    template = shape.parmTemplate()  # a menu built by a script: the template names no entries
    template.menuItems, shape.menuItems, shape.menuLabels = lambda: [], lambda: ["cube"], lambda: ["Cube"]
    shape.parmTemplate = lambda: template
    assert parm_write._wrong_entry([grid, shape], ["grid", "tri"]) is None
    assert "not an entry of shape" in parm_write._wrong_entry([shape], ["tri"])


def test_a_short_inspect_still_says_what_a_wrangle_runs_over(monkeypatch):
    from synapse.server import introspection

    def parm(name, value, menu=()):
        p = Parm(name, value, menu, kind="Menu" if menu else "Float")
        p.isAtDefault, p.keyframes = lambda: True, lambda: ()
        p.eval, p.containingFolders, p.isSpare = lambda: value, lambda: (), lambda: False
        p.expression = lambda: ""
        template = p.parmTemplate()
        template.label = lambda: name
        p.parmTemplate = lambda: template
        return p

    def read(*parms):
        by = {p.name(): p for p in parms}
        node = SimpleNamespace(parms=lambda: list(parms), parm=by.get)
        monkeypatch.setattr(introspection, "hou", SimpleNamespace(node=lambda _p: node), raising=False)
        for helper in ("_node_basic", "_connections", "_node_issues"):
            monkeypatch.setattr(introspection, helper, lambda _n: {})
        found = introspection.inspect_node_detail("/x", include_code=False, include_geometry=False, compact=True)
        return str(found["parameters"])

    assert "point (Points)" in read(parm("snippet", ""), parm("class", 2, RUN_OVER))
    assert "Points" not in read(parm("class", 2, RUN_OVER))       # no code on the node
