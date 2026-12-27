"""Fur setup against the 22.0.508 catalogue stand-in. Nothing here runs Houdini."""
from __future__ import annotations

import contextlib
import copy
import math
import re
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.core import undo_record  # noqa: E402
from synapse.groom import PROVEN_IN_HOUDINI, setups  # noqa: E402
from synapse.sims import h22_recipes as R  # noqa: E402
from test_sims_h22 import CatalogHou, FakeNode, FakeParm, FakeParmTuple  # noqa: E402

BUILD = setups.SETUPS["fur_on_mesh"][1]


# --------------------------------------------------------------------------- the stand-in


class Prim:
    def __init__(self, area, kind="Polygon", closed=True):
        self.area, self.kind, self.closed = area, kind, closed


class Geo:
    """Cooked geometry. It has no per-face access, so a loop over the faces fails here."""

    faces_measured = False                          # set once the setup's own node has run

    def __init__(self, size=(2.0, 2.0, 2.0), area=24.0, prims=None, points=(), vertex=(), prim=(),
                 npoints=8):
        self.size, self.npoints = size, npoints
        self._prims = [Prim(area / 6) for _ in range(6)] if prims is None else prims
        self.points, self.verts, self.prim_attribs = points, vertex, prim

    def intrinsicValue(self, name):
        return {"pointcount": self.npoints, "primitivecount": len(self._prims)}[name]

    def countPrimType(self, kind):
        return sum(p.kind == kind for p in self._prims)

    def primFloatAttribValues(self, name):
        assert self.faces_measured and name == "fur_area"
        return tuple(p.area for p in self._prims)

    def primIntAttribValues(self, name):
        assert self.faces_measured and name == "fur_open"
        return tuple(int(not p.closed) for p in self._prims)

    def boundingBox(self):
        return types.SimpleNamespace(sizevec=lambda: self.size)

    def findPointAttrib(self, name):
        return name if name in self.points else None

    def findVertexAttrib(self, name):
        return name if name in self.verts else None

    def findPrimAttrib(self, name):
        return name if name in self.prim_attribs else None


class FurParm(FakeParm):
    expression = None

    def set(self, v):
        if self.spec["type"] == "Ramp":
            self.value = v
        else:
            super().set(v)

    def setExpression(self, text, language):
        assert not self.keyed, "keys would win over the expression"
        self.expression = text


class FurNode(FakeNode):
    def __init__(self, hou, cat, type_name, name, parent, spec):
        super().__init__(hou, cat, type_name, name, parent, spec)
        self.spec = spec or {}
        for parm in self.parms.values():
            parm.__class__ = FurParm
        for group in self.tuples.values():
            for parm in group.parms:
                parm.__class__ = FurParm
        if type_name == "timeshift":
            self.parms["frame"].keyed = True       # a new Time Shift holds $F

    def createNode(self, type_name, name):
        if type_name == self.hou.fail_on:
            raise RuntimeError("step failed")
        cat = self.childTypeCategory()
        if type_name not in cat.nodeTypes():
            raise RuntimeError(f"invalid node type {type_name!r}")
        assert name not in [n.name() for n in self._children], name
        node = FurNode(self.hou, cat, type_name, name, self, cat.spec(type_name))
        self._children.append(node)
        return node

    def parm(self, name):
        parm = super().parm(name)
        if parm is not None:
            parm.__class__ = FurParm
        return parm

    def setInput(self, index, node):
        assert node is not None
        assert index < self.spec["max_inputs"], f"{self.type_name} has no input {index}"
        super().setInput(index, node)

    def addSpareParmTuple(self, template):
        name, values = template.name, template.values
        names = [name] if len(values) == 1 else [name + c for c in "xyz"]
        parms = []
        for part, value in zip(names, values):
            parm = FurParm(self, part, {"type": template.kind, "name": part}, value)
            self.parms[part] = parm
            parms.append(parm)
        self.tuples[name] = FakeParmTuple(name, parms)

    def parmTuple(self, name):
        for rx, spec in self.multi:
            count = int(spec.get("num_components") or 1)
            if count > 1 and rx.match(name) and name not in self.tuples:
                self.tuples[name] = FakeParmTuple(name, [
                    FurParm(self, "%s_%d" % (name, i), dict(spec, num_components=1), value)
                    for i, value in enumerate(spec["default"])])
        return super().parmTuple(name)

    def node(self, path):
        return self.hou.node(path) if path else None

    def displayNode(self):
        """An object's display SOP. A SOP answers None, as it does in Houdini."""
        if self.type().category().name() == "Sop":
            return None
        return next((n for n in self._children if getattr(n, "display", False)), None)

    def upstream(self):
        found = [self]
        for node in found:
            found += [n for n in node.inputs() if n not in found]
        return found

    def geometry(self):
        """Cooks as Houdini would: a wrangle that reads a missing control fails."""
        assert self.type().category().name() == "Sop", "an object has no geometry()"
        nodes = self.upstream()
        for node in nodes:
            if node.type_name != "attribwrangle":
                continue
            code = node.parm("snippet").eval()
            for name in re.findall(r"CONTROLS/(\w+)", code):
                if node._parent.hou.node(self._parent.path() + "/CONTROLS").parmTuple(name) is None:
                    raise RuntimeError("%s: no channel %s" % (node.path(), name))
        held = any(n.type_name == "timeshift" for n in nodes)
        geo = copy.copy(self.hou.rest_geo if held else self.hou.cooked)
        geo.faces_measured = any("fur_area" in n.parm("snippet").eval() for n in nodes
                                 if n.type_name == "attribwrangle")
        return geo

    def destroy(self):
        self._parent._children.remove(self)
        self.hou.destroyed.append(self.path())


def _template(kind):
    def make(name, label, num=1, default_value=(), **_range):
        if kind == "Toggle":
            values = (int(default_value),)
        else:
            values = tuple(default_value)
            assert len(values) == num
        return types.SimpleNamespace(name=name, kind=kind, values=values)

    if kind == "Toggle":
        return lambda name, label, default_value=False: make(name, label, default_value=default_value)
    return make


class FurHou(CatalogHou):
    FloatParmTemplate = staticmethod(_template("Float"))
    IntParmTemplate = staticmethod(_template("Int"))
    ToggleParmTemplate = staticmethod(_template("Toggle"))
    rampBasis = types.SimpleNamespace(Linear="linear")
    exprLanguage = types.SimpleNamespace(Hscript="hscript")

    primType = types.SimpleNamespace(**{k: k for k in (
        "Polygon", "PackedPrim", "PackedGeometry", "PackedFragment", "AlembicRef", "Agent")})

    def __init__(self, geo=None, fail_on=None, start=1.0, rest_geo=None):
        super().__init__()
        self.obj = FurNode(self, self.cats["Object"], "subnet", "obj", None, {"parms": []})
        self.cooked, self.fail_on, self.destroyed, self.undo_steps = geo or Geo(), fail_on, [], []
        self.rest_geo = rest_geo or self.cooked
        self.playbar = types.SimpleNamespace(playbackRange=lambda: (start, 240.0))
        self.undos = types.SimpleNamespace(group=self._undo)
        owner = self.obj.createNode("geo", "creature")
        self.mesh = owner.createNode("null", "OUT")
        self.mesh.setDisplayFlag(True)
        self.selection = [self.mesh]

    @contextlib.contextmanager
    def _undo(self, label):
        self.undo_steps.append(label)
        yield

    def Ramp(self, bases, keys, values):
        assert len(bases) == len(keys) == len(values)
        return types.SimpleNamespace(keys=keys, values=values)

    def selectedNodes(self):
        return tuple(self.selection)

    def node(self, path):
        return self.obj if path == "/obj" else self.registry.get(path)

    def frame(self):
        return 40.0


def _make(hou, **kw):
    return setups.make("fur_on_mesh", hou, **kw)


def _built(geo=None, **kw):
    hou = FurHou(geo, **kw)
    made = _make(hou)
    home = hou.node(made["home"])
    return hou, made, {n.name(): n for n in home.children()}


def _control(nodes, name):
    return nodes["CONTROLS"].parm(name).eval()


def _wired(node):
    return [n.name() for n in node.inputs()]


# --------------------------------------------------------------------------- building


def test_it_is_offered_now_that_it_passed_in_houdini():
    assert PROVEN_IN_HOUDINI is True


def test_types_parms_and_wiring():
    hou, made, nodes = _built()
    kinds = {name: n.type().name() for name, n in nodes.items()}
    assert kinds["dense"] == "hairgen::2.0"
    assert kinds["clump"] == "hairclump::2.0"
    assert kinds["follow_mesh"] == "guidedeform::2.0"
    assert kinds["guide_roots"] == "scatter::2.0"
    assert [k for k in kinds.values()].count("hairclump::2.0") == 1
    assert _wired(nodes["dense"]) == ["SKIN", "guide_pick"]
    assert _wired(nodes["guide_pick"]) == ["painted_length", "my_guides_skin"]
    assert _wired(nodes["my_guides_skin"]) == ["my_guides_rest", "SKIN"]
    assert _wired(nodes["fine_hair"]) == ["frizz"] and _wired(nodes["fur_rest"]) == ["fine_hair"]
    assert _wired(nodes["painted_length"]) == ["guides", "SKIN"]
    assert _wired(nodes["clump"]) == ["dense", "SKIN"]
    assert _wired(nodes["follow_mesh"]) == ["fur_rest", "SKIN", "skin_now"]
    assert _wired(nodes["skin_now"]) == ["live_normals", "SKIN"]
    assert _wired(nodes["FUR"]) == ["follow_mesh"]
    assert nodes["follow_mesh"].parm("deformmethod").evalAsString() == "surfacedeform"
    assert nodes["FUR"].display and nodes["FUR"].render
    assert made["output"] == nodes["FUR"].path() and made["skin"] == nodes["skin_now"].path()


def test_painted_length_and_density_use_node_overrides():
    _hou, _made, nodes = _built()
    dense, lengths = nodes["dense"], nodes["painted_length"]
    assert dense.parm("densityoverride").evalAsString() == "skinattrib"
    assert dense.parm("densityattrib").eval() == "density"
    assert lengths.parm("op1").evalAsString() == "setlength"
    assert lengths.parm("setlength_mode1").evalAsString() == "multiply"
    assert lengths.parm("setlength_scalefactoroverride1").evalAsString() == "skinattrib"
    assert lengths.parm("setlength_scalefactorattrib1").eval() == "length"


def _code(nodes, name):
    return nodes[name].parm("snippet").eval()


def test_each_unpainted_mask_is_its_own_node():
    _hou, made, nodes = _built()
    assert "f@density =" in _code(nodes, "DENSITY_MASK") and "f@length" not in _code(nodes, "DENSITY_MASK")
    assert "f@length =" in _code(nodes, "LENGTH_MASK") and "f@density" not in _code(nodes, "LENGTH_MASK")
    assert _wired(nodes["DENSITY_MASK"]) == ["store_rest"]
    assert _wired(nodes["LENGTH_MASK"]) == ["DENSITY_MASK"]
    assert _wired(nodes["bare_skin"]) == ["LENGTH_MASK"]
    text = setups.words("fur_on_mesh", made)
    assert 'no "density" attribute on its points' in text
    assert text.count("Attribute Paint") == 2


@pytest.mark.parametrize("painted, mask, absent", [
    ("density", "LENGTH_MASK", "DENSITY_MASK"), ("length", "DENSITY_MASK", "LENGTH_MASK")])
def test_one_painted_attribute_is_left_alone(painted, mask, absent):
    _hou, made, nodes = _built(Geo(points=(painted,)))
    assert mask in nodes and absent not in nodes
    assert "your painted " + painted in setups.words("fur_on_mesh", made)
    assert painted not in nodes["clean_attribs"].parm("ptdel").eval()
    assert _control(nodes, "breakup") == 0.5


def test_both_painted_means_no_mask_step():
    _hou, _made, nodes = _built(Geo(points=("density", "length")))
    assert not {"DENSITY_MASK", "LENGTH_MASK"} & set(nodes)
    assert _wired(nodes["bare_skin"]) == ["store_rest"]
    assert nodes["CONTROLS"].parm("breakup") is None


@pytest.mark.parametrize("points", [(), ("density",), ("length",), ("density", "length")])
def test_no_hair_where_length_is_zero(points):
    _hou, _made, nodes = _built(Geo(points=points))
    assert _wired(nodes["SKIN"]) == ["bare_skin"]
    code = _code(nodes, "bare_skin")
    assert 'haspointattrib(0, "length") && f@length <= 0) d = 0;' in code and "f@density = d;" in code
    assert '"density") ? f@density : 1' in code          # a deleted mask node counts as full
    assert nodes["bare_skin"].parm("class").evalAsString() == "point"


def test_vertex_masks_are_reported_as_unused():
    _hou, made, nodes = _built(Geo(vertex=("density",), prim=("length",)))
    assert made["ignored"] == ["density", "length"]
    assert "was not used" in setups.words("fur_on_mesh", made)
    assert "DENSITY_MASK" in nodes and "LENGTH_MASK" in nodes
    for parm in ("vtxdel", "primdel"):        # or they could win over the point ones
        assert nodes["clean_attribs"].parm(parm).eval() == "N density length"


def test_painted_length_is_a_multiplier_that_may_pass_one():
    _hou, made, nodes = _built(Geo(points=("length",)))
    lengths = nodes["painted_length"]
    for name in ("setlength_scalefactorinrange1", "setlength_scalefactoroutrange1"):
        assert [p.eval() for p in lengths.parmTuple(name)] == [0.0, 10.0]
    text = setups.words("fur_on_mesh", made)
    assert "multiplies the Length slider" in text and "0 grows no hair" in text
    assert "Paint can go above 1" in text


def test_the_live_skin_is_cleaned_like_the_rest_skin():
    _hou, _made, nodes = _built()
    assert _wired(nodes["live_normals"]) == ["live_clean"]
    assert _wired(nodes["live_clean"]) == ["skin_live"]
    for rest, live in (("clean_attribs", "live_clean"), ("normals", "live_normals")):
        assert nodes[rest].type().name() == nodes[live].type().name()
        values = [{k: p.eval() for k, p in nodes[n].parms.items()} for n in (rest, live)]
        assert values[0] == values[1]


def test_the_artists_guides_are_held_on_the_rest_frame():
    _hou, made, nodes = _built()
    held = nodes["my_guides_rest"]
    assert _wired(held) == ["MY_GUIDES"] and held.type().name() == "timeshift"
    assert held.parm("frame").expression == 'ch("../CONTROLS/restframe")'
    assert nodes["dense"].parm("influenceradius").expression == 'ch("../CONTROLS/reach")'
    assert 'see "Fur on a mesh" in the panel\'s help' in setups.words("fur_on_mesh", made)
    page = (Path(__file__).parents[1] / "docs/help/index.html").read_text(encoding="utf-8")
    section = page[page.index('id="t-fur"'):page.index('id="t-sim"')]
    for name in ("Fur on a mesh", "MY_GUIDES", "Use MY_GUIDES", "Guide Reach", "Rest Frame", "Preview Fraction"):
        assert name in section                       # the reply sends them there


def test_rest_frame_and_controls_drive_the_nodes():
    _hou, made, nodes = _built(start=101.0)
    assert made["rest_frame"] == 101 and _control(nodes, "restframe") == 101
    assert nodes["rest_frame"].parm("frame").expression == 'ch("../CONTROLS/restframe")'
    assert nodes["guide_pick"].parm("input").expression == 'ch("../CONTROLS/myguides")'
    assert nodes["dense"].parm("count").expression == 'ch("../CONTROLS/hairs")'
    assert nodes["clump"].parm("clumpsize").expression == 'ch("../CONTROLS/clump")'
    assert nodes["MY_GUIDES"].parm("objpath1").eval() == ""


def test_preview_keeps_the_full_count_one_slider_away():
    _hou, made, nodes = _built()
    assert _control(nodes, "hairs") == 120000 and _control(nodes, "preview") == 0.1
    dense = nodes["dense"]
    assert dense.parm("prune").eval() == 1 and dense.parm("prunestable").eval() == 1
    assert dense.parm("pruningratio").expression == '1 - ch("../CONTROLS/preview")'
    text = setups.words("fur_on_mesh", made)
    assert "12,000 of 120,000" in text and "one slider away" in text
    assert "Unchecked" in text


def test_hand_drawn_guides_are_told_their_place_on_the_skin():
    text = _built()[2]["my_guides_skin"].parm("snippet").eval()
    assert "xyzdist(1," in text and "i@skinprim" in text and "v@skinprimuv" in text


def _fine(own, widest, asked):
    """What FINE_VEX leaves of the widest point, by the same two steps."""
    fine = min(1.0, own / asked)
    if widest * fine > own / setups.WIDTH_CAP:
        fine = own / (setups.WIDTH_CAP * widest)
    return widest * fine


def test_a_short_hair_is_finer_and_none_passes_the_check_limit():
    text = _built()[2]["fine_hair"].parm("snippet").eval()
    assert "min(1.0, own / asked)" in text and "own / %d" % setups.WIDTH_CAP in text
    assert _fine(1.0, .01, 1.0) == .01  # full length keeps the asked width
    assert _fine(.5, .01, 1.0) == pytest.approx(.005)
    assert _fine(2.0, .01, 1.0) == .01  # a longer hair is not thickened
    for own in (1.0, .3, .05):
        assert _fine(own, .0316, 1.0) <= own / 40


def _width(nodes):
    text = nodes["dense"].parm("thickness").expression
    for name in ("thickness", "hairs", "length"):
        text = text.replace('ch("../CONTROLS/%s")' % name, repr(_control(nodes, name)))
    return eval(text, {"min": min})  # noqa: S307 -- our own expression


@pytest.mark.parametrize("scale", [1e-3, 1.0, 1e4])
def test_sizes_follow_the_skin(scale):
    size = (3.0 * scale, 1.0 * scale, 2.0 * scale)
    area = 22.0 * scale * scale
    _hou, _made, nodes = _built(Geo(size=size, area=area))
    length = min(0.04 * math.sqrt(14) * scale, 0.25 * math.sqrt(area))
    assert _control(nodes, "length") == pytest.approx(length)
    assert _control(nodes, "clump") == pytest.approx(0.5 * length)
    assert [p.eval() for p in nodes["CONTROLS"].parmTuple("comb")] == [-1.0, -0.3, 0.0]
    assert _width(nodes) == pytest.approx(min(2.5 * area / (120000 * length), length / 50), rel=1e-4)
    count = nodes["guide_roots"].parm("npts").eval()
    assert 200 <= count <= 4000
    assert _control(nodes, "reach") == pytest.approx(
        2.5 * math.sqrt(area / count))


def test_comb_runs_along_the_longer_side():
    _hou, _made, nodes = _built(Geo(size=(1.0, 1.0, 5.0)))
    assert [p.eval() for p in nodes["CONTROLS"].parmTuple("comb")] == [0.0, -0.3, -1.0]


def test_one_undo_step_and_the_mesh_is_untouched():
    hou, made, nodes = _built()
    owner = hou.mesh.parent()
    assert [undo_record.plain(label) for label in hou.undo_steps] == ["SYNAPSE: Fur on mesh"]
    assert [n.name() for n in owner.children()] == ["OUT"]
    assert hou.mesh.inputs() == [] and not hou.mesh.outputConnections()
    assert made["home"] == "/obj/creature_fur"
    assert nodes["skin_in"].parm("objpath1").eval() == hou.mesh.path()


def test_a_picked_object_is_merged_by_its_own_path():
    hou = FurHou()
    owner = hou.mesh.parent()
    hou.selection = [owner]
    made = _make(hou)
    assert made["mesh"] == hou.mesh.path() and made["source"] == owner.path()
    for name in ("skin_in", "skin_live"):
        assert hou.node(made["home"] + "/" + name).parm("objpath1").eval() == owner.path()
    assert "nodes you add later are followed" in setups.words("fur_on_mesh", made)


def test_a_picked_mesh_node_says_later_nodes_are_not_followed():
    hou, made, nodes = _built()
    assert hou.mesh.displayNode() is None                # as SopNode.displayNode() answers
    assert nodes["skin_live"].parm("objpath1").eval() == hou.mesh.path()
    text = setups.words("fur_on_mesh", made)
    assert "Nodes you add after it aren't followed" in text and "/obj/creature" in text


def test_an_object_with_nothing_displayed_is_refused():
    hou = FurHou()
    hou.selection = [hou.mesh.parent()]
    hou.mesh.setDisplayFlag(False)
    with pytest.raises(setups.Refused, match="has no mesh"):
        _make(hou)


def test_words_cover_the_rest_pose_and_what_the_deform_suits():
    _hou, made, _nodes = _built(start=101.0)
    text = setups.words("fur_on_mesh", made)
    assert "should show the pose you groom in" in text
    assert "frames 101 and 40" in text                   # the two that were compared
    assert "short fur" in text and "Long hair" in text


def test_words_say_when_only_one_frame_was_read():
    _hou, made, _nodes = _built(start=40.0)
    assert "I only read frame 40" in setups.words("fur_on_mesh", made)


@pytest.mark.parametrize("fail_on", ["hairgen::2.0", "guidedeform::2.0"])
def test_a_failed_step_removes_the_object(fail_on):
    hou = FurHou(fail_on=fail_on)
    with pytest.raises(RuntimeError, match="step failed"):
        _make(hou)
    assert hou.destroyed[-1] == "/obj/creature_fur"
    assert [n.name() for n in hou.obj.children()] == ["creature"]


# --------------------------------------------------------------------------- refusals


@pytest.mark.parametrize("geo, says", [
    (Geo(prims=[]), "no mesh"),
    (Geo(prims=[Prim(1.0, "NURBSCurve")]), "polygons"),
    (Geo(prims=[Prim(1.0), Prim(0.0, "Volume")]), "polygons"),
    (Geo(prims=[Prim(0.0, "PackedGeometry")]), "packed"),
])
def test_refusals_build_nothing(geo, says):
    hou = FurHou(geo)
    with pytest.raises(setups.Refused, match=says):
        _make(hou)
    assert not hou.undo_steps and [n.name() for n in hou.obj.children()] == ["creature"]


@pytest.mark.parametrize("geo, rest_geo, says", [
    (Geo(prims=[Prim(1.0, "Polygon", closed=False)]), None, "open curves"),
    (Geo(area=0.0), None, "no surface area"),
    (Geo(), Geo(npoints=9), "8 points and 6 faces on frame 40, but 9 points and 6 faces on frame 1"),
    (Geo(), Geo(prims=[Prim(1.0)]), "6 faces on frame 40, but 8 points and 1 face on frame 1"),
])
def test_refusals_found_on_the_rest_frame_leave_nothing(geo, rest_geo, says):
    hou = FurHou(geo, rest_geo=rest_geo)
    with pytest.raises(setups.Refused, match=says):
        _make(hou)
    assert [n.name() for n in hou.obj.children()] == ["creature"]


def test_the_face_reading_step_is_not_left_behind():
    _hou, made, nodes = _built()
    assert not any("fur_area" in _code(nodes, name) for name, n in nodes.items()
                   if n.type().name() == "attribwrangle")
    assert set(made["nodes"]) == set(nodes)


@pytest.mark.parametrize("count, says", [(0, "no mesh"), (2, "Several objects")])
def test_selection_refusals(count, says):
    hou = FurHou()
    hou.selection = [hou.mesh] * count
    with pytest.raises(setups.Refused, match=says):
        _make(hou)
    assert not hou.undo_steps


# --------------------------------------------------------------------------- the check hook


def test_check_reads_the_fur_against_the_live_mesh(monkeypatch):
    hou, made, nodes = _built()
    seen = {}

    def read(hou_module, groom, skin, frames=None):
        seen.update(groom=groom, skin=skin, frames=frames)
        return {"passed": []}

    fake = types.ModuleType("synapse.groom.groom_check")
    fake.read_houdini = read
    monkeypatch.setitem(sys.modules, "synapse.groom.groom_check", fake)
    monkeypatch.setattr(sys.modules["synapse.groom"], "groom_check", fake, raising=False)
    assert setups.check(made, hou) == {"passed": []}
    assert seen == {"groom": nodes["FUR"], "skin": nodes["skin_now"], "frames": [1.0, 40.0]}


def test_uses_the_shared_helpers_and_never_imports_hou():
    source = Path(setups.__file__).read_text(encoding="utf-8")
    assert "\nimport hou" not in source
    for banned in ("pressButton", ".cook(", "hipFile"):
        assert banned not in source
    assert setups.recipes is R


def test_thickness_ramp_tapers_to_the_tip():
    _hou, _made, nodes = _built()
    ramp = nodes["dense"].parm("hairprofile").eval()
    assert ramp.values[0] == 1.0 and ramp.values[-1] == 0.1
