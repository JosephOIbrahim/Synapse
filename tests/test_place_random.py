"""Cameras worked out for random subjects, looked through with USD's own lens."""
from __future__ import annotations

import math
import random

import pytest

pytest.importorskip("pxr")
from pxr import Gf, Usd, UsdGeom

from synapse.scene_recipes import placing
from synapse.scene_recipes.contract import SceneFacts
from synapse.scene_recipes.rigging import _APERTURE, aim


def through(place, turn, focal, aspect, bounds):
    """``(farthest corner in half pictures, all in front)`` from a USD camera at these six numbers."""
    stage = Usd.Stage.CreateInMemory()
    cam = UsdGeom.Camera.Define(stage, "/cam")
    UsdGeom.XformCommonAPI(cam).SetTranslate(Gf.Vec3d(*place))
    UsdGeom.XformCommonAPI(cam).SetRotate(Gf.Vec3f(*turn))
    gf = cam.GetCamera(Usd.TimeCode.Default())
    gf.focalLength, gf.horizontalAperture, gf.verticalAperture = focal, _APERTURE, _APERTURE / aspect
    gf.clippingRange = Gf.Range1f(1e-3, 1e9)
    frustum = gf.frustum
    full = frustum.ComputeViewMatrix() * frustum.ComputeProjectionMatrix()
    spots = [Gf.Vec3d(*c) for c in placing.corners(bounds)]
    front = all((s - frustum.position) * frustum.ComputeViewDirection() > 0 for s in spots)
    return max(max(abs(full.Transform(s)[0]), abs(full.Transform(s)[1])) for s in spots), front, frustum


def a_box(rng):
    size = [10 ** rng.uniform(-2, 3) for _ in range(3)]
    low = [rng.uniform(-500, 500) for _ in range(3)]
    return tuple(low), tuple(a + b for a, b in zip(low, size))


@pytest.mark.parametrize("seed", range(4))
def test_new_cameras_hold_their_subject(seed):
    rng = random.Random(seed)
    for _ in range(150):
        bounds, up, aspect = a_box(rng), rng.choice("YZ"), rng.choice((16 / 9, 1.0, 2.39, .5625))
        given = {"side": rng.choice(placing.SIDES), "height": rng.choice(placing.HEIGHTS), "framing": rng.choice(tuple(placing.FRAMINGS)),
                 "focal_length": rng.choice((None, 18.0, 35.0, 135.0)), "aspect": aspect}
        facts = SceneFacts(parent="/stage", parent_exists=True, category="Lop", editable=True, display=None, display_known=True,
                           nodes=(), prims=(), bounds=bounds, up_axis=up)
        plan, said = placing.prepare_camera(facts, given, bounds)
        p = plan.nodes[-1]["parms"]
        place, turn = tuple(p[k] for k in ("tx", "ty", "tz")), tuple(p[k] for k in ("rx", "ry", "rz"))
        fill, front, frustum = through(place, turn, p["focalLength"], aspect, bounds)
        assert front and fill == pytest.approx(placing.FRAMINGS[given["framing"]], rel=.02), (bounds, up, given, fill)
        axis = "XYZ".index(up)
        look = frustum.ComputeViewDirection()[axis]
        assert (look > 0) == (given["height"] == "low"), (bounds, up, given, look)
        assert math.degrees(math.asin(max(-1, min(1, look)))) == pytest.approx(said["tilt"], abs=.1)
        assert frustum.ComputeUpVector()[axis] >= -1e-6                        # never upside down
        if given["height"] == "low":
            assert place[axis] >= bounds[0][axis]                             # never under the ground it stands on


@pytest.mark.parametrize("seed", range(4))
def test_a_turned_camera_keeps_its_height_and_its_place_when_it_can(seed):
    rng = random.Random(100 + seed)
    kept = 0
    for _ in range(150):
        bounds, up = a_box(rng), rng.choice("YZ")
        centre, radius = placing.measure(bounds)
        eye = tuple(c + rng.uniform(-12, 12) * radius for c in centre)
        turned = placing.turned(bounds, eye, up, 50.0, _APERTURE, _APERTURE / (16 / 9), .9)
        if turned is None:
            continue
        place, target, moved = turned
        fill, front, _f = through(place, aim(place, target, up), 50.0, 16 / 9, bounds)
        assert front and fill <= (.91 if moved else 1.001), (bounds, eye, fill)
        axis = "XYZ".index(up)
        assert place[axis] == pytest.approx(eye[axis], rel=1e-6)
        if not moved:
            kept += 1
            assert place == pytest.approx(eye)
    assert kept > 30
