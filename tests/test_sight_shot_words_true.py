"""The sentences of sight/words.py held against what is really on the stage.

Stages as in test_sight_shot.py. Written by someone who had not written the lines; the tests
under "faults" each found one that was wrong.
"""
from __future__ import annotations

import pytest

from test_sight_shot import Gf, Scene, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, put, words  # noqa: F401


def said(scene, **kwargs):
    got = scene.read(**kwargs)
    return words.shot_lines(got), words.shot_headline(got)


def text(scene):
    return "\n".join(said(scene)[0])


def component(scene, path):
    made = UsdGeom.Xform.Define(scene.stage, path)
    Usd.ModelAPI(made).SetKind("component")
    return made


# -- faults ---------------------------------------------------------------------------

def test_box_drawn_object_without_a_material_is_not_called_all_with_a_material():
    s = Scene()
    Usd.ModelAPI(s.stage.GetPrimAtPath("/set")).SetKind("group")
    chair = component(s, "/set/chair")
    s.box("/set/chair/geo", x=.7, size=.3, material=False)
    mode = UsdGeom.ModelAPI.Apply(chair.GetPrim())
    mode.CreateModelApplyDrawModeAttr(True)
    mode.CreateModelDrawModeAttr("bounds")
    lines, headline = said(s)
    assert "all with a material" not in lines[0] + headline


def test_object_with_real_geometry_and_a_proxy_is_not_called_only_a_proxy():
    s = Scene()
    component(s, "/set/chair")
    s.box("/set/chair/full", x=.7, size=.3)
    UsdGeom.Imageable(s.box("/set/chair/light_weight", x=.7, size=.3)).CreatePurposeAttr("proxy")
    assert "only a proxy" not in text(s)


def test_scene_whose_one_asset_is_unloaded_is_not_called_empty():
    s = Scene()
    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.ImportFromString('#usda 1.0\ndef Cube "x" {}\n')
    s.stage.RemovePrim("/set/crate")
    s.stage.DefinePrim("/set/sofa", "Xform").GetPayloads().AddPayload(layer.identifier, "/x")
    s.stage.Unload("/set/sofa")
    assert "There are no objects in the scene." not in text(s)


def test_hidden_camera_is_not_called_no_camera():
    s = Scene()
    UsdGeom.Imageable(s.camera).MakeInvisible()
    lines, headline = said(s)
    assert "There is no camera." not in lines
    assert not headline.endswith("no camera")


def test_render_settings_naming_a_missing_camera_are_not_said_to_name_none():
    s = Scene()
    UsdRender.Settings.Define(s.stage, "/Render/s").CreateCameraRel().SetTargets(["/cam/gone"])
    assert "name none of them" not in text(s)


def test_two_objects_are_not_printed_under_one_name():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    name = "the_long_wooden_dining_chair_01"
    s.box("/set/kitchen_left/" + name, x=-.5, size=.3)
    s.box("/set/kitchen_right/" + name, x=.5, size=.3, material=False)
    line = said(s)[0][0]
    assert "left" in line or "right" in line, line


def test_the_stage_s_chosen_render_settings_pick_the_camera():
    s = Scene()
    UsdGeom.Camera.Define(s.stage, "/cam/other").CreateClippingRangeAttr((.1, 1000))
    for name, camera in (("a", "/cam/other"), ("z", "/cam/main")):
        UsdRender.Settings.Define(s.stage, "/Render/" + name).CreateCameraRel().SetTargets([camera])
    s.stage.SetMetadata("renderSettingsPrimPath", "/Render/z")
    assert said(s)[0][1].startswith("/cam/main ")


def test_light_in_the_gap_between_two_pieces_is_not_said_to_stand_in_front():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    component(s, "/set/pair")
    s.box("/set/pair/a", x=-.7, y=-.5, size=.3)
    s.box("/set/pair/b", x=.7, y=.5, size=.3)
    card = put(UsdLux.RectLight.Define(s.stage, "/lights/card"), z=2)
    card.CreateWidthAttr(.3)
    card.CreateHeightAttr(.3)
    card.CreateIntensityAttr(3)
    assert '"card" stands in front of "pair"' not in text(s)


def test_light_at_zero_brightness_is_said_to_be_off():
    s = Scene()
    s.lamp.CreateIntensityAttr(0)
    line = said(s)[0][2]
    assert any(word in line for word in ("off", "zero", " 0 ", "no brightness")), line


# -- tricky cases that hold -----------------------------------------------------------

def test_material_whose_shader_is_gone_is_said_not_to_work():
    s = Scene()
    bad = UsdShade.Material.Define(s.stage, "/mat/bad")
    bad.CreateSurfaceOutput().GetAttr().SetConnections(["/mat/bad/gone.outputs:surface"])
    s.bind(s.crate, bad)
    lines, headline = said(s)
    assert lines[0] == '1 object. A material that does not work on "crate".'
    assert "1 without a working material" in headline


def test_same_leaf_name_in_two_branches_is_told_apart():
    s = Scene()
    s.box("/props/crate", x=.8, size=.3, material=False)
    assert said(s)[0][0] == '2 objects. No material on "props/crate".'


def test_object_wholly_past_near_clipping_is_not_counted_as_seen():
    s = Scene()
    s.camera.CreateClippingRangeAttr((20, 1000))
    lines, headline = said(s)
    assert lines[1] == '/cam/main sees 0 of 1. Removed whole by near clipping: "crate".'
    assert "0 in view, 1 removed by clipping" in headline


def test_light_aimed_backwards_is_told():
    s = Scene()
    put(s.lamp, y=6, turn=(90, 0, 0))
    lines, headline = said(s)
    assert lines[2] == '1 light: "top" faces away from every object.'
    assert "1 light facing away" in headline


def test_object_behind_the_camera_is_out_of_view():
    s = Scene()
    s.box("/set/chair", z=20)
    assert said(s)[0][1] == '/cam/main sees 1 of 2. Out of view: "chair".'
