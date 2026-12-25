"""What the camera can see, from the scene: the plain arithmetic, and real OpenUSD.

The USD half needs ``pxr`` (Houdini has it, or pip usd-core) and skips without it. There
the answers are held against OpenUSD's own camera and frustum, not against this code.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from synapse.sight import framing, words  # noqa: E402
from synapse.sight.contract import FAULT, OK, UNSURE, Check  # noqa: E402

IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
LENS = framing.Lens(IDENTITY, -.5, .5, -.5, .5, near=1.0, far=100.0)


def cube(x, y, depth, half):
    return [(x + a * half, y + b * half, -depth + c * half) for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)]


@pytest.mark.parametrize("points, where, sides", [
    (cube(0, 0, 5, .5), "inside", ()),
    (cube(0, 0, .85, .05), "too_near", ()),
    (cube(0, 0, 1, .1), "cut_near", ()),
    (cube(0, 0, 200, 1), "too_far", ()),
    (cube(0, 0, 100, 1), "cut_far", ()),
    (cube(0, 0, -5, .5), "behind", ()),
    (cube(20, 0, 5, .5), "outside", ("right",)),
    (cube(0, 20, 5, .5), "outside", ("top",)),
    (cube(-2.5, 0, 5, .5), "cut_edge", ("left",)),
    (cube(0, 0, 5, 4), "cut_edge", ("left", "right", "top", "bottom")),
])
def test_where_a_cube_is(points, where, sides):
    got = framing.place(points, LENS)
    assert (got.where, got.sides) == (where, sides)


def test_picture_positions_run_from_the_top_left():
    x0, y0, x1, y1 = framing.place([(-1, 1, -4), (0, 1, -4)], LENS).box
    assert (x0, y0, x1, y1) == (.25, .25, .5, .25)


def test_a_flat_lens_does_not_shrink_with_distance():
    flat = framing.Lens(IDENTITY, -5, 5, -5, 5, 1, 1000, flat=True)
    assert framing.place(cube(3, 0, 10, 1), flat).box == framing.place(cube(3, 0, 900, 1), flat).box


@pytest.mark.parametrize("checks, says", [
    ([Check("clipping", FAULT, {"object": "/World/chair", "camera": "/cams/wide", "where": "too_near", "nearest": .8,
                                "farthest": .9, "near": 1., "far": 1e4})],
     "/cams/wide cuts away /World/chair: it is 0.8 to 0.9 away and near clipping is at 1."),
    ([Check("in_view", FAULT, {"object": "/World/chair", "camera": "/cams/wide", "where": "outside", "sides": ("left",)})],
     "/World/chair is out of view of /cams/wide, past the left edge."),
    ([Check("materials", FAULT, {"count": 3, "bare": 3, "object": "/a"})], "None of the 3 objects has a material."),
    ([Check("materials", FAULT, {"count": 1, "bare": 1, "object": "/a"})], "The only object has no material."),
    ([Check("lights", UNSURE, {"count": 4, "default": 4})],
     "All 4 lights are still at default brightness, which may be meant."),
    ([Check("camera", FAULT, {"camera": ""})], "No camera is set."),
    ([Check("empty", FAULT, {})], "Nothing stands out from the background in the render."),
    ([Check("bright", FAULT, {"share": .6})], "60% of the render is pure white or close to it."),
    ([Check("empty", OK), Check("dark", OK), Check("bright", OK), Check("noise", OK)],
     "Checked the render: it is not empty, not too dark or blown out, not noisy."),
])
def test_one_plain_line(checks, says):
    assert words.check_lines(checks, where="the render") == (says,)


def test_the_most_useful_line_comes_first_and_the_rest_is_counted():
    checks = [Check("lights", UNSURE, {"count": 1}), Check("noise", FAULT, {"share": .7}), Check("dark", UNSURE, {}),
              Check("materials", FAULT, {"count": 2, "bare": 2, "object": "/a"}), Check("empty", FAULT, {})]
    lines = words.check_lines(checks)
    assert lines[0].startswith("Nothing stands out") and lines[-1].startswith("2 more things") and len(lines) == 4


def test_a_long_or_broken_name_stays_on_one_short_line():
    facts = {"object": "/a\n" + "b" * 400, "camera": "/c" * 200, "where": "cut_near", "nearest": 1 / 3, "farthest": 2 / 3,
             "near": .5, "far": 1e6, "more": 12}
    (line,) = words.check_lines([Check("clipping", UNSURE, facts)])
    assert "\n" not in line and len(line) <= words.LINE


# -- against real OpenUSD ---------------------------------------------------------

@pytest.fixture(scope="module")
def usd():
    return pytest.importorskip("pxr.Usd", reason="needs OpenUSD")


def stage_with(half=.05, near=1.0, distance=.85, move=(0, 0, 0), light=None, material=False, aspect_high=20.0):
    from pxr import Gf, Usd, UsdGeom, UsdLux, UsdShade
    stage = Usd.Stage.CreateInMemory()
    cam = UsdGeom.Camera.Define(stage, "/cams/wide")
    cam.CreateClippingRangeAttr(Gf.Vec2f(near, 10000))
    cam.CreateHorizontalApertureAttr(20.0), cam.CreateVerticalApertureAttr(aspect_high)
    cam.CreateFocalLengthAttr(50.0)
    UsdGeom.XformCommonAPI(cam).SetTranslate(Gf.Vec3d(0, 0, distance))
    mesh = UsdGeom.Mesh.Define(stage, "/World/chair/seat")
    mesh.CreatePointsAttr([Gf.Vec3f(*(half * v for v in p)) for p in cube(0, 0, 0, 1)])
    mesh.CreateFaceVertexCountsAttr([4]), mesh.CreateFaceVertexIndicesAttr([0, 1, 3, 2])
    UsdGeom.XformCommonAPI(UsdGeom.Xform.Define(stage, "/World/chair")).SetTranslate(Gf.Vec3d(*move))
    lamp = UsdLux.RectLight.Define(stage, "/lights/key")
    if light is not None:
        lamp.CreateExposureAttr(light)
    if material:
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(UsdShade.Material.Define(stage, "/mats/wood"))
    return stage


def by_name(checks):
    return {c.name: c for c in checks}


def test_near_clipping_that_hides_the_subject(usd):
    for subject in ("/World/chair", ""):
        checks = framing.see(stage_with(), "/cams/wide", subject=subject)
        assert by_name(checks)["clipping"].answer == FAULT
        assert "cuts away /World/chair" in words.check_lines(checks)[0]
        assert by_name(checks)["materials"].answer == FAULT and by_name(checks)["lights"].answer == UNSURE
        assert framing.subject_box(checks) is None


def test_a_good_shot_has_nothing_to_say(usd):
    checks = framing.see(stage_with(near=.01, light=4.0, material=True), "/cams/wide", subject="/World/chair")
    assert {c.answer for c in checks} == {OK}
    x0, y0, x1, y1 = framing.subject_box(checks)
    assert x0 == pytest.approx(1 - x1) and 0 < x0 < .5
    assert words.check_lines(checks) == ("Checked the picture: /World/chair is in the camera's view.",)


def test_subject_out_of_frame_missing_or_empty(usd):
    got = lambda **k: by_name(framing.see(stage_with(near=.01, **k), "/cams/wide", subject="/World/chair"))["in_view"]  # noqa: E731
    assert got(move=(3, 0, 0)).facts["sides"] == ("right",)
    assert got(move=(.17, 0, 0)).facts["where"] == "cut_edge"
    assert got(move=(0, 0, 5)).facts["where"] == "behind"
    checks = framing.see(stage_with(), "/cams/wide", subject="/World/no")
    assert by_name(checks)["in_view"].answer == UNSURE
    assert by_name(framing.see(stage_with(), "/cams/no"))["camera"].answer == FAULT


def test_a_wide_picture_shows_more_to_the_sides(usd):
    stage = stage_with(near=.01, move=(.17, 0, 0))
    look = lambda **k: by_name(framing.see(stage, "/cams/wide", subject="/World/chair", **k))["in_view"].answer  # noqa: E731
    assert (look(), look(aspect=2.0), look(aspect=2.0, policy="adjustApertureHeight")) == (FAULT, OK, FAULT)


def test_an_unnamed_object_out_of_frame_is_not_a_fault(usd):
    from pxr import Gf, UsdGeom
    stage = stage_with(near=.01, light=1.0, material=True)
    far = UsdGeom.Sphere.Define(stage, "/World/tree")
    UsdGeom.XformCommonAPI(far).SetTranslate(Gf.Vec3d(500, 0, 0))
    checks = by_name(framing.see(stage, "/cams/wide"))
    assert checks["in_view"].answer == OK and "clipping" not in checks


def test_a_broken_stage_is_could_not_tell(usd):
    (check,) = framing.see(object(), "/cams/wide")
    assert check.answer == UNSURE and words.check_lines([check])[0].startswith("Could not tell")


def test_against_openusd_on_random_cameras(usd, count=600):
    """OpenUSD's camera and frustum say which points of a shape can be seen."""
    from pxr import Gf, Usd, UsdGeom
    rng = random.Random(20261224)
    tally = {}
    for _ in range(count):
        stage = stage_with(half=rng.uniform(.05, 1), near=rng.choice((.01, .5, 1, 3)), distance=0,
                           move=(rng.uniform(-1.5, 1.5), rng.uniform(-1.5, 1.5), rng.uniform(-9, 1)),
                           aspect_high=rng.uniform(8, 40))
        cam = UsdGeom.Camera(stage.GetPrimAtPath("/cams/wide"))
        cam.GetFocalLengthAttr().Set(rng.uniform(12, 80))
        cam.CreateHorizontalApertureOffsetAttr(rng.choice((0, 0, 4)))
        cam.CreateVerticalApertureOffsetAttr(rng.choice((0, 0, -3)))
        cam.CreateClippingRangeAttr(Gf.Vec2f(cam.GetClippingRangeAttr().Get()[0], rng.choice((4, 1e4))))
        if rng.random() < .2:
            cam.CreateProjectionAttr("orthographic")
            cam.GetHorizontalApertureAttr().Set(60.), cam.GetVerticalApertureAttr().Set(40.)
        UsdGeom.XformCommonAPI(cam).SetRotate(Gf.Vec3f(rng.uniform(-15, 15), rng.uniform(-15, 15), rng.uniform(-90, 90)))
        frustum = cam.GetCamera(Usd.TimeCode.Default()).frustum
        mesh = stage.GetPrimAtPath("/World/chair/seat")
        move = UsdGeom.Xformable(mesh).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        corners = [move.Transform(Gf.Vec3d(p)) for p in UsdGeom.Mesh(mesh).GetPointsAttr().Get()]
        lo, hi = Gf.Vec3d(corners[0]), Gf.Vec3d(corners[-1])
        # The whole cube, not only its corners, on a grid.
        grid = [Gf.Vec3d(*(lo[i] + (hi[i] - lo[i]) * t[i] / 8 for i in range(3)))
                for t in ((a, b, c) for a in range(9) for b in range(9) for c in range(9))]
        inside = [frustum.Intersects(p) for p in grid]
        checks = by_name(framing.see(stage, "/cams/wide", subject="/World/chair"))
        got = checks.get("in_view") or checks["clipping"]
        where = got.facts["where"]
        truth = "all" if all(inside) else "none" if not any(inside) else "some"
        said = "all" if where == "inside" else "none" if where in framing.UNSEEN else "some"
        if said != truth:
            # Allowed: within 1% of an edge. Also a shape that clipping cuts and whose
            # other part passes the frame by: "cut away" is a fault either way.
            wider = Gf.Frustum(frustum)
            window = wider.GetWindow()
            wider.SetWindow(Gf.Range2d(window.GetMin() - window.GetSize() * .01, window.GetMax() + window.GetSize() * .01))
            near = [wider.Intersects(p) for p in grid]
            careful = (said, truth) == ("some", "none") and where in ("cut_near", "cut_far")
            assert near != inside or careful, (where, truth, got.facts)
            tally["careful"] = tally.get("careful", 0) + careful
        tally[said, truth] = tally.get((said, truth), 0) + 1
    careful = tally.pop("careful", 0)
    print(tally, "careful:", careful)
    assert min(sum(v for (s, _), v in tally.items() if s == k) for k in ("all", "none", "some")) > count * .05
    assert sum(v for (s, t), v in tally.items() if s != t) < count * .05
