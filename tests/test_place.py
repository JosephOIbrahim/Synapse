"""place_camera and place_light: what the model meant goes in, and the stage holds it afterwards."""
from __future__ import annotations

import math

import pytest

pytest.importorskip("pxr")

import scene_recipe_stand_in as stand_in
from synapse.core.errors import SynapseUserError
from synapse.scene_recipes import placing


def shape(hou, name, at, scale, prim=None, kind="cube"):
    """A box or ball at ``at``, on the end of the chain and on display."""
    stage = hou.node("/stage")
    node = stage.createNode(kind, name)
    node._values.update({"at": at, "scale": scale, **({"prim": prim} if prim else {})})
    if stage.displayNode():
        node.setInput(0, stage.displayNode())
    node.setDisplayFlag(True)
    return node


@pytest.fixture()
def hou(monkeypatch):
    """A tall rock on a wide ground, far from the origin."""
    hou = stand_in.scene(with_geometry=False)
    stand_in.install(monkeypatch, hou)
    shape(hou, "ground", (20, 0, 0), (100, .01, 100))
    shape(hou, "rock", (20, 3, 5), (2, 3, 2), "/world/rock")
    hou._undo.clear()
    return hou


@pytest.fixture()
def place(hou):
    from synapse.server.handlers_node import NodeHandlerMixin
    from synapse.server.handlers_place import PlaceHandlerMixin
    from synapse.server.handlers_solaris_graph import SolarisGraphMixin

    class Handler(PlaceHandlerMixin, SolarisGraphMixin, NodeHandlerMixin):
        def _handle_set_parm(self, payload):
            with hou.undos.group("SYNAPSE: set"):
                for name, value in payload["parms"].items():
                    hou.node(payload["node"]).parm(name).set(value)
            return {"status": "set", "undo": {"label": "SYNAPSE: set"}}
    handler = Handler()

    def call(what, /, **given):
        return getattr(handler, "_handle_place_" + what)(given)
    return call


def seen(hou, camera, path, aspect=16 / 9):
    """How much of half the picture the prim at ``path`` needs, worked out with USD alone: 1 is the edge."""
    from pxr import Gf, Usd, UsdGeom
    stage = hou.node("/stage").displayNode().stage()
    cam = UsdGeom.Camera(stage.GetPrimAtPath(camera)).GetCamera(Usd.TimeCode.Default())
    cam.verticalAperture = cam.horizontalAperture / aspect
    frustum = cam.frustum
    full = frustum.ComputeViewMatrix() * frustum.ComputeProjectionMatrix()
    box = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"]).ComputeWorldBound(stage.GetPrimAtPath(path)).ComputeAlignedRange()
    spots = [full.Transform(Gf.Vec3d(box.GetCorner(i))) for i in range(8)]
    assert all((Gf.Vec3d(box.GetCorner(i)) - frustum.position) * frustum.ComputeViewDirection() > 0 for i in range(8)), "behind the lens"
    return max(max(abs(s[0]), abs(s[1])) for s in spots)


def looks(hou, prim):
    """The way a camera or light points, from the stage."""
    from pxr import Gf, UsdGeom
    at = UsdGeom.Xformable(hou.node("/stage").displayNode().stage().GetPrimAtPath(prim)).ComputeLocalToWorldTransform(0)
    return at.ExtractTranslation(), at.TransformDir(Gf.Vec3d(0, 0, -1)).GetNormalized()


# -- a new camera ------------------------------------------------------------------------

@pytest.mark.parametrize("side", placing.SIDES)
@pytest.mark.parametrize("height", placing.HEIGHTS)
def test_the_subject_fills_the_picture_and_is_all_in_it(hou, place, side, height):
    made = place("camera", subject=["rock"], side=side, height=height)
    assert made["subject"] == ["/world/rock"] and made["in_picture"] == ["/world/rock"], made
    assert .8 < seen(hou, made["camera"], "/world/rock") < .95
    position, way = looks(hou, made["camera"])
    assert position[1] > 0                                          # never under the ground
    assert made["looks"].startswith({"low": "up", "eye": "down", "high": "down", "top": "down"}[height])
    assert (way[1] > 0) == (height == "low")
    if height != "top":
        assert (position[0] < 20) == ("left" in side) or "left" not in side and "right" not in side
        assert (position[2] > 5) == (not side.startswith("back")) or side in ("left", "right")


def test_close_cuts_the_subject_off_and_wide_leaves_room(hou, place):
    close, wide = (place("camera", subject=["rock"], framing=f)["camera"] for f in ("close", "wide"))
    assert seen(hou, close, "/world/rock") > 1.5 and seen(hou, wide, "/world/rock") < .45


def test_the_ground_is_left_out_of_everything_and_the_answer_says_so(hou, place):
    made = place("camera")
    assert "ground" in made["subject"][0] and .8 < seen(hou, made["camera"], "/world/rock") < .95


def test_a_given_distance_and_lens_are_kept(hou, place):
    far = place("camera", subject=["rock"], distance=40)
    assert far["distance"] == pytest.approx(40) and .8 < seen(hou, far["camera"], "/world/rock") < .95
    both = place("camera", subject=["rock"], distance=40, focal_length=24)
    assert both["focal_length"] == 24 and both["distance"] == pytest.approx(40)


def test_the_render_settings_shape_is_used(hou, place):
    stage = hou.node("/stage")
    settings = stage.createNode("karmarendersettings", "karma")
    settings._values.update({"resolutionx": 1000, "resolutiony": 2000})
    settings.setInput(0, stage.displayNode())
    settings.setDisplayFlag(True)
    made = place("camera", subject=["rock"], name="tall")
    assert .8 < seen(hou, made["camera"], "/world/rock", aspect=.5) < .95
    assert (made["wired_after"], made["wired_before"]) == ("rock", "karma") and made["display_node"] == "/stage/karma"


def test_one_undo_takes_it_back(hou, place):
    before = hou.state()
    place("camera", subject=["rock"])
    hou.undos.performUndo()
    assert hou.state() == before


@pytest.mark.parametrize("given, said", [
    ({"subject": ["tree"]}, "no tree on the stage"), ({"side": "north"}, "front_left"), ({"focal_length": "wide"}, "number"),
    ({"parent": "/obj"}, "stage network"), ({"name": "my cam"}, "node name"), ({"after": "nothing"}, "no node"),
    ({"camera": "/obj/cam1"}, "/obj"), ({"camera": "cam9"}, "cam9")])
def test_what_cannot_be_done_changes_nothing_and_says_why(hou, place, given, said):
    hou.node("/obj").createNode("cam", "cam1")
    before = hou.state()
    with pytest.raises(SynapseUserError) as refused:
        place("camera", **{"subject": ["rock"], **given})
    assert said in str(refused.value) + str(getattr(refused.value, "suggestion", "")) and hou.state() == before


def test_two_prims_of_one_name_are_asked_about(hou, place):
    shape(hou, "rock2", (0, 0, 0), (1, 1, 1), "/other/rock")
    with pytest.raises(SynapseUserError, match="2 prims are called rock.*/world/rock"):
        place("camera", subject=["rock"])


@pytest.mark.parametrize("name", ["/world/rock/edge", "rock_side", "rockEdge", "middle of the rock", "rock's edge"])
def test_a_part_without_a_prim_stands_for_its_whole_and_says_so(hou, place, name):
    for what, given in (("camera", {}), ("light", {"kind": "area"})):
        done = place(what, subject=[name], **given)
        assert done["status"] == "created" and "whole of /world/rock" in done["part_note"] and name in done["part_note"]
    assert "part_note" not in place("camera", subject=["rock"])


@pytest.mark.parametrize("name,low,high", [("rim of the rock", 5.1, 6), ("rock_top", 5.1, 6), ("/world/rock/base", 0, .9)])
@pytest.mark.parametrize("framing", ["close", None])
def test_a_part_at_an_end_gets_the_camera_there(hou, place, name, low, high, framing):
    done = place("camera", subject=[name], side="front", **({"framing": framing} if framing else {}))
    aim_, axis = looks(hou, done["camera"])
    along = [a + (5 - aim_[2]) / axis[2] * d for a, d in zip(aim_, axis)]                # where it looks, in the rock's middle
    assert low <= along[1] <= high and "no prim of its own, so the camera is aimed at the" in done["part_note"] and "not_whole_in_picture" not in done
    assert done["distance"] < place("camera", subject=["rock"])["distance"] and done["aimed_at"].startswith(("the top of /world/rock", "the bottom of /world/rock"))


def test_a_wheels_rim_is_no_top(hou, place):
    shape(hou, "tire", (0, 1, 0), (1, 1, .2), "/car/tire")
    assert "the whole of /car/tire" in place("camera", subject=["rim of the tire"])["part_note"]


def test_a_part_with_a_prim_of_its_own_is_that_prim(hou, place):
    shape(hou, "vase", (0, 1, 0), (1, 1, 1), "/world/vase/body"), shape(hou, "vase_rim", (0, 2, 0), (1, .1, 1), "/world/vase/rim")
    for name in ("rim of the vase", "vase_rim", "/world/vase/rim"):
        done = place("camera", subject=[name])
        assert done["subject"] == ["/world/vase/rim"] and "part_note" not in done


@pytest.mark.parametrize("name", ["rock_lamp", "/world/rock/lamp", "table", "top", "/world/stone/top", "rock_ground_edge"])
def test_another_thing_is_no_part(hou, place, name):
    before = hou.state()
    with pytest.raises(SynapseUserError, match="there is no .* on the stage"):
        place("camera", subject=[name])
    assert hou.state() == before


def test_a_part_of_two_rocks_is_asked_about(hou, place):
    shape(hou, "rock2", (0, 0, 0), (1, 1, 1), "/other/rock")
    with pytest.raises(SynapseUserError, match="there is no rock_top"):
        place("camera", subject=["rock_top"])


def test_an_old_camera_isnt_turned_to_the_whole_for_a_part(hou, place):
    camera_at(hou, tx=0, ty=2, tz=40)
    before = hou.state()
    with pytest.raises(SynapseUserError, match="no prim of its own. The nearest is /world/rock"):
        place("camera", camera="shot_cam", subject=["rock_top"])
    assert hou.state() == before


# -- a camera that is there -----------------------------------------------------------------

def camera_at(hou, **parms):
    stage = hou.node("/stage")
    node = stage.createNode("camera", "shot_cam")
    for name, value in parms.items():
        node.parm(name).set(value)
    node.setInput(0, stage.displayNode())
    node.setDisplayFlag(True)
    hou._undo.clear()
    return node


def test_a_camera_that_looks_away_is_turned_where_it_stands(hou, place):
    camera_at(hou, tx=20, ty=3, tz=60, ry=140, focalLength=35)
    made = place("camera", camera="shot_cam", subject=["rock"])
    assert made["status"] == "changed" and made["moved"] is False and made["in_picture"] == ["/world/rock"]
    assert hou.node("/stage/shot_cam").parm("tz").eval() == 60 and seen(hou, made["camera"], "/world/rock") < .95


def test_a_camera_too_near_backs_away_level(hou, place):
    camera_at(hou, tx=20, ty=2, tz=9, focalLength=50)
    made = place("camera", camera="/stage/shot_cam", subject=["rock"])
    assert made["moved"] is True and seen(hou, made["camera"], "/world/rock") < .95
    node = hou.node("/stage/shot_cam")
    assert node.parm("ty").eval() == 2 and node.parm("tx").eval() == pytest.approx(20) and node.parm("tz").eval() > 9


def test_another_side_moves_it_and_keeps_the_lens(hou, place):
    camera_at(hou, tx=20, ty=3, tz=60, focalLength=85)
    made = place("camera", camera="shot_cam", subject=["rock"], side="left", height="low")
    position, way = looks(hou, made["camera"])
    assert position[0] < 20 and way[1] > 0 and hou.node("/stage/shot_cam").parm("focalLength").eval() == 85


def test_a_camera_with_look_at_is_left_alone(hou, place):
    camera_at(hou, tx=20, tz=60, lookatenable=True)
    before = hou.state()
    with pytest.raises(SynapseUserError, match="look-at is on"):
        place("camera", camera="shot_cam", subject=["rock"])
    assert hou.state() == before


# -- lights ---------------------------------------------------------------------------------

@pytest.mark.parametrize("kind, usd", [("sun", "DistantLight"), ("sky", "DomeLight"), ("area", "RectLight"), ("disk", "DiskLight"), ("sphere", "SphereLight")])
def test_the_light_has_the_type_that_was_asked_for(hou, place, kind, usd):
    made = place("light", kind=kind, subject=["rock"])
    prim = hou.node("/stage").displayNode().stage().GetPrimAtPath(made["light"])
    assert made["type"] == usd and prim.GetTypeName().startswith(usd) and "not_as_planned" not in made
    if kind != "sky":
        position, way = looks(hou, made["light"])
        aimed = (math.dist(position, (20, 3, 5)), (type(position)(20, 3, 5) - position).GetNormalized() * way)
        assert aimed[1] == pytest.approx(1, abs=1e-5)
    if kind == "sun":
        assert prim.GetAttribute("inputs:normalize").Get() == 1


def test_late_afternoon_is_a_low_warm_sun_and_a_cool_sky(hou, place):
    sun = place("light", kind="sun", height="low", color="warm", side="right")
    sky = place("light", kind="sky", color="cool")
    assert -looks(hou, sun["light"])[1][1] == pytest.approx(math.sin(math.radians(10)), abs=1e-3)
    assert sun["color"][0] > sun["color"][2] and sky["color"][0] < sky["color"][2]
    assert sky["wired_after"] == "sun" and "starting value" in sky["exposure_note"]


def test_a_typed_exposure_is_kept_and_not_called_a_start(hou, place):
    made = place("light", kind="sphere", exposure=7.5, name="lamp")
    assert made["light"] == "/lights/lamp" and made["exposure"] == 7.5 and "exposure_note" not in made


def test_a_light_in_an_empty_network(monkeypatch, place, hou):
    for node in hou.node("/stage").children():
        node.destroy()
    made = place("light", kind="sky")
    assert made["display_node"] == "/stage/sky"


def test_the_panels_own_sun_is_normalized_too(hou):
    from test_scene_recipe_engine import read
    from synapse.scene_recipes.library import get
    from synapse.scene_recipes.values import validate
    plan = get("one_light").prepare(read(hou), validate(get("one_light"), {"role": "sun"}))
    assert next(n["parms"] for n in plan.nodes if n["id"] == "sun")["xn__inputsnormalize_i0a"] == 1


# -- what a light is called, and where a camera is made -----------------------------------------

@pytest.mark.parametrize("name, kind, note", [
    ("blue_sky", "UsdLuxSphereLight", "blue_sky is a sphere light, whatever its name says. For a sky, use a domelight node."),
    ("sunLight", "point", "sunLight is a point light, whatever its name says. For a sun, set lighttype to UsdLuxDistantLight."),
    ("sun", "UsdLuxDistantLight", None), ("key", "point", None), ("sunroom_lamp", "point", None), ("areaLight1", "UsdLuxRectLight", None)])
def test_a_name_that_promises_another_light_is_said(hou, name, kind, note):
    from synapse.server import light_kind
    node = hou.node("/stage").createNode("light", name)
    node.parm("lighttype").set(kind)
    assert light_kind.note(node) == note
    told = light_kind.after_write(hou, {"node": node.path(), "parm": "lighttype"}, {"ok": 1})["light_is"]
    assert told == note or note is None and "is now a" in told


def _making(hou, kind, parent="/obj", first=True):
    from synapse.core.request_scope import RequestScope
    from synapse.server import handlers_node
    scope = RequestScope()
    scope.stage_first = first
    network = hou.node(parent)
    network.childTypeCategory = lambda: hou.categories["Object"]
    handlers_node._keep_to_the_stage(network, kind, scope)
    return scope


@pytest.mark.parametrize("kind, tool", [("cam", "place_camera"), ("hlight::2.0", "place_light"), ("envlight", "place_light")])
def test_a_camera_in_obj_is_refused_once_when_the_scene_is_on_the_stage(hou, kind, tool):
    with pytest.raises(SynapseUserError) as refused:
        _making(hou, kind)
    assert tool in refused.value.suggestion


@pytest.mark.parametrize("kind, first", [("cam", False), ("geo", True), ("camera_rig_hda", True)])
def test_what_is_asked_for_in_obj_is_made_there(hou, kind, first):
    _making(hou, kind, first=first)


def test_obj_is_fine_when_nothing_is_on_the_stage(hou):
    for node in hou.node("/stage").children():
        node.destroy()
    _making(hou, "cam")


def test_a_skys_picture_has_to_be_there(hou, place, tmp_path):
    with pytest.raises(SynapseUserError, match="no picture file"):
        place("light", kind="sky", picture="/nowhere/sky.exr")
    (tmp_path / "sky.exr").write_bytes(b"x")
    made = place("light", kind="sky", picture=str(tmp_path / "sky.exr"))
    assert made["exposure"] == 0 and "sky.exr" in made["sky_note"]
    assert hou.node(made["node"]).parm("xn__inputstexturefile_r3ah").eval() == str(tmp_path / "sky.exr")


def test_a_close_up_through_a_far_camera_comes_nearer(hou, place):
    camera_at(hou, tx=20, ty=3, tz=400, focalLength=50)
    made = place("camera", camera="shot_cam", subject=["rock"], framing="close")
    assert made["moved"] and 1.5 < seen(hou, made["camera"], "/world/rock") < 2


@pytest.mark.parametrize("nodes, wires, out", [
    ([{"id": "sky", "type": "domelight"}], [], ["/stage/sky"]),
    ([{"id": "sky", "type": "domelight"}], [{"from": "/stage/rock", "to": "sky"}], None),
    ([{"id": "check", "type": "null"}], [], None)])
def test_a_build_says_what_the_picture_does_not_get(hou, place, nodes, wires, out):
    """"Above the chair" is a place in the scene, so the light isn't wired for the model. The answer says that then."""
    handler = place.__closure__[0].cell_contents
    result = handler._handle_solaris_build_graph({"nodes": nodes, "connections": wires, "badge_check": False, "frame": False})
    said = result.get("not_in_the_picture")
    if out is None:
        assert said is None
    else:
        assert all(path in said for path in out) and "/stage/rock" in said and "not in the picture yet" in said
        assert hou.node("/stage").displayNode().path() == "/stage/rock"


def test_a_thing_whose_name_starts_with_a_part_is_its_own_thing():
    from synapse.server.handlers_place import _whole_of
    held = {"/w/table", "/w/lamp", "/w/stool", "/w/light", "/w/vase"}
    assert [_whole_of(n, held, ()) for n in ("side table", "head lamp", "foot stool", "tail light")] == [None] * 4
    assert {_whole_of(n, held, ()) for n in ("vase rim", "rim of the vase", "vase_rim")} == {"/w/vase"}
