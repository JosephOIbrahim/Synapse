"""``synapse.groom.groom_check``: a clean groom is quiet, and each planted fault says its own line."""
from __future__ import annotations

import math
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from synapse import groom  # noqa: E402
from synapse.groom import groom_check as gc  # noqa: E402

RINGS, SEGS = 40, 80


def _sphere(r=1.0):
    pts = [(r * math.sin(math.pi * i / RINGS) * math.cos(2 * math.pi * j / SEGS),
            r * math.cos(math.pi * i / RINGS),
            r * math.sin(math.pi * i / RINGS) * math.sin(2 * math.pi * j / SEGS))
           for i in range(RINGS + 1) for j in range(SEGS)]
    faces = [(i * SEGS + j, i * SEGS + (j + 1) % SEGS, (i + 1) * SEGS + (j + 1) % SEGS,
              (i + 1) * SEGS + j) for i in range(RINGS) for j in range(SEGS)]
    return pts, faces


def _hairs(r=1.0, count=300, npts=6):
    """Hairs rooted at triangle centers of the faceted sphere, growing straight out."""
    pts, faces = _sphere(r)
    out = []
    for k in range(count):
        f = faces[SEGS * 3 + (k * 7) % (len(faces) - SEGS * 6)]
        a, b, c = (np.array(pts[i]) for i in f[:3])
        root = (a + b + c) / 3
        n = root / np.linalg.norm(root)
        out.append([tuple(root + n * (0.1 * r) * i / (npts - 1)) for i in range(npts)])
    return out


def _widths(curves, r=1.0, root=0.002):
    return [[root * r * (1 - 0.8 * i / max(1, len(c) - 1)) for i in range(len(c))] for c in curves]


def _groom(curves, r=1.0, widths=None, **kw):
    kw.setdefault("orient", [(0, 0, 0, 1)] * sum(map(len, curves)))
    return gc.curves_from_lists(curves, _widths(curves, r) if widths is None else widths, **kw)


def _skin(r=1.0, **kw):
    return gc.skin_from_faces(*_sphere(r), **kw)


def _move(P, angle=0.7, shift=(3.0, 1.0, -2.0)):
    c, s = math.cos(angle), math.sin(angle)
    return P @ np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]]) + np.array(shift)


def _frames(curves, skin, groom_P=None, skin_P=None):
    from dataclasses import replace
    return [(1, curves, skin),
            (2, replace(curves, P=curves.P if groom_P is None else groom_P),
             replace(skin, P=skin.P if skin_P is None else skin_P))]


def _failed(curves, skin=None, **kw):
    return gc.check_groom([(1, curves, _skin() if skin is None else skin)], **kw)["failed"]


def _only(lines, *words):
    assert len(lines) == 1, lines
    for word in words:
        assert word in lines[0], lines


def test_package_is_proven():
    assert groom.PROVEN_IN_HOUDINI is True


@pytest.mark.parametrize("r", [1e-4, 1.0, 1e5])
def test_clean_groom_is_quiet_at_any_scale(r):
    rep = gc.check_groom([(1, _groom(_hairs(r), r), _skin(r))])
    assert rep["failed"] == [] and rep["unsure"] == []
    assert any("Every root read is within" in line for line in rep["passed"])
    assert not any("good" in line.lower() for key in ("passed", "failed") for line in rep[key])


@pytest.mark.parametrize("r", [1e-4, 1e5])
def test_lifted_root_is_caught_at_any_scale(r):
    hairs = _hairs(r)
    hairs[5] = [tuple(np.array(p) * 1.02) for p in hairs[5]]
    _only(_failed(_groom(hairs, r), _skin(r)), "1 root is off", "curve 5")


def test_first_three_curve_numbers():
    hairs = _hairs()
    for k in (4, 9, 12, 30):
        hairs[k] = [tuple(np.array(p) * 1.05) for p in hairs[k]]
    _only(_failed(_groom(hairs)), "4 roots are off", "curves 4, 9, 12)", "worst")


def test_whole_groom_far_off_is_said_to_be_sampled(monkeypatch):
    monkeypatch.setattr(gc, "FAR_EXACT", 10)
    hairs = [[tuple(np.array(p) * 3) for p in c] for c in _hairs()]
    lines = _failed(_groom(hairs, widths=_widths(hairs)))
    off = [line for line in lines if "off the polygon skin" in line]
    assert "300 roots are off" in off[0] and "sample" in off[0]


def test_tip_to_root():
    hairs = _hairs()
    hairs[7] = hairs[7][::-1]
    _only(_failed(_groom(hairs)), "tip to root", "curve 7")


def test_no_width():
    _only(_failed(gc.curves_from_lists(_hairs(), None)), "No width")


def test_zero_width_away_from_the_tip_and_negative_width():
    hairs = _hairs()
    w = _widths(hairs)
    w[3][2] = 0.0
    w[4][-1] = -0.001
    _only(_failed(_groom(hairs, widths=w)), "zero away from the tip", "curves 3, 4)")


def test_zero_width_at_the_tip_is_taper():
    hairs = _hairs()
    w = _widths(hairs)
    for row in w:
        row[-1] = 0.0
    assert _failed(_groom(hairs, widths=w)) == []
    hairs[7] = hairs[7][::-1]                     # its tip is now its first point
    w[7] = w[7][::-1]
    _only(_failed(_groom(hairs, widths=w)), "tip to root", "curve 7")


def test_thick_width():
    hairs = _hairs()
    w = _widths(hairs)
    w[11][0] = 0.02
    _only(_failed(_groom(hairs, widths=w)), "fortieth", "curve 11", "0.02")


def test_constant_width_is_unsure_not_failed():
    hairs = _hairs()
    rep = gc.check_groom([(1, _groom(hairs, widths=[[0.001] * len(c) for c in hairs]), _skin())])
    assert rep["failed"] == []
    _only(rep["unsure"], "same from root to tip")


def test_no_rest_on_hair_or_skin():
    _only(_failed(_groom(_hairs(), rest=False)), "No rest position on the hair")
    _only(_failed(_groom(_hairs()), _skin(rest=False)), "No rest position on the skin")


@pytest.mark.parametrize("orient, word", [(None, "No orient"), ((0, 0, 0, 2), "unit quaternion")])
def test_orient_is_only_a_note(orient, word):
    hairs = _hairs()
    values = None if orient is None else [orient] * (len(hairs) * 6)
    rep = gc.check_groom([(1, _groom(hairs, orient=values), _skin())])
    assert rep["failed"] == []
    _only(rep["unsure"], word)


@pytest.mark.parametrize("kind", ["nurbs", "bezier"])
def test_smooth_curves(kind):
    c = _groom(_hairs(), kind=kind)
    rep = gc.check_groom([(1, c, _skin())])
    assert rep["failed"] == []
    _only(rep["unsure"], "Vellum")
    _only(_failed(c, for_vellum=True), "Vellum")


def test_short_curve():
    hairs = _hairs()
    hairs[2] = hairs[2][:1]
    _only(_failed(_groom(hairs)), "fewer than two points", "curve 2")


def test_duplicate_root():
    hairs = _hairs()
    hairs.append(list(hairs[8]))
    _only(_failed(_groom(hairs)), "another curve's root", "curve 300")


def test_empty_groom():
    _only(_failed(gc.curves_from_lists([])), "empty")


def test_rigid_motion_shows_no_drift_and_moving_rest_is_caught():
    c, skin = _groom(_hairs()), _skin()
    rep = gc.check_groom(_frames(c, skin, _move(c.P), _move(skin.P)))
    assert rep["failed"] == []
    assert rep["facts"]["root_drift"]["worst"] < 1e-8
    from dataclasses import replace
    moving = _frames(c, skin, _move(c.P), _move(skin.P))
    moving[1] = (2, replace(moving[1][1], rest=_move(c.rest)), moving[1][2])
    _only(gc.check_groom(moving)["failed"], "Rest is moving")


def test_one_root_slides():
    c, skin = _groom(_hairs()), _skin()
    P = c.P.copy()
    root = P[60]                                  # root of curve 10
    tangent = np.cross(root, (0, 1, 0))
    P[60:66] += 0.01 * tangent / np.linalg.norm(tangent)
    _only(gc.check_groom(_frames(c, skin, P))["failed"], "1 root drifts", "curve 10")


def test_hair_left_behind_by_the_mesh():
    c, skin = _groom(_hairs()), _skin()
    rep = gc.check_groom(_frames(c, skin, skin_P=_move(skin.P)))
    _only(rep["failed"], "300 roots drift")


def test_count_changes():
    c, skin = _groom(_hairs()), _skin()
    _only(gc.check_groom([(1, c, skin), (2, _groom(_hairs(count=299)), skin)])["failed"],
          "count changes", "flicker")


def test_no_skin_is_said():
    rep = gc.check_groom([(1, _groom(_hairs()), None)])
    assert rep["failed"] == []
    assert any("no mesh to compare" in line and "tip to root" in line for line in rep["not_checked"])


def test_sampling_is_announced():
    rep = gc.check_groom([(1, _groom(_hairs()), _skin())], max_curves=100)
    assert rep["failed"] == []
    assert any("Read 100 of 300 curves (a sample)" in line for line in rep["not_checked"])
    assert rep["facts"]["curves_read"] == 100


def test_grid_matches_brute_force():
    rng = np.random.default_rng(1)
    pts = rng.random((400, 3))
    skin = gc.skin_from_faces(pts[:150], rng.integers(0, 150, (200, 3)).tolist())
    grid = gc.SkinGrid(skin)
    q = rng.random((200, 3)) * 1.4 - 0.2
    dist, _, _, exact = grid.nearest(q)
    T = grid.T
    for p, d, ok in zip(q, dist, exact):
        near = gc._closest_on_triangles(np.tile(p, (len(T), 1)), T[:, 0], T[:, 1], T[:, 2])
        true = np.linalg.norm(near - p, axis=1).min()
        assert d == pytest.approx(true) if ok else d <= true + 1e-12


def _plane(n=20, s=10.0):
    pts = [(s * i / n - s / 2, 0.0, s * j / n - s / 2)
           for i in range(n + 1) for j in range(n + 1)]
    faces = [(i * (n + 1) + j, i * (n + 1) + j + 1, (i + 1) * (n + 1) + j + 1,
              (i + 1) * (n + 1) + j) for i in range(n) for j in range(n)]
    return pts, faces


def _spots(count, gap):
    return [(gap * (i % 20) - 4, 0.0, gap * (i // 20) - 4) for i in range(count)]


def _upright(spots, length, lift=0.0, npts=5):
    return [[(x, lift + length * k / (npts - 1), z) for k in range(npts)] for x, _, z in spots]


def test_each_curve_is_judged_against_its_own_length():
    short = _upright(_spots(240, 0.3), 0.2)
    long = _upright([(x, 0, z + 4) for x, _, z in _spots(60, 0.3)], 10.0)
    widths = [[0.004] * 4 + [0.001]] * 240 + [[0.02, 0.015, 0.01, 0.008, 0.003]] * 60
    skin = gc.skin_from_faces(*_plane(20, 20.0))
    assert _failed(gc.curves_from_lists(short + long, widths), skin) == []


@pytest.mark.parametrize("mane", [60, 400])
def test_lifted_short_hair_beside_long_hair(mane):
    fuzz = _upright(_spots(60, 0.3), 0.2, lift=0.05)
    long = _upright([(x, 0, z + 5) for x, _, z in _spots(mane, 0.3)], 20.0)
    widths = [[0.004] * 4 + [0.002]] * (60 + mane)
    lines = _failed(gc.curves_from_lists(fuzz + long, widths),
                    gc.skin_from_faces(*_plane(40, 30.0)))
    _only(lines, "60 roots are off")


def test_long_hair_within_its_own_tolerance_on_a_dense_skin():
    hairs = _upright(_spots(100, 0.05), 10.0, lift=0.05)     # tolerance 0.1, faces 0.02
    lines = _failed(gc.curves_from_lists(hairs, [[0.02] * 4 + [0.01]] * 100),
                    gc.skin_from_faces(*_plane(500, 10.0)))
    assert lines == []


@pytest.mark.parametrize("sunk", [0.012, 0.02, 0.03])
def test_flat_fur_with_sunk_roots_is_not_called_tip_to_root(sunk):
    hairs = [[(x, -sunk, z), (x + 0.3, 0.05, z), (x + 0.6, 0.04, z), (x + 1.0, 0.0, z)]
             for x, _, z in _spots(20, 0.4)]
    lines = _failed(gc.curves_from_lists(hairs, [[0.01, 0.008, 0.005, 0.002]] * 20),
                    gc.skin_from_faces(*_plane(200, 20.0)))
    _only(lines, "20 roots are off")


def test_reversed_hairs_on_a_dense_skin():
    hairs = [c[::-1] for c in _upright(_spots(100, 0.05), 0.4)]
    lines = _failed(gc.curves_from_lists(hairs, [[0.002, 0.004, 0.004, 0.004, 0.004]] * 100),
                    gc.skin_from_faces(*_plane(500, 10.0)))
    _only(lines, "100 curves run tip to root")


def _pair_report(a, b):
    curves = [[tuple(p), tuple(p + np.array([0, 1.0, 0]))] for p in (a, b)]
    return gc.check_groom([(1, gc.curves_from_lists(curves, [[0.001, 0.0005]] * 2), None)])


@pytest.mark.parametrize("part", [0.0, 0.25, 0.5, 0.95])
def test_every_pair_inside_the_tolerance_is_met(part):
    rng = np.random.default_rng(3)
    for _ in range(300):
        a, u = rng.uniform(-1, 1, 3), rng.normal(size=3)
        rep = _pair_report(a, a + u / np.linalg.norm(u) * part * 1e-3)
        assert any("another curve's root" in line for line in rep["failed"])
        assert not any("share" in line or "within" in line for line in rep["passed"])


@pytest.mark.parametrize("length", [4.0, 30.0])
def test_random_scatter_does_not_alarm_and_a_copy_in_it_does(length):
    rng = np.random.default_rng(2)
    roots = np.c_[rng.uniform(-20, 20, 20000), np.zeros(20000), rng.uniform(-20, 20, 20000)]
    hairs = [[tuple(p), tuple(p + [0, length, 0])] for p in roots]
    rep = gc.check_groom([(1, gc.curves_from_lists(hairs, [[0.005, 0.001]] * 20000), None)])
    assert rep["failed"] == []
    assert any("No two curves read have roots within" in line for line in rep["passed"])
    hairs.append(hairs[17])
    rep = gc.check_groom([(1, gc.curves_from_lists(hairs, [[0.005, 0.001]] * 20001), None)])
    _only(rep["failed"], "1 curve starts", "curve 20000")


def test_thousands_of_roots_on_one_spot_stay_small():
    rng = np.random.default_rng(4)
    hairs = [[tuple(p), (0.0, 1.0, 0.0)] for p in rng.normal(scale=1e-9, size=(20000, 3))]
    rep = gc.check_groom([(1, gc.curves_from_lists(hairs, [[0.005, 0.001]] * 20000), None)])
    assert any("19,999 curves start" in line for line in rep["failed"])


def test_one_huge_face_in_a_dense_skin_stays_small():
    import tracemalloc
    pts, faces = _plane(45, 1.0)
    n = len(pts)
    pts += [(-300.0, -1.0, -300.0), (-300.0, -1.0, 300.0), (300.0, -1.0, 300.0), (300.0, -1.0, -300.0)]
    faces.append((n, n + 1, n + 2, n + 3))
    hairs = _upright([(x / 100, 0, z / 100) for x, _, z in _spots(1000, 2.0)], 0.05)
    hairs = [[(x * 0.5, y, z * 0.5) for x, y, z in c] for c in hairs]
    c = gc.curves_from_lists(hairs, [[0.001] * 4 + [0.0005]] * 1000)
    skin = gc.skin_from_faces(pts, faces)
    tracemalloc.start()
    try:
        rep = gc.check_groom([(1, c, skin)])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert rep["failed"] == []
    assert peak < 100e6, peak


# --------------------------------------------------------------------------- the Houdini reader


class _Type:
    Polygon, NURBSCurve, BezierCurve, PackedGeometry, PolySoup = (object() for _ in range(5))


class _Point:
    def __init__(self, i):
        self.i = i

    def number(self):
        return self.i


class _Prim:
    def __init__(self, ids, kind, closed):
        self.ids, self.kind, self.closed = ids, kind, closed

    def type(self):
        return self.kind

    def numVertices(self):
        return len(self.ids)

    def isClosed(self):
        return self.closed

    def points(self):
        return [_Point(i) for i in self.ids]


class _Geo:
    """Read methods only: any write is an AttributeError."""

    def __init__(self, P, prims, point=None):
        self.P, self.prims, self.point = P, prims, dict(point or {})

    def intrinsicValue(self, name):
        return {"pointcount": len(self.P), "primitivecount": len(self.prims)}[name]

    def iterPrims(self):
        return iter(self.prims)

    def pointFloatAttribValues(self, name):
        values = self.P if name == "P" else self.point[name]
        return tuple(np.asarray(values, float).ravel().tolist())

    def findPointAttrib(self, name):
        return True if name == "P" or name in self.point else None

    def findVertexAttrib(self, name):
        return None

    findPrimAttrib = findGlobalAttrib = findVertexAttrib


class _Node:
    def __init__(self, at_frame):
        self.at_frame, self.asked = at_frame, []

    def geometry(self):
        return self.at_frame(1)

    def geometryAtFrame(self, frame):
        self.asked.append(frame)
        return self.at_frame(frame)

    def parent(self):
        return None


class _Hou:
    primType = _Type

    def frame(self):
        return 1

    def setFrame(self, frame):
        raise AssertionError("the playhead moved")


def _groom_geo(hairs, extra=()):
    c = _groom(hairs)
    at = 0
    prims = []
    for hair in hairs:
        prims.append(_Prim(list(range(at, at + len(hair))), _Type.Polygon, False))
        at += len(hair)
    return _Geo(c.P, prims + list(extra),
                {"rest": c.rest, "orient": c.orient, "width": c.width})


def _skin_geo(P=None):
    pts, faces = _sphere()
    P = np.array(pts) if P is None else P
    return _Geo(P, [_Prim(list(f), _Type.Polygon, True) for f in faces], {"rest": np.array(pts)})


def test_reader_reads_frames_and_writes_nothing():
    hairs = _hairs()
    node = _Node(lambda f: _groom_geo(hairs))
    mesh = _Node(lambda f: _skin_geo())
    rep = gc.read_houdini(_Hou(), node, mesh, frames=[1, 24])
    assert rep["failed"] == [] and rep["unsure"] == []
    assert node.asked == mesh.asked == [1, 24]
    assert any("counts hold on frames 1, 24" in line for line in rep["passed"])
    assert rep["facts"]["root_drift"]["worst"] < 1e-8


def test_reader_current_frame_only():
    node = _Node(lambda f: _groom_geo(_hairs()))
    rep = gc.read_houdini(_Hou(), node)
    assert node.asked == [] and rep["failed"] == []
    assert any("no mesh to compare" in line for line in rep["not_checked"])


def test_reader_skips_closed_polygons_without_a_false_count_change():
    extra = [_Prim([0, 1, 2], _Type.Polygon, True)]
    node = _Node(lambda f: _groom_geo(_hairs(), extra))
    rep = gc.read_houdini(_Hou(), node, frames=[1, 2])
    assert rep["failed"] == []
    assert any("1 primitive(s) aren't open curves" in line for line in rep["not_checked"])


def test_reader_reads_a_nurbs_curve():
    geo = _groom_geo(_hairs())
    geo.prims[0].kind = _Type.NURBSCurve
    geo.prims[0].isClosed = None                  # not asked of a NURBS curve
    rep = gc.read_houdini(_Hou(), _Node(lambda f: geo), _Node(lambda f: _skin_geo()))
    _only([line for line in rep["unsure"] if "Vellum" in line], "1 curve is NURBS", "curve 0")


def test_reader_says_packed_is_unread():
    packed = _Geo(np.zeros((1, 3)), [_Prim([0], _Type.PackedGeometry, False)])
    rep = gc.read_houdini(_Hou(), _Node(lambda f: packed))
    assert rep["failed"] == [] and rep["passed"] == []
    assert any("packed primitive(s) were not read" in line for line in rep["not_checked"])


def test_reader_does_not_measure_against_a_skin_it_cannot_read():
    soup = _Geo(np.zeros((3, 3)), [_Prim([0, 1, 2], _Type.PolySoup, True)])
    rep = gc.read_houdini(_Hou(), _Node(lambda f: _groom_geo(_hairs())), _Node(lambda f: soup))
    assert rep["failed"] == []
    assert any("isn't all polygons" in line for line in rep["not_checked"])


def test_reader_out_of_time_says_what_it_did_not_read():
    rep = gc.read_houdini(_Hou(), _Node(lambda f: _groom_geo(_hairs())), budget_s=-1)
    assert rep["passed"] == []
    assert any("Ran out of time" in line for line in rep["not_checked"])


def test_reader_samples_past_the_limit_and_says_so(monkeypatch):
    monkeypatch.setattr(gc, "MAX_CURVES", 100)
    hairs = _hairs()
    geo = _groom_geo(hairs)
    geo.findVertexAttrib = lambda name: True if name == "width" else None
    geo.vertexFloatAttribValues = lambda name: tuple(geo.point["width"].tolist())
    rep = gc.read_houdini(_Hou(), _Node(lambda f: geo), _Node(lambda f: _skin_geo()))
    assert rep["failed"] == []
    assert any("Read 100 of 300 curves" in line for line in rep["not_checked"])


def test_reader_compares_in_world_space():
    class Obj:
        def __init__(self, x):
            self.x = x

        def worldTransformAtTime(self, time):
            m = np.eye(4)
            m[3, 0] = self.x * time
            return type("M", (), {"asTuple": lambda _: tuple(m.ravel())})()

    hou = _Hou()
    hou.frameToTime = lambda frame: float(frame)
    hairs = _hairs()
    node, mesh = _Node(lambda f: _groom_geo(hairs)), _Node(lambda f: _skin_geo())
    node.parent, mesh.parent = (lambda: Obj(2.0)), (lambda: Obj(2.0))
    assert gc.read_houdini(hou, node, mesh, frames=[1, 5])["failed"] == []
    mesh.parent = lambda: Obj(0.0)
    assert any("off the polygon skin" in line
               for line in gc.read_houdini(hou, node, mesh)["failed"])


def test_module_never_imports_hou_or_sets_the_frame():
    text = Path(gc.__file__).read_text(encoding="utf-8")
    assert "import hou" not in text and "setFrame" not in text


# --------------------------------------------------------------------------- later frames, far away


def _later(curves, change):
    P = np.array(curves.P, float)
    change(P)
    return gc.check_groom(_frames(curves, _skin(), groom_P=P))


def test_hair_that_breaks_on_a_later_frame_fails():
    curves = _groom(_hairs())
    _only([x for x in _later(curves, lambda P: P.__setitem__((3, 1), np.nan))["failed"] if "numbers" in x],
          "1 curve has", "frame 2")
    rep = _later(curves, lambda P: P.__setitem__(5, 1e9))         # the first hair's tip
    _only([x for x in rep["unsure"] if "twice" in x], "1 curve is", "frame 2")
    assert not any("later frames" in x for x in rep["passed"])


def test_hair_that_collapses_on_a_later_frame_is_not_passed():
    rep = _later(_groom(_hairs()), lambda P: P.__setitem__(slice(1, 6), P[0]))
    _only([x for x in rep["unsure"] if "half" in x], "1 curve is")


def test_steady_hair_passes_and_says_what_one_frame_was_read_for():
    rep = _later(_groom(_hairs()), lambda P: None)
    assert any("later frames" in x for x in rep["passed"])
    assert any("Width" in x and "frame 1 only" in x for x in rep["not_checked"])


def _far(lift, at=5000.0):
    curves = [[(x + at, y, z) for x, y, z in c] for c in _upright(_spots(200, 0.3), 0.1, lift)]
    pts, faces = _plane(20, 20.0)
    skin = gc.skin_from_faces([(x + at, y, z) for x, y, z in pts], faces, rest=pts)
    return gc.check_groom([(1, gc.curves_from_lists(curves, [[0.002, 0.002, 0.002, 0.001, 0.0005]] * 200), skin)])


def test_far_from_the_origin_floating_hair_still_fails():
    assert any("off the polygon skin" in x for x in _far(0.03)["failed"])


def test_far_from_the_origin_the_check_says_it_is_coarser():
    rep = _far(0.0)
    assert not any("skin" in x for x in rep["failed"] if "Rest" not in x and "rest" not in x)
    assert any("too coarse" in x for x in rep["unsure"]) and not any("Every root" in x for x in rep["passed"])


def test_close_roots_far_away_are_not_called_doubled():
    at = 50000.0
    curves = [[(at + 0.004 * i, 0.0, 0.0), (at + 0.004 * i, 0.1, 0.0)] for i in range(40)]
    rep = gc.check_groom([(1, gc.curves_from_lists(curves, [[0.001, 0.0005]] * 40), None)])
    assert not any("root" in x for x in rep["failed"]) and any("can't place roots" in x for x in rep["unsure"])
    curves[7] = curves[6]
    rep = gc.check_groom([(1, gc.curves_from_lists(curves, [[0.001, 0.0005]] * 40), None)])
    assert any("of another curve's root" in x for x in rep["failed"])
