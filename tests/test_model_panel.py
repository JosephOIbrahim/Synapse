"""Modeling from the panel: what is read, what is built, what the check says. Nothing here runs Houdini."""
import copy
import types

import pytest

import model_corpus
from synapse import model
from synapse.model import mesh_check, selected, setups
from synapse.prompts import modeling as asked
from synapse.prompts import reader
from synapse.prompts.world import World
from test_groom_panel import BOX, drive  # noqa: F401 -- fixture
from test_model_mesh_check import CUBE, OUT, Geo, flipped
from test_prompt_panel import panel  # noqa: F401 -- fixture

OURS = ("vessel", "cut_and_bevel", "model_check")


@pytest.mark.parametrize("line, shape, tall", [
    ("make a glass", "glass", False), ("Make me a bottle.", "bottle", False), ("add a bowl", "bowl", False),
    ("can you make a bowl?", "bowl", False), ("i need a drinking glass", "glass", False),
    ("make a glass as tall as this", "glass", True), ("make a bottle the same height as this", None, None),
    ("make a bottle the height of the selection", "bottle", True)])
def test_a_vessel_request_is_read(line, shape, tall):
    for world in (World(), BOX):
        got = reader.read(line, world)
        if shape is None:
            assert got.action not in OURS
        else:
            assert (got.route, got.action, got.values) == (
                reader.ACT, "vessel", {"shape": shape, "match_height": tall}), line
            assert reader.might(line)


@pytest.mark.parametrize("line", [
    "cut and bevel these", "cut these and bevel the edges", "cut these out and bevel them", "boolean and bevel these",
    "please cut and chamfer the selected objects", "cut and bevel the selection"])
def test_a_cut_request_is_read(line):
    got = reader.read(line, BOX)
    assert (got.route, got.action) == (reader.ACT, "cut_and_bevel"), line


@pytest.mark.parametrize("line", [
    "check this mesh", "check my model", "inspect the geometry", "check topology", "run a mesh check",
    "can you check this model?"])
def test_a_check_request_is_read(line):
    got = reader.read(line, World())
    assert (got.route, got.action) == (reader.ACT, "model_check"), line
    assert reader.risk(got) == "look" and reader.might(line)


@pytest.mark.parametrize("line", [
    "make a glass material", "make it glass", "make this glass", "make a glass shader for the bowl", "add glass",
    "put a bottle on the table", "make a glass bottle", "make two glasses", "make a glass and fill it with wine",
    "how do I make a glass?", "can i make a glass?", "don't make a glass", "make the bottle taller", "a glass",
    "bevel this", "cut this", "bevel the edges of box1", "cut and bevel box1", "don't cut and bevel these",
    "how do I cut and bevel these?", "cut and bevel these and render", "check the model", "check the model server",
    "which model is this", "switch the model", "check this mesh and fix it", "check the mesh light", "check",
    "is this mesh clean?", "delete this mesh", '"make a glass"', "make a bowl of fruit",
    "make this a glass", "can you make this a glass", "make this a bowl", "turn this into a bottle"])
def test_anything_else_is_left_alone(line):
    for world in (World(), BOX):
        assert reader.read(line, world).action not in OURS, line


def test_nothing_is_offered_until_it_is_proven(monkeypatch):
    assert [asked.read(request)[0] for _t, request, _s in asked.rows()] == list(OURS)
    monkeypatch.setattr(model, "PROVEN_IN_HOUDINI", False)
    assert asked.rows() == ()
    assert not any(reader.read(line, World()).action in OURS for line in ("make a glass", "check this mesh"))


@pytest.mark.parametrize("row", asked.rows())
def test_a_picked_row_is_not_sent_to_the_model(row):
    pytest.importorskip("PySide6.QtWidgets")
    from synapse.panel.synapse_panel import SynapsePanel
    sent = []
    SynapsePanel._on_tool_picked(types.SimpleNamespace(_send=lambda p, to_model: sent.append(to_model) or True), row[1])
    assert sent == [False]


# --------------------------------------------------------------------------- the panel


@pytest.mark.parametrize("line, which, given", [
    ("make a bottle as tall as this", "vessel", {"shape": "bottle", "match_height": True}),
    ("cut and bevel these", "cut_and_bevel", {})])
def test_the_panel_builds_what_was_asked(drive, monkeypatch, line, which, given):  # noqa: F811
    built = []
    monkeypatch.setattr(setups, "make", lambda which, hou, **kw: built.append((which, kw)) or {"home": "/obj/new"})
    monkeypatch.setattr(setups, "words", lambda which, made: "Built %s." % which)
    drive._send(line)
    assert built == [(which, given)] and any("Built %s." % which in str(t) for t in drive.said)


def test_a_refusal_is_said_as_it_is_and_a_failure_says_what_failed(drive, monkeypatch):  # noqa: F811
    def make(which, hou, **_kw):
        raise setups.Refused("Select your body.") if which == "cut_and_bevel" else RuntimeError("step failed")
    monkeypatch.setattr(setups, "make", make)
    drive._send("cut and bevel these")
    assert drive.said[-1] == "Select your body."
    drive._send("make a bowl")
    assert drive.said[-1] == "The bowl was not built. step failed" and not drive._spatial_running


def test_the_panel_says_the_check(drive, monkeypatch):  # noqa: F811
    monkeypatch.setattr(selected, "check_selected", lambda hou: "Model check of /obj/a.")
    drive._send("check this mesh")
    assert drive.said[-1] == "Model check of /obj/a." and not drive._spatial_running


# --------------------------------------------------------------------------- the check


class Node:
    def __init__(self, geo, kind="Sop", path="/obj/a/out"):
        self.geo, self.kind, self._path = geo, kind, path

    def path(self):
        return self._path

    def type(self):
        return types.SimpleNamespace(category=lambda: types.SimpleNamespace(name=lambda: self.kind))

    def geometry(self):
        return self.geo


def said(*nodes, hou=None):
    hou = hou or houdini()
    hou.selectedNodes, hou.frame = lambda: nodes, lambda: 1.0
    return selected.check_selected(hou)


def test_a_clean_mesh_gets_no_warning_heading():
    text = said(Node(Geo(CUBE, flipped(OUT))))
    assert "Model check of /obj/a/out, on frame 1." in text and "Nothing looked wrong in what was checked." in text
    assert "**Failed**" not in text and "**Unsure**" not in text and text.endswith("Nothing in the scene was changed.")


def test_a_fault_comes_before_everything_else():
    text = said(Node(Geo(CUBE, flipped(OUT[1:]) + [OUT[0]])))
    assert "disagree about which side is out" in text and "Nothing looked wrong" not in text
    assert text.index("**Failed**") < text.index("**Not checked**")


def test_what_is_not_a_mesh_is_never_called_clean():
    assert "Select one object" in said() and "Several nodes" in said(Node(None), Node(None))
    assert "no geometry I can read" in said(Node(None, "Object", "/obj/cam1"))
    text = said(Node(Geo(CUBE, [])))
    assert "Nothing looked wrong" not in text and "No faces were read." in text


# --------------------------------------------------------------------------- the bulk read


class Copy:
    """hou.Geometry(geo), as far as the bulk read uses it. Corner values are listed as they are stored."""

    def __init__(self, geo=None):
        self.prims_ = [copy.copy(p) for p in getattr(geo, "prims_", ())]
        self.own, self.vertex = dict(getattr(geo, "own", {})), dict(getattr(geo, "vertex", {}))

    def addAttrib(self, _kind, name, _default):
        self.own[name] = None

    def setPointIntAttribValues(self, name, values):
        assert name in self.own
        self.own[name] = list(values)

    setPrimIntAttribValues = setPointIntAttribValues

    def vertexIntAttribValues(self, name):
        return tuple(self.vertex[name])

    def vertexFloatAttribValues(self, name):
        return tuple(c for v in self.vertex[name] for c in v)

    def primFloatAttribValues(self, name):
        return tuple(self.own[name])


class Verb:
    """Sort, Attribute Promote and Normal, with the settings the bulk read uses."""

    def setParms(self, parms):
        self.parms = parms

    def execute(self, out, inputs):
        geo = inputs[0]
        out.__init__(geo)
        if "vertexprimorder" in self.parms:
            order = [at for p in out.prims_ for at in p.stored]
            out.vertex = {name: [values[at] for at in order] for name, values in geo.vertex.items()}
            at = 0
            for p in out.prims_:
                p.stored = list(range(at, at + len(p.verts)))
                at += len(p.verts)
        elif "normalattrib" in self.parms:
            assert self.parms["type"] == 2
            out.own[self.parms["normalattrib"]] = [c for p in geo.prims_ for c in p.normal()]
        else:
            name = self.parms["inname"]
            assert self.parms["outclass"] == 3
            pick = {2: lambda k, v: v, 1: lambda k, v: k}[self.parms["inclass"]]
            out.vertex[name] = [value for _, value in sorted(
                (at, geo.own[name][pick(k, v)]) for k, p in enumerate(geo.prims_) for at, v in zip(p.stored, p.verts))]


def houdini(verb=Verb):
    return types.SimpleNamespace(
        Geometry=Copy, primType=types.SimpleNamespace(Polygon="Polygon"),
        attribType=types.SimpleNamespace(Point=0, Prim=1),
        sopNodeTypeCategory=lambda: types.SimpleNamespace(nodeVerb=lambda name: verb and verb()))


@pytest.mark.parametrize("family", [family for family, _ in model_corpus.clean(1)])
def test_the_bulk_read_gives_the_same_mesh(family):
    mesh = dict(model_corpus.clean(1))[family]
    corner = [(float(k), 0.0) for k in range(sum(map(len, mesh.faces)))]
    geo = Geo(mesh.points, mesh.faces, vertex={"uv": corner})
    quick, slow = mesh_check.read_houdini(geo, hou=houdini()), mesh_check.read_houdini(geo)
    assert (quick.way, slow.way) == ("bulk", "face by face: not asked for")
    assert (quick.faces, list(quick.numbers), quick.uv, quick.sign, quick.unread) == (
        slow.faces, list(slow.numbers), slow.uv, slow.sign, slow.unread)


@pytest.mark.parametrize("hou", [None, "bulk"])
def test_a_turned_face_keeps_its_own_corners(hou):
    """After a Reverse node the corners are stored in the order from before."""
    faces = flipped(OUT)
    corner = [(float(k), 0.0) for k in range(24)]
    mesh = mesh_check.read_houdini(Geo(CUBE, faces, vertex={"uv": corner, "N": corner}, turned=[2]),
                                   hou=hou and houdini())
    a, b, c, d = faces[2]
    assert mesh.faces == faces[:2] + [[a, d, c, b]] + faces[3:]
    assert mesh.uv == mesh.normals == corner[:8] + [corner[k] for k in (8, 11, 10, 9)] + corner[12:]
    assert mesh.way.startswith("bulk" if hou else "face by face")


@pytest.mark.parametrize("face", range(6))
def test_a_turned_face_is_found_in_a_mesh_read_in_bulk(face):
    text = said(Node(Geo(CUBE, flipped(OUT), turned=[face])), hou=houdini())
    assert "4 edges have faces that disagree about which side is out" in text and "fast way" not in text


class Unsorted(Verb):
    """A Sort that leaves the stored order alone."""

    def execute(self, out, inputs):
        if "vertexprimorder" in self.parms:
            out.__init__(inputs[0])
        else:
            super().execute(out, inputs)


def test_one_turned_face_among_many_is_noticed_when_the_order_was_not_put_right():
    points, faces = model_corpus.ball(24, 48)
    geo = Geo(points, faces, turned=[500])
    assert 500 not in {(len(faces) - 1) * step // 20 for step in range(21)}
    mesh, right = mesh_check.read_houdini(geo, hou=houdini(Unsorted)), mesh_check.read_houdini(geo)
    assert "don't match the faces" in mesh.way and mesh.faces == right.faces
    assert mesh_check.read_houdini(geo, hou=houdini()).way == "bulk"


def test_too_many_faces_without_a_clear_normal_go_the_slow_way(monkeypatch):
    monkeypatch.setattr(mesh_check, "ASKED", 5)
    monkeypatch.setattr(Verb, "execute", _no_normals(Verb.execute))
    mesh = mesh_check.read_houdini(Geo(CUBE, flipped(OUT)), hou=houdini())
    assert "corner order of 6 faces" in mesh.way and mesh.faces == flipped(OUT)


def _no_normals(execute):
    def run(self, out, inputs):
        execute(self, out, inputs)
        if "normalattrib" in self.parms:
            out.own[self.parms["normalattrib"]] = [0.0] * 3 * len(out.prims_)
    return run


class Outside(Verb):
    def execute(self, out, inputs):
        super().execute(out, inputs)
        if "inname" in self.parms:
            out.vertex[self.parms["inname"]][0] = 999


def test_esc_stops_the_check_and_does_not_start_the_slow_read(monkeypatch):
    class Stop(Exception):
        pass

    class Esc(Verb):
        def execute(self, out, inputs):
            raise Stop

    hou = houdini(Esc)
    hou.OperationInterrupted = Stop
    text = said(Node(Geo(CUBE, OUT)), hou=hou)
    assert "The read was stopped before it finished." in text and "Nothing looked wrong" not in text


def test_a_mesh_with_an_attribute_of_our_name_is_read_the_slow_way():
    geo = Geo(CUBE, flipped(OUT), vertex={mesh_check.POINT_NUMBER: [(0.0,)] * 24})
    mesh = mesh_check.read_houdini(geo, hou=houdini())
    assert mesh.faces == flipped(OUT) and "already has an attribute" in mesh.way


def test_a_mixed_mesh_goes_face_by_face_and_needs_no_excuse():
    mixed = Geo(CUBE, OUT, extra=[([0, 1], "Polygon", False)])
    mesh = mesh_check.read_houdini(mixed, hou=houdini())
    assert len(mesh.faces) == 6 and mesh.way == "face by face: " + mesh_check.MIXED
    assert "fast way" not in said(Node(mixed), hou=houdini())


class Broken(Verb):
    def execute(self, out, inputs):
        raise RuntimeError("no such parm")


class Shuffled(Verb):
    def execute(self, out, inputs):
        super().execute(out, inputs)
        if "inname" in self.parms:
            out.vertex[self.parms["inname"]].reverse()


@pytest.mark.parametrize("verb, why", [
    (None, "NoneType"), (Broken, "RuntimeError: no such parm"), (Shuffled, "don't match the faces"),
    (Outside, "IndexError")])
def test_a_bulk_read_that_fails_is_said_and_the_mesh_is_still_checked(verb, why):
    geo = Geo(CUBE, flipped(OUT))
    mesh = mesh_check.read_houdini(geo, hou=houdini(verb))
    assert mesh.faces == flipped(OUT) and mesh.way.startswith("face by face: ") and why in mesh.way
    text = said(Node(geo), hou=houdini(verb))
    assert "one face at a time" in text and "For a bug report: " in text and why in text and "Nothing looked wrong" in text
    assert "fast way" not in said(Node(geo), hou=houdini())
