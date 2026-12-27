"""The vessel and the cut and bevel, built against the 22.0.508 catalogue stand-in.

Nothing here cooks. The profile is drawn by a Python MIRROR of the vessel wrangle: it checks
the arithmetic, not that the VEX compiles or that Houdini draws the same line.
"""
import contextlib
import hashlib
import math
import random
import re

import pytest

from synapse import model
from synapse.model import mesh_check, setups, vex
from synapse.sims import h22_recipes
from test_sims_h22 import CatalogHou, FakeNode, FakeParm


# =========================================================================== stand-in

class _V(tuple):
    def __new__(cls, x, y, z):
        return super().__new__(cls, (float(x), float(y), float(z)))

    def __mul__(self, move):
        return _V(*(a + b for a, b in zip(self, move)))


class _Box:
    def __init__(self, low, high):
        self.low, self.high = low, high

    def minvec(self):
        return self.low

    def maxvec(self):
        return self.high


class _Point:
    def __init__(self, number):
        self._n = number

    def number(self):
        return self._n


class _Prim:
    def __init__(self, kind, points=(), normal=(0.0, 1.0, 0.0)):
        self.kind, self._points, self._normal = kind, points, normal

    def type(self):
        return type("P", (), {"name": lambda s, k=self.kind: k})()

    def points(self):
        return [_Point(n) for n in self._points]

    def isClosed(self):
        return True

    def normal(self):
        return self._normal


#: A box's faces, clockwise from outside as Houdini runs them; corner n has x, y, z at bits 2, 1, 0.
_SIDES = (((0, 1, 3, 2), (-1, 0, 0)), ((4, 6, 7, 5), (1, 0, 0)), ((0, 4, 5, 1), (0, -1, 0)),
          ((2, 3, 7, 6), (0, 1, 0)), ((0, 2, 6, 4), (0, 0, -1)), ((1, 5, 7, 3), (0, 0, 1)))


class _Geo:
    """A box of polygons. ``holed`` drops a face; ``extra`` adds a primitive of that kind."""

    def __init__(self, low, high, kind="Polygon", holed=False, extra=None):
        self.box = _Box(low, high)
        self.xyz = [c for n in range(8) for c in
                    (high[0] if n & 4 else low[0], high[1] if n & 2 else low[1],
                     high[2] if n & 1 else low[2])]
        sides = _SIDES[1:] if holed else _SIDES
        self.prims_ = [_Prim(kind, f, tuple(map(float, n))) for f, n in sides] if kind else []
        if kind != "Polygon":
            self.prims_ = self.prims_[:1]
        if extra:
            self.prims_.append(_Prim(extra))
        self.reads = 0

    def iterPrims(self):
        return iter(self.prims_)

    def prim(self, number):
        return self.prims_[number]

    def boundingBox(self):
        return self.box

    def intrinsicValue(self, name):
        return {"primitivecount": len(self.prims_), "pointcount": 8,
                "vertexcount": sum(len(p._points) for p in self.prims_)}[name]

    def pointFloatAttribValues(self, name):
        self.reads += 1
        return self.xyz

    def findPrimAttrib(self, name):
        return None

    findVertexAttrib = findPointAttrib = findPrimAttrib


def _template(kind):
    def build(name, label, *args, **kwargs):
        return {"name": name, "type": kind, "args": args, "kwargs": kwargs}
    return build


@pytest.fixture
def hou(monkeypatch):
    h = CatalogHou()
    h.steps, h.selection, h.unit = [], [], 1.0

    @contextlib.contextmanager
    def group(label):
        h.steps.append(label)
        yield

    h.undos = type("Undos", (), {"group": staticmethod(group)})()
    h.node = h.registry.get
    h.selectedNodes = lambda: tuple(h.selection)
    h.scaleFromMKS = lambda dims: {"m1": 1.0 / h.unit}[dims]
    h.Vector3 = _V
    h.exprLanguage = type("E", (), {"Hscript": "hscript"})
    h.FloatParmTemplate, h.IntParmTemplate = _template("Float"), _template("Int")
    h.ToggleParmTemplate = _template("Toggle")
    h.MenuParmTemplate = lambda name, label, items, labels, **k: {
        "name": name, "type": "Menu", "menu_tokens": items, "menu_labels": labels, "kwargs": k}

    def destroy(node):
        node._parent._children.remove(node)
        for path in [p for p in h.registry if p == node.path() or p.startswith(node.path() + "/")]:
            del h.registry[path]

    def add_spare(node, spec):
        assert spec["name"] not in node.parms
        node.parms[spec["name"]] = FakeParm(node, spec["name"], spec, 0)

    plain_set_input = FakeNode.setInput

    def set_input(node, index, source):
        most = node.cat.spec(node.type_name)["max_inputs"]
        assert 0 <= index < most, "%s takes %d inputs" % (node.type_name, most)
        assert source.parent() is node.parent()
        plain_set_input(node, index, source)

    def geometry(node):
        if getattr(node, "geo", None) is None:
            raise RuntimeError("not cooked")
        return node.geo

    for name, value in (("destroy", destroy), ("addSpareParmTuple", add_spare),
                        ("setInput", set_input), ("geometry", geometry),
                        ("node", lambda n, child: h.registry.get(n.path() + "/" + child)),
                        ("worldTransform", lambda n: getattr(n, "move", (0, 0, 0))),
                        ("displayNode", lambda n: n.shown)):
        monkeypatch.setattr(FakeNode, name, value, raising=False)
    monkeypatch.setattr(FakeParm, "setExpression",
                        lambda p, text, language: setattr(p, "expression", text), raising=False)
    return h


def artist(hou, name, low=(-1, -1, -1), high=(1, 1, 1), move=(0, 0, 0), kind="Polygon", **mesh):
    obj = hou.obj.createNode("geo", name)
    obj.move = move
    obj.shown = obj.createNode("box", "box1")
    obj.shown.geo = _Geo(low, high, kind, **mesh)
    return obj


def part(hou):
    return [artist(hou, "body", (-2, -1, -1), (2, 1, 1)),
            artist(hou, "pin", (-.2, -2, -.2), (.2, 2, .2)),
            artist(hou, "slot", (-.1, -.5, -.5), (.1, .5, .5), move=(1.9, 0, 0))]


def snapshot(hou, objects):
    return [(n.path(), {k: p.value for k, p in n.parms.items()}, dict(n._inputs),
             getattr(n, "display", None), [c.path() for c in n.children()])
            for o in objects for n in (o, o.shown)]


def children(hou, made):
    return {c.name(): c for c in hou.node(made["home"]).children()}


def build(hou, which):
    if which == "cut_and_bevel":
        hou.selection = part(hou)
    return setups.make(which, hou)


# =========================================================================== building

def test_there_are_two_setups_and_they_are_offered():
    assert model.PROVEN_IN_HOUDINI is True and list(setups.SETUPS) == ["vessel", "cut_and_bevel"]


@pytest.mark.parametrize("which", list(setups.SETUPS))
def test_one_undo_step_and_one_new_object(hou, which):
    made = build(hou, which)
    assert made["home"] == "/obj/" + which and len(hou.steps) == 1
    out = hou.node(made["out"])
    assert out.display is True and out.render is True and out.type_name == "output"


@pytest.mark.parametrize("which", list(setups.SETUPS))
def test_every_expression_reads_a_control_that_exists(hou, which):
    made = build(hou, which)
    controls = hou.node(made["controls"])
    asked = []
    for node in children(hou, made).values():
        parms = list(node.parms.values()) + [p for t in node.tuples.values() for p in t.parms]
        for p in parms:
            asked += re.findall(r'ch\("\.\./CONTROLS/(\w+)"\)', getattr(p, "expression", ""))
        if "snippet" in node.parms:
            asked += re.findall(r'ch[fi]\("\.\./CONTROLS/(\w+)"\)', node.parm("snippet").eval())
    assert asked and set(asked) <= set(controls.parms)


def test_the_vessel_wiring_and_both_switches(hou):
    made = setups.make("vessel", hou, shape="bowl")
    nodes = children(hou, made)
    assert [n.name() for n in nodes["PROFILE_PICK"].inputs()] == ["GLASS_PROFILE", "MY_PROFILE"]
    assert [n.name() for n in nodes["GLASS_TURN"].inputs()] == ["PROFILE_PICK"]
    assert [n.name() for n in nodes["LIQUID_PICK"].inputs()] == ["BOTH", "GLASS_NAME"]
    assert [n.name() for n in nodes["BOTH"].inputs()] == ["GLASS_NAME", "LIQUID_NAME"]
    assert nodes["GLASS_TURN"].type_name == "revolve::2.0"
    assert nodes["MY_PROFILE"].parm("objpath1").eval() == ""
    assert nodes["CONTROLS"].parm("shape").evalAsString() == "2"
    assert nodes["CONTROLS"].parm("use_my_profile").eval() == 0
    glass, liquid = (nodes[n].parm("snippet").eval() for n in ("GLASS_PROFILE", "LIQUID_PROFILE"))
    assert "int PART = 0;" in glass and "int PART = 1;" in liquid
    assert glass.replace("int PART = 0;", "int PART = 1;") == liquid


def test_the_cut_reads_the_artists_objects_and_changes_none(hou):
    picked = part(hou)
    before = snapshot(hou, picked)
    made = setups.make("cut_and_bevel", hou, selected=picked[::-1])
    assert snapshot(hou, picked) == before
    nodes = children(hou, made)
    assert nodes["BODY"].parm("objpath1").eval() == "/obj/body" and made["body"] == "/obj/body"
    assert sorted(nodes[n].parm("objpath1").eval() for n in ("CUTTER_1", "CUTTER_2")) == [
        "/obj/pin", "/obj/slot"]
    assert nodes["BODY"].parm("xformtype").evalAsString() == "local"
    assert [n.name() for n in nodes["CUT"].inputs()] == ["BODY", "CUTTERS"]
    assert nodes["CUT"].parm("booleanop").evalAsString() == "subtract"
    assert nodes["BEVEL"].type_name == "polybevel::3.0"
    assert [n.name() for n in nodes["SHADE"].inputs()] == ["BEVEL_PICK"]


def test_a_named_body_is_used_over_the_biggest(hou):
    body, pin, _slot = part(hou)
    made = setups.make("cut_and_bevel", hou, selected=[body, pin], body=pin)
    assert made["body"] == "/obj/pin" and made["cutters"] == ["/obj/body"]
    assert "the one you named" in setups.words("cut_and_bevel", made)


@pytest.mark.parametrize("which", list(setups.SETUPS))
def test_a_failed_step_removes_the_object(hou, monkeypatch, which):
    plain = h22_recipes.create

    def breaking(parent, base, *a):
        if base == "normal":
            raise h22_recipes.ParmMissingError("no such parm")
        return plain(parent, base, *a)

    monkeypatch.setattr(h22_recipes, "create", breaking)
    with pytest.raises(h22_recipes.ParmMissingError):
        build(hou, which)
    assert which not in [c.name() for c in hou.obj.children()]


# =========================================================================== refusals

def refused(hou, selected, match):
    before = len(hou.obj.children())
    with pytest.raises(setups.Refused, match=match):
        setups.make("cut_and_bevel", hou, selected=selected)
    assert len(hou.obj.children()) == before and hou.steps == []


def test_one_object_is_not_enough(hou):
    refused(hou, [], "at least one cutter")
    refused(hou, [artist(hou, "a")], "at least one cutter")


def test_the_same_object_twice(hou):
    a = artist(hou, "a")
    refused(hou, [a, a], "picked twice")
    refused(hou, [a, a.shown], "picked twice")


@pytest.mark.parametrize("kind", ["", "Volume"])
def test_no_polygons(hou, kind):
    refused(hou, [artist(hou, "a"), artist(hou, "b", kind=kind)], "/obj/b has no polygons")


@pytest.mark.parametrize("bad", [0, 1])
def test_a_body_or_cutter_that_cannot_be_read(hou, bad):
    picked = [artist(hou, "a", (-2, -2, -2), (2, 2, 2)), artist(hou, "b")]
    picked[bad].shown.geo = None
    refused(hou, picked, "couldn't read /obj/" + "ab"[bad])


def test_an_object_with_nothing_to_show_cannot_be_read(hou):
    empty = hou.obj.createNode("geo", "empty")
    empty.shown = None
    refused(hou, [artist(hou, "a"), empty], "no geometry")


def test_bounds_that_do_not_touch_are_said(hou):
    far = artist(hou, "far", move=(10, 0, 0))
    refused(hou, [artist(hou, "a", (-2, -2, -2), (2, 2, 2)), far], "bounds don't touch")


def test_bounds_that_only_meet_are_allowed(hou):
    made = setups.make("cut_and_bevel", hou, selected=[
        artist(hou, "a", (-2, -2, -2), (2, 2, 2)), artist(hou, "b", move=(3, 0, 0))])
    assert made["cutters"] == ["/obj/b"]


def test_an_unknown_shape_is_refused(hou):
    with pytest.raises(setups.Refused, match="glass, a bottle or a bowl"):
        setups.make("vessel", hou, shape="teapot")
    assert hou.obj.children() == []


def test_two_objects_of_like_size_are_asked_about(hou):
    big = artist(hou, "crate", (-2, -1, -1), (2, 1, 1))
    other = artist(hou, "lid", (-1.5, -1, -1), (1.5, 1, 1))
    refused(hou, [big, other, artist(hou, "pin", (-.1, -2, -.1), (.1, 2, .1))],
            "Which one is the body: /obj/crate or /obj/lid")
    made = setups.make("cut_and_bevel", hou, selected=[big, other], body=other)
    assert made["body"] == "/obj/lid"


def test_four_times_the_next_is_enough_to_be_the_body(hou):
    big = artist(hou, "big", (0, 0, 0), (4, 1, 1))
    made = setups.make("cut_and_bevel", hou,
                       selected=[artist(hou, "small", (0, 0, 0), (1, 1, 1)), big])
    assert made["body"] == "/obj/big"


def solid(hou):
    return artist(hou, "body", (-2, -2, -2), (2, 2, 2))


def test_an_open_object_is_refused_by_name(hou):
    refused(hou, [solid(hou), artist(hou, "cup", holed=True)], "/obj/cup has open edges")


def test_an_open_body_is_refused(hou):
    body = artist(hou, "shell", (-2, -2, -2), (2, 2, 2), holed=True)
    refused(hou, [body, artist(hou, "b")], "/obj/shell has open edges")


@pytest.mark.parametrize("extra", ["Volume", "BezierCurve", "PackedGeometry", "Sphere"])
def test_mixed_primitive_types_are_refused_by_name(hou, extra):
    refused(hou, [solid(hou), artist(hou, "mix", extra=extra)], "/obj/mix .*Not read")


def test_each_object_is_read_once_and_nothing_is_said_when_all_were_checked(hou):
    picked = part(hou)
    made = setups.make("cut_and_bevel", hou, selected=picked)
    assert [o.shown.geo.reads for o in picked] == [1, 1, 1]
    assert made["unchecked"] == []


def test_over_the_face_budget_is_said_to_be_unchecked(hou, monkeypatch):
    monkeypatch.setattr(setups, "CHECK_FACES", 3)
    made = setups.make("cut_and_bevel", hou, selected=[solid(hou), artist(hou, "b", holed=True)])
    assert made["unchecked"] == ["/obj/body", "/obj/b"]
    assert "/obj/b was not checked for open edges" in setups.words("cut_and_bevel", made)


def test_a_picked_surface_node_is_merged_as_picked(hou):
    a, b = solid(hou), artist(hou, "b")
    made = setups.make("cut_and_bevel", hou, selected=[a, b.shown])
    assert children(hou, made)["CUTTER_1"].parm("objpath1").eval() == "/obj/b/box1"


# =========================================================================== which edges

def test_a_render_node_that_is_not_the_displayed_one_does_not_change_the_cut(hou, monkeypatch):
    objects = part(hou)
    monkeypatch.setattr(FakeNode, "renderNode", lambda n: hou.node("/obj"), raising=False)
    made = setups.make("cut_and_bevel", hou, selected=objects)
    body = [n for n in objects if n.path() == made["body"]][0]
    assert hou.node(made["home"] + "/BODY").parm("objpath1").eval() == body.displayNode().path()


def test_the_bevel_takes_the_seam_edges_unless_all_hard_edges_is_on(hou):
    made = build(hou, "cut_and_bevel")
    nodes = children(hou, made)
    cut = nodes["CUT"]
    assert cut.parm("generateabseams").eval() == 1 and cut.parm("useabseamedges").eval() == 1
    assert cut.parm("abseamedges").eval() == "abseams"
    assert nodes["CONTROLS"].parm("bevel_all_hard_edges").eval() == 0
    pick = 'ifs(ch("../CONTROLS/bevel_all_hard_edges"), "hard", "abseams")'
    assert nodes["BEVEL"].parm("group").expression == pick
    assert nodes["BEVEL"].parm("grouptype").evalAsString() == "edges"


def test_no_edges_to_bevel_goes_around_the_bevel(hou):
    made = build(hou, "cut_and_bevel")
    nodes = children(hou, made)
    count = nodes["BEVEL_EDGES"]
    assert [n.name() for n in count.inputs()] == ["HARD_EDGES"]
    assert count.parm("group1").expression == nodes["BEVEL"].parm("group").expression
    assert count.parm("totype1").evalAsString() == "points"
    assert count.parm("newname1").eval() == "to_bevel" and count.parm("preserve1").eval() == 1
    assert [n.name() for n in nodes["BEVEL"].inputs()] == ["BEVEL_EDGES"]
    assert [n.name() for n in nodes["BEVEL_PICK"].inputs()] == ["BEVEL_EDGES", "TINY_PICK"]
    assert nodes["BEVEL_PICK"].parm("input").expression == (
        'npointsgroup("../BEVEL_EDGES", "to_bevel") > 0')


@pytest.mark.parametrize("points, said", [(0, True), (8, False)])
def test_the_words_say_when_no_edge_was_found(hou, monkeypatch, points, said):
    group = type("G", (), {"points": lambda s: [0] * points})()
    plain = FakeNode.geometry

    def geometry(node):
        if node.name() != "BEVEL_EDGES":
            return plain(node)
        return type("Geo", (), {"findPointGroup": lambda s, name: group if points else None})()

    monkeypatch.setattr(FakeNode, "geometry", geometry)
    text = setups.words("cut_and_bevel", build(hou, "cut_and_bevel"))
    assert ("nothing is beveled" in text) is said


def test_faces_the_bevel_shrinks_to_a_point_are_closed_up(hou):
    nodes = children(hou, build(hou, "cut_and_bevel"))
    tiny, close, pick = nodes["TINY_FACES"], nodes["CLOSE_TINY"], nodes["TINY_PICK"]
    assert tiny.parm("class").evalAsString() == "primitive"
    text = tiny.parm("snippet").eval()
    assert '0.01 * chf("../CONTROLS/bevel_size")' in text and "%%" not in text and "% len(pts)" in text
    assert [n.name() for n in tiny.inputs()] == ["BEVEL"]
    assert [n.name() for n in close.inputs()] == ["TINY_FACES"]
    assert [n.name() for n in pick.inputs()] == ["TINY_FACES", "CLOSE_TINY"]
    # only points of the shrunken faces move, and only to each other
    assert close.parm("querygroup").eval() == "tiny"
    assert close.parm("usetargetgroup").eval() == 0  # on, nothing moved in 22.0.508
    assert close.parm("tol3d").expression == '0.01*ch("../CONTROLS/bevel_size")'
    assert pick.parm("input").expression == 'npointsgroup("../TINY_FACES", "tiny") > 0'


def test_the_wrangle_takes_no_component_straight_from_an_array_item():
    assert not re.search(r"\w\[[^\]\n]*\]\.[xyz]\b", vex.VESSEL_PROFILE)


# =========================================================================== sizes and words

@pytest.mark.parametrize("unit, tall", [(1.0, .14), (.01, 14.0), (.1, 1.4)])
def test_default_sizes_follow_the_scene_unit(hou, unit, tall):
    hou.unit = unit
    made = setups.make("vessel", hou)
    controls = hou.node(made["controls"])
    assert controls.parm("height").eval() == pytest.approx(tall)
    assert controls.parm("width").eval() == pytest.approx(.57 * tall)
    assert controls.parm("base").eval() == pytest.approx(4 * .03 * .57 * tall)


def test_a_selection_places_the_vessel_but_does_not_size_it(hou):
    hou.unit = .01
    table = artist(hou, "table", (-60, 0, -30), (60, 75, 30), move=(10, 5, 7))
    hou.selection = [table]
    made = setups.make("vessel", hou)
    assert made["height"] == pytest.approx(14) and made["size_from"] is None
    home = hou.node(made["home"])
    at = [home.parm(n).eval() for n in ("tx", "ty", "tz")]
    assert at == [pytest.approx(70 + made["width"]), 5, 7]
    said = setups.words("vessel", made)
    assert "a usual size" in said and "beside /obj/table" in said


def test_match_height_takes_the_height_of_the_selection(hou):
    hou.unit = .01
    hou.selection = [artist(hou, "rough", (-3, 0, -3), (3, 20, 3))]
    made = setups.make("vessel", hou, shape="bottle", match_height=True)
    assert made["height"] == 20 and made["width"] == 5 and made["size_from"] == "/obj/rough"
    assert hou.node(made["home"]).parm("tx").eval() == 3 + 5
    assert "the height of /obj/rough" in setups.words("vessel", made)


def test_match_height_with_nothing_selected_says_so(hou):
    made = setups.make("vessel", hou, match_height=True)
    assert made["height"] == pytest.approx(.14)
    assert "Nothing is selected" in setups.words("vessel", made)


def test_the_bevel_is_small_against_body_and_cutter():
    assert setups.bevel_size([4, 2, 2], [[.4, 4, .4]]) == pytest.approx(.016)
    assert setups.bevel_size([4, 2, 2], [[.4, 4, .4], [.05, 1, 1]]) == pytest.approx(.004)


@pytest.mark.parametrize("which", list(setups.SETUPS))
def test_the_words_say_what_was_chosen_and_that_nothing_was_checked(hou, which, monkeypatch):
    def broken(geometry, *a):
        raise RuntimeError("no check")

    monkeypatch.setattr(mesh_check, "check_model", broken)
    said = setups.words(which, build(hou, which))
    assert "SYNAPSE chose" in said and "has not been checked" in said
    assert "built in /obj/" + which in said and "—" not in said
    if which == "vessel":
        assert "full wall section" in said and "No liquid" in said


def test_the_check_runs_on_the_cooked_output_and_its_lines_are_used(hou, monkeypatch):
    seen = []
    monkeypatch.setattr(mesh_check, "check_model", lambda geo, budget, hou: seen.append(geo) or {
        "read": "Read 6 faces.", "passed": ["No open edges."], "failed": ["1 sliver."],
        "unsure": [], "notes": ["Open: 4 open edges."], "not_checked": ["UV overlap."]})
    monkeypatch.setattr(FakeNode, "cook", lambda n: setattr(n, "geo", "cooked"), raising=False)
    made = setups.make("vessel", hou)
    said = setups.words("vessel", made)
    assert seen == ["cooked"] and "has not been checked" not in said
    for line in ("Read 6 faces.", "Failed: 1 sliver.", "Passed: No open edges.", "Noted: Open: 4 open edges.",
                 "Not checked: UV overlap."):
        assert line in said


class _Face:
    """One flat face of area 1 at height 1, its normal up (outward) or down."""

    def __init__(self, up):
        self.up = up

    def vertices(self):
        point = type("Pt", (), {"position": lambda s: (0.0, 1.0, 0.0)})()
        return [type("Vx", (), {"point": lambda s: point})()]

    def normal(self):
        return (0.0, 1.0 if self.up else -1.0, 0.0)

    def intrinsicValue(self, name):
        assert name == "measuredarea"
        return 1.0


@pytest.mark.parametrize("up, facing, flipped", [(True, "outward", 0), (False, "reversed", 1)])
def test_inward_faces_reverse_both_revolves(hou, monkeypatch, up, facing, flipped):
    geo = type("G", (), {"prims": lambda s: [_Face(up)]})()
    monkeypatch.setattr(FakeNode, "geometry", lambda n: geo)
    made = setups.make("vessel", hou)
    nodes = children(hou, made)
    assert made["facing"] == facing
    assert [nodes[n].parm("reversecrosssections").eval()
            for n in ("GLASS_TURN", "LIQUID_TURN")] == [flipped, flipped]


# =========================================================================== profile MIRROR
# A line for line mirror, in Python, of vex.VESSEL_PROFILE. Change one, change the other.

MIRRORED = "f39804428232d46a74c4202bc523bbf945422d7a405770799bf4b71a73528df9"


def test_the_wrangle_is_the_one_the_mirror_copies():
    assert hashlib.sha256(vex.VESSEL_PROFILE.encode()).hexdigest() == MIRRORED


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def mul(a, s):
    return (a[0] * s, a[1] * s)


def unit(a):
    n = math.hypot(*a) or 1.0
    return (a[0] / n, a[1] / n)


def bend(c, i):
    a, b = unit(sub(c[i], c[i - 1])), unit(sub(c[i + 1], c[i]))
    return a, b, math.acos(max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1])))


def turn_side(c, i):
    a, b = sub(c[i], c[i - 1]), sub(c[i + 1], c[i])
    return 1.0 if a[0] * b[1] - a[1] * b[0] > 0 else -1.0


def limit_arcs(c, rad):
    for i in range(1, len(c) - 1):
        turn = bend(c, i)[2]
        room = .45 * min(math.dist(c[i], c[i - 1]), math.dist(c[i + 1], c[i]))
        rad[i] = min(rad[i], room / max(math.tan(turn / 2), 1e-6))


def rounded(c, rad):
    out = [c[0]]
    for i in range(1, len(c) - 1):
        a, _b, turn = bend(c, i)
        room = .49 * min(math.dist(c[i], c[i - 1]), math.dist(c[i + 1], c[i]))
        r = min(rad[i], room / max(math.tan(turn / 2), 1e-6))
        if turn < .01 or r <= 0:
            out.append(c[i])
            continue
        side = turn_side(c, i)
        inward = (-a[1] * side, a[0] * side)
        mid = add(sub(c[i], mul(a, r * math.tan(turn / 2))), mul(inward, r))
        steps = max(2, math.ceil(turn / math.radians(7.5)))
        for k in range(steps + 1):
            w = turn * k / steps
            out.append(add(sub(mid, mul(inward, r * math.cos(w))), mul(a, r * math.sin(w))))
    return out + [c[-1]]


def inset(c, rad, d, f):
    oc, orad, pp, pd = [(0.0, f)], [0.0], (0.0, f), (1.0, 0.0)
    for i in range(1, len(c) - 1):
        way = unit(sub(c[i + 1], c[i]))
        p = add(c[i], mul((-way[1], way[0]), d))
        den = pd[0] * way[1] - pd[1] * way[0]
        s = ((p[0] - pp[0]) * way[1] - (p[1] - pp[1]) * way[0]) / den
        oc.append(add(pp, mul(pd, s)))
        orad.append(max(rad[i] - d if den > 0 else rad[i] + d, 0.0))
        pp, pd = p, way
    last = unit(sub(c[-1], c[-2]))
    oc.append(add(c[-1], mul((-last[1], last[0]), d)))
    orad.append(0.0)
    return oc, orad


def profile(shape, H, width, neck, wall, base, fill, part):
    R, neck, fill = width / 2, neck / 2, max(.1, min(.92, fill))
    mouth = min(neck, .8 * R) if shape == 1 else R
    t = min(wall, min(.3 * mouth, .1 * H))
    b = max(t, min(.25 * H, base))
    over = .1 * t
    c, rad = [(0.0, 0.0)], [0.0]
    if shape == 1:
        c += [(R, 0.0), (R, .6 * H), (mouth, .76 * H)]
        rad += [max(.12 * R, 2 * t), .9 * R, .9 * R]
    elif shape == 2:
        c += [(.42 * R, 0.0), (.86 * R, .36 * H)]
        rad += [.35 * R, 1.5 * R]
    else:
        c += [(.86 * R, 0.0)]
        rad += [max(.1 * R, 2 * t)]
    nc = len(c)
    lipmid = (mouth - .5 * t, H - .5 * t)
    end = add(lipmid, (.5 * t, 0.0))
    for _ in range(8):
        up = unit(sub(end, c[nc - 1]))
        end = add(lipmid, mul((up[1], -up[0]), .5 * t))
    c.append(end)
    rad.append(0.0)
    ic, irad = inset(c, rad, t, b)
    irad[1] = max(irad[1], t)
    limit_arcs(c, rad)
    limit_arcs(ic, irad)
    for i in range(1, nc):
        if turn_side(c, i) > 0:
            rad[i] = min(rad[i], irad[i] + t)
        else:
            irad[i] = min(irad[i], rad[i] + t)
    if part == 0:
        outer = rounded(c, rad)
        if shape == 1:
            top = outer.pop()
            for k in range(13):
                u = k / 12
                s = math.sin(u * math.pi)
                outer.append((mouth + .8 * t * s * s, H * (.9 + .05 * u)))
            outer.append(top)
        inner = rounded(ic, irad)
        side = unit(sub(end, lipmid))
        above = (-side[1], side[0])
        lip = [add(lipmid, mul(add(mul(side, math.cos(math.pi * k / 12)),
                                   mul(above, math.sin(math.pi * k / 12))), .5 * t))
               for k in range(1, 12)]
        path = outer + lip + inner[::-1]
    else:
        lc, lrad = inset(c, rad, t - over, b - over)
        for i in range(1, nc):
            lrad[i] = max(irad[i] + turn_side(ic, i) * over, 0.0)
        body = rounded(lc, lrad)
        level = b + fill * (H - b)
        i, path = 0, []
        while i < len(body) and body[i][1] < level:
            path.append(body[i])
            i += 1
        lo, hi = body[i - 1], body[i]
        edge = lo[0] + (hi[0] - lo[0]) * (level - lo[1]) / (hi[1] - lo[1])
        mw = .12 * edge
        mh = min(.3 * mw, .2 * fill * (H - b))
        for k in range(7):
            u = 1 - k / 6
            path.append((edge - mw * (1 - u), level - mh * (1 - u * u)))
        path.append((0.0, level - mh))
    out = [path[0]]
    for p in path[1:]:
        if math.dist(out[-1], p) >= 1e-5 * H:
            out.append(p)
    return out, t


def crosses(line):
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    spans = list(zip(line, line[1:]))
    for i, (a, b) in enumerate(spans):
        for c, d in spans[i + 2:]:
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return True
    return False


@pytest.mark.parametrize("seed", range(3))
def test_mirror_profile_runs_axis_to_axis_without_crossing_over_random_sizes(seed):
    rng = random.Random(seed)
    for _ in range(80):
        shape = rng.randrange(3)
        H = 10 ** rng.uniform(-2, 2)
        D = H * (rng.uniform(.2, 3) if shape != 1 else rng.uniform(.2, .6))
        sizes = (shape, H, D, D * rng.uniform(.15, .8), D * rng.uniform(.005, .12),
                 rng.uniform(0, .3) * H, rng.uniform(.1, .92))
        for piece in (0, 1):
            line, t = profile(*sizes, piece)
            assert abs(line[0][0]) < 1e-9 * H and abs(line[-1][0]) < 1e-9 * H, sizes
            assert all(x >= -1e-9 * H and -1e-9 * H <= y <= H * (1 + 1e-9) for x, y in line), sizes
            if piece == 0:
                assert max(y for _x, y in line) == pytest.approx(H, rel=1e-3), sizes
                assert not crosses(line), sizes


@pytest.mark.parametrize("shape", sorted(setups.SHAPES))
def test_mirror_default_vessels_hold_their_wall_and_base(shape):
    r = setups.SHAPES[shape]
    H = r["height"]
    D = r["width"] * H
    wall = r["wall"] * D
    line, t = profile(r["index"], H, D, r["neck"] * D, wall, r["base"] * wall, setups.FILL, 0)
    assert t == pytest.approx(wall) and not crosses(line)
    assert min(y for x, y in line[-1:]) == pytest.approx(r["base"] * wall)
