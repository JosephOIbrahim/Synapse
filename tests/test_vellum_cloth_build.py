"""One object or SOP into a Vellum cloth: what is refused, built, hidden and said.

The stand-in Houdini takes node types, parameters and menus from the 22.0.508 list, as in
test_sims_h22, and holds real points and faces, so sizes, pins, the finer mesh and the
start-inside check are worked out from geometry. That the network simulates is not proven here.
"""
import contextlib
import itertools
import json
import math

import pytest

from synapse.sims import cache_control, cache_job, cloth, h22_recipes, smart_cache
from test_sims_h22 import CatalogHou, FakeNode, _Conn, _Enum

IDENTITY = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.)


# ------------------------------------------------------------------ geometry


class Vec(list):
    def __init__(self, values=(0., 0., 0.)):
        super().__init__(values)


class Matrix:
    def __init__(self, scale=1.0, move=(0., 0., 0.)):
        self.scale, self.move = scale, move

    def asTuple(self):
        s = self.scale
        return (s, 0., 0., 0., 0., s, 0., 0., 0., 0., s, 0., *self.move, 1.)

    def inverted(self):
        return Matrix(1 / self.scale, tuple(-c / self.scale for c in self.move))


class Point:
    def __init__(self, n):
        self.n = n

    def number(self):
        return self.n


class Group:
    def __init__(self, numbers):
        self.numbers = numbers

    def points(self):
        return [Point(n) for n in self.numbers]


class Face:
    def __init__(self, corners, closed=True):
        self.corners, self.closed = corners, closed

    def isClosed(self):
        return self.closed

    def vertices(self):
        return [type("V", (), {"point": lambda s, n=n: Point(n)})() for n in self.corners]


class Box:
    def __init__(self, points):
        self.low = [min(a) for a in zip(*points)]
        self.high = [max(a) for a in zip(*points)]

    def minvec(self):
        return self.low

    def maxvec(self):
        return self.high

    def sizevec(self):
        return [h - l for l, h in zip(self.low, self.high)]


class Geo:
    def __init__(self, points, faces, kinds=None, groups=None, closed=True, uv=False):
        self.at, self.faces, self.closed, self.uv = points, faces, closed, uv
        self.kinds = kinds if kinds is not None else {"Polygon": len(faces)}
        self.groups = groups or {}
        self.faces_read = 0

    def intrinsicValue(self, name):
        return {"pointcount": len(self.at), "primitivecount": sum(self.kinds.values()),
                "vertexcount": sum(map(len, self.faces))}[name]

    def countPrimType(self, kind):
        return self.kinds.get(kind, 0)

    def pointFloatAttribValues(self, name):
        return tuple(c for p in self.at for c in p)

    def prim(self, i):
        self.faces_read += 1
        return Face(self.faces[i], self.closed)

    def findPointGroup(self, name):
        return Group(self.groups[name]) if name in self.groups else None

    def findVertexAttrib(self, name):
        return object() if self.uv else None

    def findPointAttrib(self, name):
        return None

    def boundingBox(self):
        return Box(self.at)

    def intersect(self, origin, direction, hit, normal, uvw, pattern=None, min_hit=0.01, max_hit=1e18, tolerance=0.01):
        best = None
        for face in self.faces:
            for a, b in zip(face[1:], face[2:]):
                t = _ray(origin, direction, *(self.at[n] for n in (face[0], a, b)))
                if t is not None and t > min_hit and (best is None or t < best):
                    best = t
        if best is None:
            return -1
        hit[:] = [o + best * d for o, d in zip(origin, direction)]
        return 0


def _cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _ray(o, d, p, q, r):
    e, f = [y - x for x, y in zip(p, q)], [y - x for x, y in zip(p, r)]
    h = _cross(d, f)
    det = _dot(e, h)
    if abs(det) < 1e-12:
        return None
    s = [x - y for x, y in zip(o, p)]
    u, k = _dot(s, h) / det, _cross(s, e)
    v = _dot(d, k) / det
    return _dot(f, k) / det if u >= 0 and v >= 0 and u + v <= 1 else None


def sheet(n, size=1.0, y=1.0, standing=False, own_points=False, **more):
    """n by n quads, flat at a height or standing up from it."""
    step = size / n
    points = [(i * step - size / 2, y + j * step, 0.) if standing else (i * step - size / 2, y, j * step - size / 2)
              for j in range(n + 1) for i in range(n + 1)]
    faces = [[j * (n + 1) + i, j * (n + 1) + i + 1, (j + 1) * (n + 1) + i + 1, (j + 1) * (n + 1) + i]
             for j in range(n) for i in range(n)]
    if own_points:
        points, faces = [points[c] for f in faces for c in f], [list(range(4 * k, 4 * k + 4)) for k in range(len(faces))]
    return Geo(points, faces, **more)


def box(size=1.0, center=(0., 0., 0.), **more):
    points = [tuple(c + s * size / 2 for c, s in zip(center, signs)) for signs in itertools.product((-1, 1), repeat=3)]
    return Geo(points, [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]], **more)


# ------------------------------------------------------------------ the scene


class Wire(_Conn):
    def __init__(self, source, output, target, index):
        super().__init__(target, index)
        self.source, self.output = source, output

    def inputNode(self):
        return self.source

    def outputIndex(self):
        return self.output


class Node(FakeNode):
    """A FakeNode with numbered outputs, flags, geometry and a transform."""
    geo = None
    display = True
    moving = False
    locked = False
    shown = None

    def createNode(self, type_name, name):
        cat = self.childTypeCategory()
        assert type_name in cat.nodeTypes(), type_name
        taken = {c.name() for c in self._children}
        name = next(n for n in itertools.chain([name], (f"{name}{i}" for i in itertools.count(1))) if n not in taken)
        node = Node(self.hou, cat, type_name, name, self, cat.spec(type_name))
        self._children.append(node)
        return node

    def setInput(self, index, node, output=0):
        super().setInput(index, node)
        self.outputs = dict(getattr(self, "outputs", {}), **{str(index): output})

    def wires(self):
        """input -> (node name, its output)"""
        return {i: (n.name(), self.outputs[str(i)]) for i, n in self._inputs.items()}

    def inputConnections(self):
        return [Wire(n, self.outputs[str(i)], self, i) for i, n in sorted(self._inputs.items())]

    def outputConnections(self):
        return [w for s in self._parent.children() for w in s.inputConnections() if w.inputNode() is self]

    def destroy(self):
        self._parent._children.remove(self)
        for path in [p for p in self.hou.registry if (p + "/").startswith(self.path() + "/")]:
            del self.hou.registry[path]

    def userData(self, key):
        return getattr(self, "notes", {}).get(key)

    def setUserData(self, key, value):
        self.notes = dict(getattr(self, "notes", {}), **{key: value})

    def node(self, path):
        return self.hou.node(path)

    def isDisplayFlagSet(self):
        return self.display

    def displayNode(self):
        return self.shown

    def geometryAtFrame(self, frame):
        self.hou.frames_read.append(frame)
        if self.geo is None:
            raise RuntimeError("cook failed")
        return self.geo

    def isTimeDependent(self):
        return self.moving

    def isInsideLockedHDA(self):
        return self.locked

    def worldTransformAtTime(self, time):
        got = getattr(self, "place", Matrix())
        return got(time) if callable(got) else got


class Hou(CatalogHou):
    Vector3 = Vec

    def __init__(self):
        super().__init__()
        self.obj = Node(self, self.cats["Object"], "subnet", "obj", None, {"parms": []})
        self.steps, self.frames_read, self.now, self.span = [], [], 1.0, ("1", "240")
        self.primType = type("P", (), {"__getattr__": lambda s, n: n})()
        self.undos = type("U", (), {"group": staticmethod(self._group)})()
        self.text = type("T", (), {"expandString": staticmethod(
            lambda v: dict(zip(("$FSTART", "$FEND"), self.span))[v])})()
        self.node = self.registry.get

    @contextlib.contextmanager
    def _group(self, label):
        self.steps.append(label)
        yield

    def frame(self):
        return self.now

    def frameToTime(self, frame):
        return (frame - 1) / 24.0

    def scaleFromMKS(self, units):
        return 1.0

    def add(self, name, geo, parent=None):
        """An object with one displayed SOP that holds ``geo``."""
        home = (parent or self.obj).createNode("geo", name)
        home.shown = home.createNode("null", "OUT")
        home.shown.geo = geo
        return home


@pytest.fixture
def hou():
    return Hou()


def value(hou, path, name):
    found = hou.node(path).parmTuple(name).parms
    got = [p.evalAsString() if p.spec["type"] == "Menu" else p.eval() for p in found]
    return got[0] if len(got) == 1 else got


def names(hou, made):
    return {n.name(): n for n in hou.node(made["home"]).children()}


def notes(hou, made):
    return json.loads(hou.node(made["home"]).userData(cloth.KEY))


def refused(hou, *args, **kw):
    before = len(hou.obj.children())
    with pytest.raises(cloth.ClothRefusal) as err:
        cloth.make(hou, *args, **kw)
    assert len(hou.obj.children()) == before and not hou.steps, "a refusal builds nothing"
    said = str(err.value)
    assert "—" not in said and said.endswith(".")
    return said


# ------------------------------------------------------------------ built


def test_a_fine_sheet_becomes_a_cloth_with_all_three_streams_through(hou):
    flag = hou.add("flag", sheet(40))
    made = cloth.make(hou, "/obj/flag")
    assert made["home"] == "/obj/flag_cloth" and made["source"] == "/obj/flag/OUT" and len(hou.steps) == 1
    con, solver, cache = (hou.node(made[k]) for k in ("constraints", "solver", "cache"))
    assert set(names(hou, made)) == {"cloth_source", con.name(), solver.name(), cache.name()}, "nothing extra"
    assert con.wires() == {0: ("cloth_source", 0)}
    assert solver.wires() == {i: (con.name(), i) for i in range(2)}
    assert cache.wires() == {i: (solver.name(), i) for i in range(3)}
    merge = made["home"] + "/cloth_source"
    assert value(hou, merge, "objpath1") == "/obj/flag/OUT" and value(hou, merge, "xformtype") == "local"
    assert cache.display and hou.node(made["home"]).display
    assert made["hid_source"] and flag.display is False
    assert made["frames"] == [1, 240] and value(hou, made["cache"], "f") == [1.0, 240.0, 1.0]


def test_the_values_are_set_and_not_left_to_a_menu_tool(hou):
    hou.add("flag", sheet(40, size=2.0))
    made = cloth.make(hou, "/obj/flag")
    want = {"constrainttype": "cloth", "domass": "calcvarying", "density": 0.1, "dothickness": "calcuniform",
            "thicknessscale": 0.25, "docompress": 1, "compressstiffness": 1.0, "compressstiffnessexp": "7",
            "dostretchgrp": 1, "stretchgrp": "stretch", "dobendgrp": 1, "bendgrp": "bend",
            "stretchstiffnessexp": "10", "bendstiffness": 1.0, "bendstiffnessexp": "-4", "pingroup": ""}
    assert {k: value(hou, made["constraints"], k) for k in want} == want
    assert value(hou, made["solver"], "substeps") == 5 and value(hou, made["solver"], "niter") == 100


@pytest.mark.parametrize("scale, power", [(1.0, "-4"), (1e-4, "0"), (1000.0, "-7"), (1e-20, "10")])
def test_the_bend_stiffness_follows_the_units_of_the_scene(hou, monkeypatch, scale, power):
    """1e-4 is a scene in centimeters and kilograms, 1000 one in meters and grams."""
    asked = []
    monkeypatch.setattr(hou, "scaleFromMKS", lambda units: asked.append(units) or scale)
    hou.add("flag", sheet(40))
    made = cloth.make(hou, "/obj/flag")
    assert value(hou, made["constraints"], "bendstiffnessexp") == power and asked == ["kg1m-2"]


def test_iterations_grow_with_the_mesh_and_stop(hou):
    for name, n, want in (("a", 100, 140), ("b", 250, 300)):
        hou.add(name, sheet(n))
        made = cloth.make(hou, "/obj/" + name)
        assert value(hou, made["solver"], "niter") == want


def test_a_scaled_object_is_measured_in_the_world(hou):
    hou.add("flag", sheet(40, y=100.0)).place = Matrix(0.01)
    made = cloth.make(hou, "/obj/flag")
    assert notes(hou, made)["thickness"] == pytest.approx(0.125 * 0.01 / 40), "a radius, as pscale is"
    assert value(hou, made["solver"], "thickness") == pytest.approx(0.25 * 0.01 / 40)
    assert made["ground"] == 0.0
    assert any("0.01 m across" in n for n in made["notes"])
    hou.add("sail", sheet(40, size=100.0, y=100.0))
    made = cloth.make(hou, "/obj/sail")
    assert notes(hou, made)["thickness"] == pytest.approx(0.125 * 100 / 40), "as thick as its faces are large"
    assert value(hou, made["solver"], "thickness") == 0.01, "and not held far off what it lies on"


@pytest.mark.parametrize("n, depth, points", [(1, 6, 4225), (10, 2, 1681), (20, 1, 1681)])
def test_a_coarse_sheet_is_subdivided_and_the_count_is_right(hou, n, depth, points):
    hou.add("flag", sheet(n))
    made = cloth.make(hou, "/obj/flag")
    finer = names(hou, made)["finer_mesh"]
    assert finer.type().name() == "subdivide" and value(hou, finer.path(), "algorithm") == "osdbilinear"
    assert value(hou, finer.path(), "iterations") == depth and made["points"] == points
    assert any(f"{points:,} points" in n for n in made["notes"])


def test_a_many_sided_face_is_remeshed(hou):
    ring = [(math.cos(a / 40 * math.tau), 1.0, math.sin(a / 40 * math.tau)) for a in range(40)]
    hou.add("disc", Geo(ring, [list(range(40))], uv=True))
    made = cloth.make(hou, "/obj/disc")
    finer = names(hou, made)["finer_mesh"]
    assert finer.type().name() == "remesh::2.0" and value(hou, finer.path(), "targetsize") == pytest.approx(0.04, abs=1e-3)
    assert made["points"] < 10_000 and any("UVs" in n for n in made["notes"])


def test_a_moving_many_sided_source_is_refused(hou):
    hou.add("disc", Geo([(math.cos(a), 1.0, math.sin(a)) for a in range(6)], [list(range(6))])).shown.moving = True
    assert "four corners" in refused(hou, "/obj/disc")


def test_separate_faces_are_joined_only_when_nothing_moves(hou):
    hou.add("tiles", sheet(30, own_points=True))
    made = cloth.make(hou, "/obj/tiles")
    fuse = names(hou, made)["join_points"]
    assert fuse.type().name() == "fuse::2.0" and value(hou, fuse.path(), "tol3d") == pytest.approx(0.001)
    assert made["points"] == 31 * 31
    hou.add("moving", sheet(30, own_points=True)).shown.moving = True
    made = cloth.make(hou, "/obj/moving")
    assert "join_points" not in names(hou, made) and any("come apart" in n for n in made["notes"])


def test_an_object_that_travels_counts_as_moving(hou):
    hou.add("flag", sheet(40)).place = lambda t: Matrix(1.0, (t, 0.0, 0.0))
    assert any("source moves" in n for n in cloth.make(hou, "/obj/flag")["notes"])


def test_a_large_mesh_is_sampled_and_that_is_said(hou):
    geo = sheet(100)
    hou.add("flag", geo)
    made = cloth.make(hou, "/obj/flag")
    assert geo.faces_read <= cloth.FACES_READ
    assert any("of its 10,000 faces" in n for n in made["notes"])


def test_a_closed_shape_is_named_as_one(hou):
    hou.add("crate", box())
    assert any("empty bag" in n for n in cloth.make(hou, "/obj/crate")["notes"])
    hou.add("flag", sheet(4))
    assert not any("empty bag" in n for n in cloth.make(hou, "/obj/flag")["notes"])


def test_two_pieces_are_as_long_as_the_larger_one(hou):
    left, right = sheet(10), sheet(10)
    n = len(left.at)
    hou.add("napkins", Geo(left.at + [(x + 100., y, z) for x, y, z in right.at],
                           left.faces + [[c + n for c in f] for f in right.faces]))
    made = cloth.make(hou, "/obj/napkins")
    assert value(hou, names(hou, made)["finer_mesh"].path(), "iterations") == 2, "the gap is not cloth"
    assert value(hou, made["solver"], "niter") == 100 and not any("m across" in n for n in made["notes"])


def test_loose_points_are_refused(hou):
    geo = sheet(40, standing=True)
    geo.at = geo.at + [(0., 9., 0.)]
    hou.add("flag", geo)
    for pin in ("", "top"):
        assert "1 loose point that no face uses" in refused(hou, "/obj/flag", pin=pin)


# ------------------------------------------------------------------ pins


def test_pinned_at_the_top_holds_the_top_edge(hou):
    hou.add("curtain", sheet(1, size=2.0, y=0.5, standing=True))
    made = cloth.make(hou, "/obj/curtain", pin="top")
    top = names(hou, made)["top_edge"]
    assert top.wires() == {0: ("finer_mesh", 0)}, "picked on the finer mesh, or only corners are held"
    center, size = value(hou, top.path(), "t"), value(hou, top.path(), "size")
    assert center[1] - size[1] / 2 == pytest.approx(2.46) and center[1] + size[1] / 2 > 2.5 and size[0] > 2.0
    assert value(hou, made["constraints"], "pingroup") == value(hou, top.path(), "groupname")
    assert value(hou, made["constraints"], "pintype") == "hard" and value(hou, made["constraints"], "matchanimation") == 1
    assert made["pinned"] == 2 and made["ground"] == 0.0


def test_the_top_of_a_moving_source_is_picked_once(hou):
    hou.span = ("1001", "1100")
    hou.now = 1001.0
    hou.add("curtain", sheet(30, standing=True)).shown.moving = True
    made = cloth.make(hou, "/obj/curtain", pin="top")
    found = names(hou, made)
    assert value(hou, found["start_pose"].path(), "frame") == 1001.0
    assert found["keep_top_edge"].wires() == {0: ("cloth_source", 0), 1: ("top_edge", 0)}
    assert hou.node(made["constraints"]).wires()[0] == ("keep_top_edge", 0)


def test_a_group_is_used_when_asked_and_named_when_not(hou):
    hou.add("flag", sheet(40, groups={"pins": [0, 40]}))
    made = cloth.make(hou, "/obj/flag", pin="group")
    assert value(hou, made["constraints"], "pingroup") == "pins" and made["pinned"] == 2
    assert "2 of the source's points are pinned" in cloth.words(made)
    made = cloth.make(hou, "/obj/flag")
    assert made["pinned"] == 0 and any("called pins, which isn't used" in n for n in made["notes"])


@pytest.mark.parametrize("n, chosen, held", [
    (1, [0, 1], 65),                            # one edge of one face, 64 new edges long
    (1, [0, 3], 2),                             # two corners across the face: nothing between them
    (10, list(range(11)), 41),                  # a row
    (10, [0, 1, 11, 12], 25),                   # a whole face
    (10, [0, 5, 10], 3),                        # hooks
])
def test_pins_on_a_finer_mesh_are_the_chosen_points_and_what_lies_between(hou, n, chosen, held):
    hou.add("flag", sheet(n, groups={"pin": chosen}))
    made = cloth.make(hou, "/obj/flag", pin="group")
    about = notes(hou, made)["pins"]
    assert made["pinned"] == about["chosen"] == len(chosen) and about["held"] == held
    assert held <= about["most"] < 1.25 * held + 4
    assert any(f"about {held} points in all" in n for n in made["notes"]) == (held > len(chosen))


def test_the_group_does_not_go_through_the_subdivide_as_it_is(hou):
    """In 22.0.508 a Subdivide put 3,136 of 4,225 points in a group of 2."""
    hou.add("flag", sheet(1, groups={"pins": [0, 1]})).shown.moving = True
    made = cloth.make(hou, "/obj/flag", pin="group")
    found = names(hou, made)
    assert found["finer_mesh"].wires() == {0: ("mark_pins", 0)} and found["keep_pins"].wires() == {0: ("finer_mesh", 0)}
    assert hou.node(made["constraints"]).wires()[0] == ("keep_pins", 0)
    assert 'inpointgroup(0, "pins", @ptnum)' in value(hou, found["mark_pins"].path(), "snippet")
    assert 'setpointgroup(0, "pins", @ptnum, f@synapse_pin > 0.999)' in value(hou, found["keep_pins"].path(), "snippet")
    assert all(value(hou, found[n].path(), "class") == "point" for n in ("mark_pins", "keep_pins"))
    hou.add("fine", sheet(40, groups={"pins": [0, 1]}))
    assert "keep_pins" not in names(hou, cloth.make(hou, "/obj/fine", pin="group")), "a fine mesh needs neither"


def test_four_corners_of_one_face_are_refused_with_a_way_out(hou):
    hou.add("flag", sheet(1, groups={"pin": [0, 1, 2, 3]}))
    assert "subdivide it first" in refused(hou, "/obj/flag", pin="group")


def test_pins_that_make_no_sense_are_refused_with_the_count(hou):
    hou.add("flat", sheet(40))
    assert "lies flat" in refused(hou, "/obj/flat", pin="top")
    assert "pinned at the top" in refused(hou, "/obj/flat", pin="group")
    hou.add("empty", sheet(40, groups={"pin": []}))
    assert "is empty" in refused(hou, "/obj/empty", pin="group")
    hou.add("most", sheet(40, groups={"pin": list(range(900))}))
    assert "900 of the 1,681 points" in refused(hou, "/obj/most", pin="group")


# ------------------------------------------------------------------ collider and ground


def test_the_collider_goes_into_the_solvers_third_input(hou):
    hou.add("flag", sheet(40, y=2.0))
    hou.add("table", box(center=(0., 0.5, 0.)))
    made = cloth.make(hou, "/obj/flag", "/obj/table")
    assert hou.node(made["constraints"]).wires() == {0: ("cloth_source", 0)}
    assert hou.node(made["solver"]).wires()[2] == ("collider_source", 0)
    assert made["collider"] == "/obj/table/OUT" and made["ground"] == 0.0
    assert hou.node("/obj/table").display, "the collider stays on show"
    assert not made["notes"]


@pytest.mark.parametrize("kind, base", [("Sphere", "convert"), ("PackedGeometry", "unpack")])
def test_a_collider_that_is_not_polygons_is_made_into_polygons(hou, kind, base):
    hou.add("flag", sheet(40, y=2.0))
    hou.add("ball", box(kinds={kind: 1}))
    made = cloth.make(hou, "/obj/flag", "/obj/ball")
    hit = hou.node(hou.node(made["solver"]).inputs()[2].path())
    assert hit.type().name() == base and hit.wires() == {0: ("collider_source", 0)}


def test_a_start_inside_the_collider_is_said_at_once(hou):
    hou.add("flag", sheet(30, y=0.0))
    table = hou.add("table", box(size=100.0, center=(0., 0., 0.)))
    table.place = Matrix(0.005)                      # half a meter across in the world
    assert any("starts inside /obj/table/OUT" in n for n in cloth.make(hou, "/obj/flag", "/obj/table")["notes"])


def test_a_bent_open_surface_is_not_taken_for_a_solid(hou):
    tent = Geo([(-1., 0., -1.), (1., 0., -1.), (1., 0., 1.), (-1., 0., 1.), (0., 2., -1.), (0., 2., 1.)],
               [[0, 4, 5, 3], [1, 2, 5, 4]])
    hou.add("flag", sheet(30, y=1.0, size=0.4))
    hou.add("tent", tent)
    assert not any("starts inside" in n for n in cloth.make(hou, "/obj/flag", "/obj/tent")["notes"])


def test_a_collider_off_to_the_side_is_said(hou):
    hou.add("flag", sheet(40, y=2.0))
    hou.add("table", box(center=(9., 0.5, 0.)))
    assert any("fall past it" in n for n in cloth.make(hou, "/obj/flag", "/obj/table")["notes"])


def test_the_ground_never_cuts_through_the_start(hou):
    hou.add("flag", sheet(40, y=0.0))               # lies on the world's floor
    assert cloth.make(hou, "/obj/flag")["ground"] == pytest.approx(-0.5)
    hou.add("low", box(center=(0., -3., 0.)))
    hou.add("high", sheet(40, y=1.0))
    made = cloth.make(hou, "/obj/high", "/obj/low")
    assert made["ground"] is None and value(hou, made["solver"], "useground") == 0, "it would never reach the collider"


# ------------------------------------------------------------------ refused


@pytest.mark.parametrize("geo, said", [
    (Geo([], [], {}), "is empty"), (Geo([(0., 0., 0.)], [], {}), "no polygons"),
    (box(kinds={"PackedGeometry": 2}), "Unpack"), (box(kinds={"VDB": 1}), "volume"),
    (box(kinds={"NURBSCurve": 1}), "curves"), (sheet(2, closed=False), "open polygons"),
    (box(kinds={"Mesh": 1}), "not all polygons"), (box(size=0.0), "no size"),
    (Geo([(math.nan, 0., 0.)] * 3, [[0, 1, 2]]), "valid position"), (None, "can't read"),
])
def test_what_cannot_be_a_cloth(hou, geo, said):
    hou.add("thing", geo)
    text = refused(hou, "/obj/thing")
    assert said in text and "/obj/thing" in text
    assert hou.node("/obj/thing").display


def test_names_that_lead_nowhere(hou):
    assert "can't find a node at /obj/gone" in refused(hou, "/obj/gone")
    hou.obj.createNode("geo", "bare")
    assert "is empty" in refused(hou, "/obj/bare")
    group = hou.obj.createNode("subnet", "group")
    assert "holds no geometry of its own" in refused(hou, "/obj/group")
    hou.add("flag", sheet(40), parent=group)
    assert "both" in refused(hou, "/obj/group/flag", "/obj/group/flag/OUT")
    hou.add("smoke", box(kinds={"VDB": 1}))
    assert "collides with polygons" in refused(hou, "/obj/group/flag", "/obj/smoke")
    assert "Which object" in refused(hou, "", "/obj/group/flag")


def test_a_locked_asset_that_cannot_be_read_is_named_as_one(hou):
    hou.add("asset", None).shown.locked = True
    assert "locked asset" in refused(hou, "/obj/asset")


def test_a_cloth_of_a_cloth_points_back_to_the_source(hou):
    hou.add("flag", sheet(40))
    made = cloth.make(hou, "/obj/flag")
    hou.steps.clear()
    said = refused(hou, made["cache"])
    assert "already a cloth" in said and "/obj/flag/OUT" in said


def test_a_second_cloth_from_one_source_is_said_to_overlap(hou):
    hou.add("flag", sheet(40))
    first = cloth.make(hou, "/obj/flag")
    assert not any("overlap" in n for n in first["notes"])
    assert any(n.startswith(first["home"] + " is a cloth from the same source") for n in cloth.make(hou, "/obj/flag")["notes"])
    hou.node(first["home"]).setDisplayFlag(False)
    hou.node("/obj/flag_cloth1").setDisplayFlag(False)
    assert not any("overlap" in n for n in cloth.make(hou, "/obj/flag")["notes"])


# ------------------------------------------------------------------ flags, names, failure


def test_past_the_start_frame_nothing_is_shown_or_hidden(hou):
    hou.now = 50.0
    flag = hou.add("flag", sheet(40))
    made = cloth.make(hou, "/obj/flag")
    assert hou.node(made["home"]).display is False and flag.display is True and not made["hid_source"]
    assert "turn on the display flag of /obj/flag_cloth" in cloth.words(made)
    assert set(hou.frames_read) == {1}, "the source is read where the simulation starts, not at the playhead"


def test_a_sop_that_is_not_on_display_hides_nothing(hou):
    flag = hou.add("flag", sheet(40))
    early = flag.createNode("null", "before_print")
    early.geo = sheet(40)
    made = cloth.make(hou, early.path())
    assert flag.display is True and not made["hid_source"]
    assert value(hou, made["home"] + "/cloth_source", "objpath1") == early.path()


def test_a_collider_in_the_same_object_stays_visible(hou):
    flag = hou.add("flag", sheet(40, y=2.0))
    table = flag.createNode("null", "table")
    table.geo = box()
    assert not cloth.make(hou, "/obj/flag", table.path())["hid_source"] and flag.display


def test_an_object_in_a_subnet_is_built_in_obj_with_its_material(hou):
    group = hou.obj.createNode("subnet", "group")
    hou.add("flag", sheet(40), parent=group).parm("shop_materialpath").set("/obj/group/red")
    for want in ("/obj/flag_cloth", "/obj/flag_cloth1"):
        made = cloth.make(hou, "/obj/group/flag")
        assert made["home"] == want and value(hou, want, "shop_materialpath") == "/obj/group/red"
    caches = {value(hou, h + "/" + json.loads(hou.node(h).userData(cloth.KEY))["cache"], "basename").replace(
        "$OS", hou.node(h + "/" + json.loads(hou.node(h).userData(cloth.KEY))["cache"]).name())
        for h in ("/obj/flag_cloth", "/obj/flag_cloth1")}
    assert len(caches) == 2, "two cloths never share a cache folder"


@pytest.mark.parametrize("step", ["cache_sim_versioned", "place", "hide"])
def test_a_failed_build_leaves_the_scene_as_it_was(hou, monkeypatch, step):
    flag = hou.add("flag", sheet(40))

    def broken(*a, **k):
        raise h22_recipes.ParmMissingError("no such parm")
    if step == "hide":                               # the flag goes off, and then Houdini complains
        def half(on, node=flag):
            node.display = on
            if not on:
                broken()
        flag.setDisplayFlag = half
    elif step == "place":
        monkeypatch.setattr(cloth, "place_node", broken)
    else:
        monkeypatch.setattr(h22_recipes, step, broken)
    with pytest.raises(h22_recipes.ParmMissingError):
        cloth.make(hou, "/obj/flag")
    assert hou.obj.children() == [flag] and flag.display is True


# ------------------------------------------------------------------ the test scene, find, words


def test_the_test_scene_needs_nothing_in_the_scene(hou):
    hou.span = ("1001", "1240")
    hou.now = 1001.0
    made = cloth.make(hou)
    assert made["points"] == 2500 and made["frames"] == [1001, 1048] and made["source"] == ""
    found = names(hou, made)
    assert value(hou, found["sheet"].path(), "rows") * value(hou, found["sheet"].path(), "cols") == 2500
    top = value(hou, found["ball"].path(), "t")[1] + value(hou, found["ball"].path(), "rad")[1]
    assert top < value(hou, found["sheet"].path(), "t")[1] and made["ground"] == 0.0
    assert hou.node(made["solver"]).wires()[2] == ("ball", 0)
    assert value(hou, made["solver"], "startframe") == 1001
    assert "falls over a ball" in cloth.words(made)


def test_find(hou):
    assert cloth.find(hou) is None
    hou.add("flag", sheet(40))
    one = cloth.make(hou, "/obj/flag")
    assert cloth.find(hou).path() == one["home"] == cloth.find(hou, "/obj/flag").path()
    two = cloth.make(hou)
    assert cloth.find(hou) is None and cloth.find(hou, two["solver"]).path() == two["home"]
    about = json.loads(hou.node(one["home"]).userData(cloth.KEY))
    assert about["start"] == 1 and about["collider"] == "" and about["ground"] == 0.0 and about["thickness"] > 0
    assert all(hou.node(one["home"] + "/" + about[k]) for k in ("constraints", "solver", "cache"))


def test_the_reply_is_plain_and_promises_nothing(hou):
    hou.add("flag", sheet(4, y=2.0))
    hou.add("table", box())
    said = cloth.words(cloth.make(hou, "/obj/flag", "/obj/table"))
    assert "light cloth" in said and "collides with /obj/table/OUT" in said and "hidden" in said
    assert "nothing was simulated or written yet" in said and "frames 1 to 240" in said
    assert "—" not in said and " - " not in said
    for word in ("good", "perfect", "silk", "cotton"):
        assert word not in said.lower()


# ------------------------------------------------------------------ the cache


def test_the_one_cache_path_takes_vellum_io(hou):
    hou.add("flag", sheet(40))
    cache = hou.node(cloth.make(hou, "/obj/flag")["cache"])
    assert cache.type().name() == "vellumio::2.0" and cache_job.is_file_cache(cache)
    assert cache_control._node(cache.path(), hou) is cache
    old = hou.node("/obj/flag").createNode("vellumio", "old")
    assert not cache_job.is_file_cache(old)
    with pytest.raises(cache_job.CacheRefusal, match="Vellum I/O SOPs"):
        cache_control._node(old.path(), hou)


def test_vellum_io_writes_the_same_folders_as_a_file_cache(hou):
    """Same path parameters, defaults and choices in the 22.0.508 list, and the same values set."""
    specs = hou.cats["Sop"]._types
    one, two = ({p["name"]: p for p in specs[t]["parms"]} for t in ("filecache::2.0", "vellumio::2.0"))
    for name in ("filemethod", "basedir", "basename", "enableversion", "version", "versionstr", "framestr", "cachename",
                 "cachedir", "filetype", "file", "sopoutput", "timedependent", "trange", "substeps"):
        for key in ("type", "default", "menu_tokens"):
            assert one[name].get(key) == two[name].get(key), (name, key)
    home = hou.obj.createNode("geo", "g")
    sim = home.createNode("vellumsolver", "sim")
    a = h22_recipes.cache_sim_versioned(sim, name="a", hou_module=hou)
    b = h22_recipes.cache_sim_versioned(sim, name="b", cache_type="vellumio", streams=3, rewire_outputs=False, hou_module=hou)
    assert [(p["parm"], p["value"]) for p in a["parms"]] + [("storage", "packed")] == [(p["parm"], p["value"]) for p in b["parms"]]


def test_wires_after_the_simulation_keep_their_stream(hou):
    home = hou.obj.createNode("geo", "g")
    sim, after = home.createNode("vellumsolver", "sim"), home.createNode("vellumpostprocess", "after")
    for i in range(3):
        after.setInput(i, sim, i)
    h22_recipes.cache_sim_versioned(sim, name="c", cache_type="vellumio", streams=3, hou_module=hou)
    assert after.wires() == {i: ("c", i) for i in range(3)}


def test_the_size_counts_the_constraints_too(hou, monkeypatch):
    hou.add("flag", sheet(40))
    cache = hou.node(cloth.make(hou, "/obj/flag")["cache"])
    sizes = {0: 1000, 1: 5000, 2: 70}
    monkeypatch.setattr(cache_job, "_geometry_bytes", lambda node, h, output=0: sizes[output])
    assert cache_job.frame_bytes(cache, hou) == 6000, "the collider passes through and is not written"
    h22_recipes.set_menu(cache, "storage", "geometry")
    assert cache_job.frame_bytes(cache, hou) == 1000
    h22_recipes.set_menu(cache, "storage", "packed")
    sizes[1] = None
    assert cache_job.frame_bytes(cache, hou) is None


def test_naming_the_cloth_or_its_solver_points_to_the_cache(hou):
    hou.add("flag", sheet(40))
    made = cloth.make(hou, "/obj/flag")
    for path in (made["home"], made["solver"]):
        said = cache_control.start(path, hou_module=hou)
        assert said["state"] == "refused" and f"Name one of these: {made['cache']}." in said["says"]
    assert "Name one" not in cache_control.start("/obj/flag", hou_module=hou)["says"]


def test_the_folder_the_solver_could_write_to_does_not_make_the_cache_old(hou):
    """With checkpoints off, Vellum Solver's folder is only a place to write, as MPM Solver's is."""
    hou.add("flag", sheet(40))
    solver = hou.node(cloth.make(hou, "/obj/flag")["solver"])
    for name in ("checkpoint_basedir", "checkpoint_basename"):
        assert smart_cache._output_gate(solver, name) == (True, "savecheckpoints")
        assert solver.parm(name) is not None and not solver.parm("savecheckpoints").eval()
