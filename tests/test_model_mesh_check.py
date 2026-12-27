"""Mesh checks on shapes built in Python, and the Houdini reader on a stand-in geometry."""
import math
import random
import struct
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import model_corpus  # noqa: E402
from synapse import model  # noqa: E402
from synapse.model import mesh_check  # noqa: E402
from synapse.model.mesh_check import (  # noqa: E402
    Mesh, check_model, face_order_sign, measure, newell, read_houdini)

# faces run counter-clockwise from outside here (sign +1) unless said
CUBE = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
OUT = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]


def box(points=CUBE, faces=OUT, **kw):
    return Mesh(list(points), [list(f) for f in faces], sign=1, **kw)


def moved(points, by=(0, 0, 0), scale=1.0):
    return [tuple(c * scale + b for c, b in zip(p, by)) for p in points]


def two(a_points, a_faces, b_points, b_faces):
    n = len(a_points)
    return (list(a_points) + list(b_points),
            [list(f) for f in a_faces] + [[i + n for i in f] for f in b_faces])


def flipped(faces):
    return [f[::-1] for f in faces]


def plate(holes=1):
    """A slab with square holes right through; top and bottom are keyhole faces."""
    def ring(x, s, y):
        return [(x - s, y, -s), (x + s, y, -s), (x + s, y, s), (x - s, y, s)]
    if holes == 1:
        points = ring(0, 2, 0) + ring(0, 2, 1) + ring(0, 1, 0) + ring(0, 1, 1)
        faces = [[0, 1, 2, 3, 0, 8, 11, 10, 9, 8], [4, 7, 6, 5, 4, 12, 13, 14, 15, 12]]
    else:
        points = [(-4, 0, -2), (4, 0, -2), (4, 0, 2), (-4, 0, 2),
                  (-4, 1, -2), (4, 1, -2), (4, 1, 2), (-4, 1, 2)]
        points += ring(-2, 1, 0) + ring(-2, 1, 1) + ring(2, 1, 0) + ring(2, 1, 1)
        faces = [[0, 1, 2, 3, 0, 8, 11, 10, 9, 8, 0, 16, 19, 18, 17, 16],
                 [4, 7, 6, 5, 4, 12, 13, 14, 15, 12, 4, 20, 21, 22, 23, 20]]
    for i in range(4):
        faces.append([i, 4 + i, 4 + (i + 1) % 4, (i + 1) % 4])
    for start in range(8, len(points), 8):
        for i in range(4):
            j = (i + 1) % 4
            faces.append([start + i, start + j, start + 4 + j, start + 4 + i])
    return points, faces


def cup(sides=24):
    profile = [(0, 0), (1, 0), (1, 2), (0.9, 2), (0.9, 0.2), (0, 0.2)]
    points, rings, faces = [], [], []
    for r, y in profile:
        if r == 0:
            points.append((0.0, y, 0.0))
            rings.append([len(points) - 1] * sides)
            continue
        rings.append(list(range(len(points), len(points) + sides)))
        points += [(r * math.cos(2 * math.pi * k / sides), y, r * math.sin(2 * math.pi * k / sides))
                   for k in range(sides)]
    for a, b in zip(rings, rings[1:]):
        for k in range(sides):
            j = (k + 1) % sides
            faces.append(list(dict.fromkeys([a[k], a[j], b[j], b[k]]))[::-1])
    return points, faces


def assert_clean(result):
    assert result["failed"] == [] and result["unsure"] == [], result
    assert result["complete"] and result["passed"]


def test_setups_are_marked_proven():
    assert model.PROVEN_IN_HOUDINI is True


@pytest.mark.parametrize("shape, holes, volume", [
    ((CUBE, OUT), 0, 1.0), (plate(), 1, 12.0), (plate(2), 2, 24.0)])
def test_closed_shapes_are_clean_and_holes_are_counted(shape, holes, volume):
    result = check_model(box(*shape))
    assert_clean(result)
    shell, = result["facts"]["shells"]
    assert shell["holes"] == holes and shell["volume"] == pytest.approx(volume)


def test_a_closed_cup_built_as_a_thick_wall_is_clean():
    result = check_model(box(*cup()))
    assert_clean(result)
    assert result["facts"]["shells"][0]["volume"] > 0


def test_an_open_mesh_is_noted_and_is_no_warning():
    result = check_model(box(faces=OUT[1:]))
    assert result["failed"] == result["unsure"] == []
    assert result["notes"] == ["Open: 4 open edges in the mesh, around 1 opening."]
    assert any("Inside-out" in line for line in result["not_checked"])


def test_two_shells_are_two_pieces_and_open_edges_name_the_piece():
    points, faces = two(CUBE, OUT, moved(CUBE, (3, 0, 0)), OUT[1:])
    result = check_model(box(points, faces, names=["body"] * 6 + ["lid"] * 5))
    assert len(result["facts"]["shells"]) == 2 and result["failed"] == []
    assert result["notes"] == ["Open: 4 open edges in 'lid', around 1 opening."]


def test_one_flipped_face_is_named():
    result = check_model(box(faces=[OUT[0][::-1]] + OUT[1:]))
    assert result["failed"][0].startswith("4 edges have faces that disagree")
    assert result["facts"]["shells"][0]["volume"] is None


def test_a_crowded_edge_fails():
    result = check_model(box(faces=OUT + [[0, 1, 7, 6]]))
    assert any(line.startswith("2 edges are shared by more than two") for line in result["failed"])


def test_two_boxes_sharing_one_edge_report_the_edge_and_no_pinch():
    other = moved(CUBE, (1, 1, 0))
    points, faces = two(CUBE, OUT, other, OUT)
    merge = {8: 6, 9: 7}
    facts = measure(points, [[merge.get(i, i) for i in f] for f in faces], 1)
    assert len(facts["crowded"]) == 1 and facts["pinched"] == []


def test_inside_out_fails_and_houdinis_order_passes():
    result = check_model(box(faces=flipped(OUT)))
    assert "inside out" in result["failed"][0] and "face 0" in result["failed"][0]
    assert_clean(check_model(Mesh(CUBE, flipped(OUT), sign=-1)))


def test_a_hollow_is_noted_and_is_no_warning():
    points, faces = two(moved(CUBE, scale=4), OUT, moved(CUBE, (1, 1, 1)), flipped(OUT))
    result = check_model(box(points, faces))
    assert result["failed"] == result["unsure"] == [] and "hollow" in result["notes"][0]


def test_unknown_face_order_is_not_called_clean_or_inside_out():
    result = check_model(Mesh(CUBE, OUT, sign=None))
    assert result["failed"] == []
    assert any("face order" in line for line in result["not_checked"])


def test_a_pinched_point_fails():
    points, faces = two(CUBE, OUT, moved(CUBE, (1, 1, 1)), OUT)
    result = check_model(box(points, [[7 if i == 8 else i for i in f] for f in faces]))
    assert result["failed"] == ["1 point pinches separate fans of faces together: "
                                "point 7 at (1, 1, 1)."]
    assert result["unsure"] == ["1 point belongs to no face: point 8 at (1, 1, 1)."]


def test_a_sliver_and_a_zero_face_fail():
    sliver = check_model(box([(0, 0, 0), (1, 0, 0), (0.5, 1e-9, 0)], [[0, 1, 2]]))
    assert sliver["failed"] == ["1 face is a sliver with almost no area: face 0."]
    zero = check_model(box(faces=OUT + [[0, 0, 0]]))
    assert any("fewer than three different points" in line for line in zero["failed"])
    assert not any("sliver" in line for line in zero["failed"])


def test_a_small_well_shaped_face_beside_a_big_one_is_no_sliver():
    points = [(0, 0, 0), (10000, 0, 0), (10000, 0, 10000), (0, 0, 10000),
              (1, 0, 1), (1.01, 0, 1), (1.005, 0, 1.0087)]
    result = check_model(box(points, [[0, 1, 2, 3], [4, 5, 6]]))
    assert result["failed"] == []


def test_a_double_sided_card_says_one_plain_line():
    faces = [[0, 1, 2, 3], [3, 2, 1, 0]]
    result = check_model(box([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], faces))
    assert result["failed"] == result["unsure"] == []
    assert result["notes"] == ["The mesh is double-sided (faces back to back)."]
    assert not any("inside out" in line or "Sharpest" in line for line in result["passed"])
    assert "No faces folded back." not in result["passed"]


def heap(count, place, inward=lambda i: i % 2, size=lambda i: 1.0):
    """``count`` cubes, each at ``place(i)``."""
    points, faces = [], []
    for i in range(count):
        n = len(points)
        points += moved(CUBE, place(i), size(i))
        faces += [[v + n for v in f] for f in (flipped(OUT) if inward(i) else OUT)]
    return box(points, faces)


@pytest.fixture
def compared(monkeypatch):
    """How many pairs of pieces were compared: the work itself, since a stopwatch measures the machine too."""
    made, real = [], mesh_check._Boxes.__init__

    def init(self, shells):
        made.append(self)
        real(self, shells)
    monkeypatch.setattr(mesh_check._Boxes, "__init__", init)
    return lambda: sum(boxes.looked for boxes in made)


def anywhere(across):
    spot = random.Random(1)
    return lambda i: [spot.random() * across for _ in range(3)]


def as_stored(value):
    """The number as Houdini keeps a position, in 32 bits."""
    return struct.unpack("f", struct.pack("f", value))[0]


@pytest.mark.parametrize("place", [lambda i: (3 * (i % 110), 0, 3 * (i // 110)), lambda i: (0, 0, 0), anywhere(2),
                                   anywhere(5000)], ids=["in rows", "on one spot", "in a heap", "far apart"])
@pytest.mark.parametrize("stored", [float, as_stored])
def test_many_inward_pieces_need_no_look_at_every_other(compared, place, stored):
    mesh = heap(4000, place)
    mesh.points = [tuple(map(stored, p)) for p in mesh.points]
    result = check_model(mesh)
    assert sum("is inside out" in line for line in result["failed"]) == 2000
    assert compared() < 4000


@pytest.mark.parametrize("wall, away", [(.1, 0), (1e-4, 0), (1e-2, 5000)])
def test_a_thin_wall_still_makes_a_hollow(wall, away):
    points, faces = two(moved(CUBE, (away,) * 3), OUT, moved(CUBE, (away + wall,) * 3, 1 - 2 * wall), flipped(OUT))
    result = check_model(box([tuple(map(as_stored, p)) for p in points], faces))
    assert result["failed"] == [] and "hollow" in result["notes"][0]


def test_a_heap_of_many_sizes_ends_and_says_what_it_left_out(compared, monkeypatch):
    size = random.Random(2)
    monkeypatch.setattr(mesh_check, "BOX_PAIRS", 5000)
    result = check_model(heap(1000, anywhere(1), size=lambda i: 0.6 + 0.3 * size.random()))
    assert compared() <= 5000 + 500                     # one more look for each piece after that
    assert any("too much lies around to tell" in line for line in result["not_checked"])
    assert not any("not inside out" in line for line in result["passed"])


def test_a_box_inside_one_of_many_others_is_still_a_hollow():
    points, faces = two(moved(CUBE, scale=40), OUT, moved(CUBE, (33, 17, 9)), flipped(OUT))
    result = check_model(box(points, faces))
    assert result["failed"] == result["unsure"] == [] and "hollow" in result["notes"][0]


def test_folded_faces_are_unsure():
    flap = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0.1, 0.9, 0.001)]
    assert check_model(box(flap, [[0, 1, 2], [1, 0, 3]]))["unsure"] == []        # one fold, as on a pleat
    points, faces = model_corpus.grid(4, 4, lambda u, v: (u * 4, 0.0, v * 4))
    points[12] = (2.6, 0.01, 4.4)                                               # dragged over its neighbors
    assert any("folded back" in line for line in check_model(box(points, faces))["unsure"])
    assert not any("Scans" in line for line in check_model(box(points, faces))["unsure"])
    points, faces = model_corpus.grid(80, 80, lambda u, v: (u * 80, 0.0, v * 80))
    faces = [t for f in faces for t in ([f[0], f[1], f[2]], [f[0], f[2], f[3]])]
    points[40 * 81 + 40] = (42.5, 0.0, 40.0)
    assert any("Scans and reduced meshes" in line for line in check_model(box(points, faces))["unsure"])


def test_a_face_that_crosses_itself_is_unsure_and_a_concave_one_is_not():
    square, dart = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(0, 0, 0), (2, 0, 0), (.4, .4, 0), (0, 2, 0)]
    ell = [(0, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0), (1, 2, 0), (0, 2, 0)]
    for good in (square, dart, ell):
        assert check_model(box(good, [list(range(len(good)))]))["unsure"] == []
    bow = [(2.5, 0, 0)] + square[1:]                                    # a corner dragged past the next one
    crossed = ell[:2] + [(-.5, 1, 0)] + ell[3:]
    for bad in (bow, crossed):
        assert check_model(box(bad, [list(range(len(bad)))]))["unsure"] == [
            "1 face crosses itself like a bow tie: face 0."]


def test_a_star_drawn_in_one_line_crosses_and_a_bent_hexagon_does_not():
    star = [(math.cos(4 * math.pi * k / 5), math.sin(4 * math.pi * k / 5), 0) for k in range(5)]
    assert "bow tie" in check_model(box(star, [[0, 1, 2, 3, 4]]))["unsure"][0]
    rng = random.Random(3)
    for _ in range(400):                       # a sheet folded over on itself by 150 degrees
        a, s = math.radians(150), [1 + rng.uniform(-.3, .3) for _ in range(6)]
        flat = [(s[k] * math.cos(k * math.pi / 3), s[k] * math.sin(k * math.pi / 3)) for k in range(6)]
        bent = [(x, y, 0) if x < .2 else (.2 + (x - .2) * math.cos(a), y, (x - .2) * math.sin(a)) for x, y in flat]
        assert not any("bow tie" in line for line in check_model(box(bent, [list(range(6))]))["unsure"])


def test_faces_with_very_many_corners_cannot_stall_the_check():
    n = 1500
    star = [((1 + .2 * (k % 2)) * math.cos(2 * math.pi * k / n), (1 + .2 * (k % 2)) * math.sin(2 * math.pi * k / n), 0)
            for k in range(n)]
    points = [p for z in range(60) for p in moved(star, (0, 0, z))]
    result = check_model(box(points, [list(range(z * n, z * n + n)) for z in range(60)]))
    assert result["unsure"] == [] and "Whether 55 faces with many corners cross themselves." in result["not_checked"]


def test_a_quad_on_a_sharp_wrinkle_is_not_called_crossed():
    def cloth(u, v):
        return u, .06 * math.sin(u * 90) * math.sin(v * 70), v
    points = [cloth(i / 60, j / 60) for j in range(61) for i in range(61)]
    faces = [[j * 61 + i, (j + 1) * 61 + i, (j + 1) * 61 + i + 1, j * 61 + i + 1] for j in range(60) for i in range(60)]
    assert not any("bow tie" in line for line in check_model(box(points, faces))["unsure"])


def test_the_limits_are_in_the_answer():
    assert "points out of place that don't fold or cross a face" in check_model(box())["not_checked"][-1]


def test_a_whole_copy_in_the_same_place_is_unsure():
    points, faces = two(CUBE, OUT, CUBE, OUT)
    assert check_model(box(points, faces))["unsure"][0].startswith("6 faces lie exactly on another face")


def test_a_piece_beside_a_box_corner_is_inside_out_and_no_hollow():
    """An L of two boxes has a big box around it, but the space under it is outside."""
    ell = [(0, 0, 0), (4, 0, 0), (4, 1, 0), (1, 1, 0), (1, 4, 0), (0, 4, 0)]
    points = ell + [(x, y, 4) for x, y, _ in ell]
    faces = [[5, 4, 3, 2, 1, 0], [6, 7, 8, 9, 10, 11]] + [[k, (k + 1) % 6, 6 + (k + 1) % 6, 6 + k] for k in range(6)]
    result = check_model(box(*two(points, faces, moved(CUBE, (2, 2, 1)), flipped(OUT))))
    assert "Piece 2" in result["failed"][0] and "inside out" in result["failed"][0]
    result = check_model(box(*two(points, faces, moved(CUBE, (.2, .2, 1), .5), flipped(OUT))))
    assert result["failed"] == [] and "hollow" in result["notes"][0]


def test_names_hide_a_seam_only_between_two_names():
    half = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    one = two(half, [[0, 1, 2, 3]], moved(half, (1, 0, 0)), [[0, 1, 2, 3]])
    both = two(*one, moved(one[0], (0, 5, 0)), one[1])
    assert check_model(box(*both, names=["a", "a", "b", "b"]))["unsure"][0].startswith("4 open edges lie")


def test_no_faces_is_never_clean():
    result = check_model(box(faces=[]))
    assert not result["complete"] and result["passed"] == []
    assert result["not_checked"] and result["unsure"]


def test_over_budget_says_how_many_faces_were_not_read():
    result = check_model(box(), budget=5)
    assert not result["complete"] and result["passed"] == []
    assert "6 faces" in result["not_checked"][0] and "None of them were read" in result["not_checked"][0]


def test_bad_positions_and_bad_point_numbers():
    result = check_model(box([(math.nan, 0, 0)] + CUBE[1:]))
    assert "point 0" in result["failed"][0] and not result["complete"]
    with pytest.raises(ValueError):
        measure(CUBE, [[0, 1, 99]])


def test_nameless_faces_are_noted_only_when_others_are_named():
    assert_clean(check_model(box(names=[""] * 6)))
    result = check_model(box(names=["body"] * 4 + ["", ""]))
    assert result["unsure"] == [] and result["notes"] == ["2 faces have no piece name while others do: face 4; face 5."]


def test_backward_normals_are_unsure_and_flat_uvs_are_noted():
    good = [tuple(c / math.sqrt(sum(x * x for x in newell(CUBE, f))) for c in newell(CUBE, f))
            for f in OUT for _ in f]
    square = [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert_clean(check_model(box(normals=good, uv=square * 6)))
    bad = [tuple(-c for c in n) for n in good[:4]] + good[4:]
    result = check_model(box(normals=bad, uv=[(0, 0)] * 4 + square * 5))
    assert result["unsure"] == ["1 face has all its normals pointing behind it: face 0."]
    assert result["notes"] == ["1 face has no area in UV: face 0."]


def test_faces_that_meet_without_being_joined_are_unsure_unless_they_are_named_parts():
    half = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    points, faces = two(half, [[0, 1, 2, 3]], moved(half, (1, 0, 0)), [[0, 1, 2, 3]])
    result = check_model(box(points, faces))
    assert result["unsure"][0].startswith("2 open edges lie on another open edge")
    assert check_model(box(points, faces, names=["left", "right"]))["unsure"] == []


def test_no_clean_model_gets_a_warning():
    """False alarms count more than misses: one wrong warning and nobody reads the rest."""
    said = [(family, r["failed"] + r["unsure"]) for seed in range(12) for family, mesh in model_corpus.clean(seed)
            for r in [check_model(mesh)] if r["failed"] or r["unsure"]]
    assert said == []


#: Faults that a good mesh can have too, so some are let through on purpose: a lid that isn't there, a sharp fold.
PARTLY = {"a face missing": .4, "a point pulled over its neighbors": .9}


@pytest.mark.parametrize("fault", model_corpus.FAULTS)
def test_planted_faults_are_named(fault):
    plant, words = model_corpus.FAULTS[fault]
    where = ("notes",) if fault in model_corpus.NOTED else ("failed", "unsure")
    found = [any(w in line for w in (words if isinstance(words, tuple) else (words,)) for key in where for line in r[key])
             for seed in range(12) for _, mesh in model_corpus.clean(seed)
             for bad in [plant(mesh, random.Random(seed))] if bad for r in [check_model(bad)]]
    assert len(found) > 10 and sum(found) >= PARTLY.get(fault, .99) * len(found)


def rotation(rng):
    q = [rng.gauss(0, 1) for _ in range(4)]
    n = math.sqrt(sum(c * c for c in q))
    w, x, y, z = (c / n for c in q)
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


@pytest.mark.parametrize("scale", [1e-6, 1.0, 1e6])
@pytest.mark.parametrize("shape, volume", [((CUBE, OUT), 1.0), (plate(2), 24.0)])
def test_turning_moving_and_scaling_change_nothing(scale, shape, volume):
    points, faces = shape
    rng = random.Random(7)
    for _ in range(10):
        turn = rotation(rng)
        shift = [rng.uniform(-100, 100) * scale for _ in range(3)]
        there = [tuple(sum(r * c for r, c in zip(row, p)) * scale + s
                       for row, s in zip(turn, shift)) for p in points]
        result = check_model(box(there, faces))
        assert_clean(result)
        assert result["facts"]["shells"][0]["volume"] == pytest.approx(volume * scale ** 3, rel=1e-6)


def test_face_order_is_read_from_the_programs_normals():
    for faces in (OUT, flipped(OUT)):
        unit = dict(enumerate(newell(CUBE, f) for f in faces))
        assert face_order_sign(CUBE, faces, unit) == 1
        assert face_order_sign(CUBE, faces, {i: tuple(-c for c in n) for i, n in unit.items()}) == -1
    assert face_order_sign(CUBE, OUT, {0: (0, 0, 0)}) is None


# ------------------------------------------------------------------ stand-in hou.Geometry

class Kind:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class Point:
    def __init__(self, number):
        self._number = number

    def number(self):
        return self._number


class Prim:
    def __init__(self, geo, verts, kind="Polygon", closed=True):
        self.geo, self.verts, self.kind, self.closed = geo, verts, kind, closed
        self.stored = []                       # where Houdini stores each corner, first corner first

    def type(self):
        return Kind(self.kind)

    def points(self):
        return tuple(Point(n) for n in self.verts)

    def vertices(self):
        return tuple(types.SimpleNamespace(linearNumber=lambda at=at: at) for at in self.stored)

    def isClosed(self):
        return self.closed

    def normal(self):
        # Houdini's own normal points out of a face that runs clockwise from outside
        v = newell(self.geo.pts, self.verts)
        n = math.sqrt(sum(c * c for c in v))
        return tuple(-c / n for c in v)


class Attrib:
    def __init__(self, size):
        self._size = size

    def size(self):
        return self._size


class Geo:
    """``turned`` faces went through a Reverse node: Houdini lists the corners backwards from the first
    and leaves them stored where they were (22.0.508). ``vertex`` values are given in stored order."""

    def __init__(self, points, faces, extra=(), names=None, vertex=None, turned=()):
        self.pts = list(points)
        self.prims_ = [Prim(self, list(f)) for f in faces]
        self.prims_[:0] = [Prim(self, v, kind, closed) for v, kind, closed in extra]
        self.names, self.vertex = names, vertex or {}
        at = 0
        for number, prim in enumerate(self.prims_):
            prim.stored = list(range(at, at + len(prim.verts)))
            at += len(prim.verts)
            if number in turned:
                prim.stored[1:], prim.verts[1:] = prim.stored[:0:-1], prim.verts[:0:-1]

    def intrinsicValue(self, name):
        return {"primitivecount": len(self.prims_), "pointcount": len(self.pts),
                "vertexcount": sum(len(p.verts) for p in self.prims_)}[name]

    def pointFloatAttribValues(self, name):
        assert name == "P"
        return tuple(c for p in self.pts for c in p)

    def iterPrims(self):
        return iter(self.prims_)

    def countPrimType(self, kind):
        return sum(p.kind == kind for p in self.prims_)

    def prim(self, number):
        return self.prims_[number]

    def findPrimAttrib(self, name):
        return Attrib(1) if name == "name" and self.names else None

    def primStringAttribValues(self, name):
        return tuple(self.names)

    def findVertexAttrib(self, name):
        return Attrib(len(self.vertex[name][0])) if name in self.vertex else None

    def findPointAttrib(self, name):
        return None

    def vertexFloatAttribValues(self, name):
        return tuple(c for v in self.vertex[name] for c in v)


class Node:
    def __init__(self, geo):
        self.geo = geo

    def geometry(self):
        return self.geo


def test_reader_takes_a_node_and_measures_the_face_order():
    mesh = read_houdini(Node(Geo(CUBE, flipped(OUT), names=["body"] * 6)))
    assert mesh.sign == -1 and mesh.faces == flipped(OUT) and mesh.names == ["body"] * 6
    assert_clean(check_model(Node(Geo(CUBE, flipped(OUT)))))


def test_reader_says_what_it_skipped_and_keeps_houdinis_numbers_and_vertex_order():
    extra = [([0, 1, 2], "Polygon", False), ([3], "PackedGeometry", True), ([4], "VDB", True)]
    uv = [(9.0, 9.0, 0.0)] * 5 + [(u, v, 0.0) for _ in range(6)
                                  for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))]
    mesh = read_houdini(Geo(CUBE, flipped(OUT), extra=extra, vertex={"uv": uv}))
    assert mesh.numbers == list(range(3, 9)) and mesh.uv[:2] == [(0, 0, 0), (1, 0, 0)]
    result = check_model(Geo(CUBE, flipped(OUT)[1:], extra=extra))
    assert not result["complete"]
    assert result["not_checked"][:3] == [
        "Not read: 1 curves.",
        "Not read: 1 packed pieces (unpack them to check inside).",
        "Not read: 1 volumes."]


@pytest.mark.parametrize("corners", [[0, 1, 2], []])
def test_reader_does_not_read_vertex_values_past_a_polysoup(corners):
    uv = [(0.0, 0.0, 0.0)] * (len(corners) + 24)
    geo = Geo(CUBE, flipped(OUT), extra=[(corners, "PolySoup", True)], vertex={"uv": uv, "N": uv})
    result = check_model(geo)
    assert not result["complete"]
    assert any("Shading normals and UVs" in line for line in result["not_checked"])
    assert not any("mesh has none" in line for line in result["not_checked"])
    assert not any("UV" in line or "normal" in line for line in result["unsure"])


@pytest.mark.parametrize("geo, words", [
    (None, "no geometry"),
    (Geo([(0, 0, 0)], []), "no faces"),
    (object(), "could not be read"),
])
def test_reader_says_why_it_could_not_read(geo, words):
    result = check_model(Node(geo))
    assert words in result["not_checked"][0] and not result["complete"] and result["passed"] == []


def test_reader_stops_at_the_budget_before_reading():
    geo = Geo(CUBE, OUT)
    geo.pointFloatAttribValues = geo.iterPrims = None
    mesh = read_houdini(geo, budget=5)
    assert mesh.unread_faces == 6 and "None of the 6 faces were read" in mesh.unread[0]
    assert check_model(geo, budget=5)["passed"] == []
