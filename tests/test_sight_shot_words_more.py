"""More on what the shot lines say, by a third person: each found one that was wrong or holds a tricky case."""
from __future__ import annotations

from test_sight_shot import Gf, Scene, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, put, words  # noqa: F401


def said(scene, **kwargs):
    got = scene.read(**kwargs)
    lines, head = words.shot_lines(got), words.shot_headline(got)
    print("\n".join(lines) + "\n" + head)
    return got, lines, head


def component(stage, path):
    made = UsdGeom.Xform.Define(stage, path)
    Usd.ModelAPI(made).SetKind("component")
    return made


def boxed(prim):
    Usd.ModelAPI(prim.GetPrim().GetParent()).SetKind("group")
    mode = UsdGeom.ModelAPI.Apply(prim.GetPrim())
    mode.CreateModelApplyDrawModeAttr(True)
    mode.CreateModelDrawModeAttr("bounds")


def test_product_camera_overrides_the_settings_camera():
    s = Scene()
    UsdGeom.Camera.Define(s.stage, "/cam/beauty").CreateClippingRangeAttr((.1, 1000))
    st = UsdRender.Settings.Define(s.stage, "/Render/s")
    st.CreateCameraRel().SetTargets(["/cam/main"])
    pr = UsdRender.Product.Define(s.stage, "/Render/Products/beauty")
    pr.CreateCameraRel().SetTargets(["/cam/beauty"])
    st.CreateProductsRel().SetTargets([pr.GetPath()])
    assert said(s)[0].camera == "/cam/beauty"


def test_target_that_exists_but_is_not_a_camera_is_not_said_to_be_absent():
    s = Scene()
    put(UsdGeom.Xform.Define(s.stage, "/cam/rig"), z=1)
    UsdRender.Settings.Define(s.stage, "/Render/s").CreateCameraRel().SetTargets(["/cam/rig"])
    assert "/cam/rig, is not in the scene" not in said(s)[1][1]


def test_light_rolled_45_does_not_stand_before_what_is_only_in_its_bounding_box():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    s.box("/set/mug", x=.6, y=.6, size=.15)
    strip = put(UsdLux.RectLight.Define(s.stage, "/lights/strip"), z=2.5, turn=(0, 0, -45))
    strip.CreateWidthAttr(1.6)     # a thin bar from top left to bottom right
    strip.CreateHeightAttr(.05)
    strip.CreateIntensityAttr(3)
    assert '"strip" stands in front' not in said(s)[1][2]


def test_disk_light_does_not_stand_before_what_is_in_the_corner_of_its_square():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    s.box("/set/mug", x=.85, y=.7, size=.1)
    disk = put(UsdLux.DiskLight.Define(s.stage, "/lights/disk"), z=2.5)
    disk.CreateRadiusAttr(.5)      # projected radius at the mug: 1.0; the mug is at 1.13
    disk.CreateIntensityAttr(3)
    assert '"disk" stands in front' not in said(s)[1][2]


def test_fully_bound_skel_character_is_not_called_partly_bare():
    from pxr import UsdSkel
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    root = UsdSkel.Root.Define(s.stage, "/set/hero")
    Usd.ModelAPI(root).SetKind("component")
    root.CreateExtentAttr([(-.3, -.3, -.3), (.3, .3, .3)])
    s.box("/set/hero/body", size=.5)
    line = said(s)[1][0]
    assert line == "1 object, with a material.", line


def test_hidden_unbound_part_of_a_boxed_asset_is_not_counted():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    chair = component(s.stage, "/set/chair")
    s.box("/set/chair/geo", size=.3)
    UsdGeom.Imageable(s.box("/set/chair/old", size=.3, material=False)).MakeInvisible()
    plain = said(s)[1][0]
    boxed(chair)
    assert said(s)[1][0] == plain


def test_headline_does_not_assert_a_cut_the_line_only_calls_maybe():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    wire = UsdGeom.BasisCurves.Define(s.stage, "/set/wire")
    wire.CreatePointsAttr([(0, 0, -.5), (3, 0, .5)])
    wire.CreateCurveVertexCountsAttr([2])
    wire.CreateTypeAttr("linear")
    wire.CreateExtentAttr([(0, 0, -.5), (3, 0, .5)])
    s.bind(wire)
    s.camera.CreateClippingRangeAttr((4.8, 1000))
    _, lines, head = said(s)
    assert "aybe cut" in lines[1]
    assert "maybe" in head or "cut by clipping" not in head


def test_camera_line_with_many_names_keeps_every_category():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    for i in range(100):
        s.box("/set/dining_chair_left_%03d" % i, x=20, size=.3)          # out
        s.box("/set/dining_chair_near_%03d" % i, z=4.9, size=.15)        # cut near; larger and the camera is inside it
        s.box("/set/dining_chair_back_%03d" % i, z=-995, size=1)         # cut far
        s.box("/set/dining_chair_edge_%03d" % i, x=1.05, size=.3)        # partly
    _, lines, _ = said(s)
    low = " ".join(lines[1:3]).lower()
    assert all(w in low for w in ("near clipping", "far clipping", "out of view", "partly in view")), lines[1:3]
    assert "…" not in low


def test_material_line_with_colliding_long_names_keeps_every_category():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    leaf = "the_long_wooden_dining_chair_01"
    s.box("/set/building_north_wing_apartment_a/" + leaf, x=-.5, size=.3, material=False)
    bad = UsdShade.Material.Define(s.stage, "/mat/bad")
    s.bind(s.box("/set/building_south_wing_apartment_a/" + leaf, x=.5, size=.3), bad)
    _, lines, _ = said(s)
    assert "not work" in lines[0], lines[0]


def test_material_line_full_path_fallback_keeps_every_category():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    leaf = "the_long_wooden_dining_chair_01"
    bad = UsdShade.Material.Define(s.stage, "/mat/bad")
    a, b = "/set/building_north_wing_apartment_a/" + leaf, "/set/building_south_wing_apartment_a/" + leaf
    s.box(a, x=-.5, size=.3, material=False)
    s.bind(s.box(b, x=.5, size=.3), bad)
    Usd.ModelAPI(UsdGeom.Xform.Define(s.stage, "/set/table")).SetKind("component")
    s.box("/set/table/top", y=.5, size=.2)
    s.box("/set/table/leg", y=-.5, size=.2, material=False)
    _, lines, _ = said(s)
    assert "some parts" in lines[0], lines[0]


def test_lights_line_with_many_lights_in_front_keeps_default_brightness():
    s = Scene()
    for i in range(6):
        card = put(UsdLux.RectLight.Define(s.stage, "/lights/card_light_%d" % i), x=(i - 3) * .05, z=2.5)
        card.CreateWidthAttr(.1)
        card.CreateHeightAttr(.1)
    _, lines, _ = said(s)
    assert "default brightness" in lines[2], lines[2]


def test_stand_in_headline_does_not_say_nothing_else_when_lights_and_camera_exist():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    UsdGeom.Imageable(s.box("/set/sofa", size=.3)).CreatePurposeAttr("proxy")
    assert "nothing else" not in said(s)[2]


def test_camera_under_a_boxed_asset_is_not_called_no_camera():
    s = Scene()
    s.stage.RemovePrim("/cam/main")
    rig = component(s.stage, "/set/rig")
    s.box("/set/rig/geo", x=1, size=.3)
    UsdGeom.Camera.Define(s.stage, "/set/rig/cam")
    boxed(rig)
    assert "There is no camera." not in said(s)[1]


def test_zero_at_the_first_frame_only_is_read_at_the_frame_asked():
    s = Scene()
    a = s.lamp.GetIntensityAttr()
    a.Set(0, 1)
    a.Set(20, 10)
    assert "off" not in said(s, frame=10)[1][2]
    assert "is off" in said(s, frame=1)[1][2]


def test_unloaded_and_proxy_and_box_together():
    s = Scene()
    chair = component(s.stage, "/set/chair")
    UsdGeom.Imageable(s.box("/set/chair/geo", x=.7, size=.3)).CreatePurposeAttr("proxy")
    _, lines, head = said(s)
    assert "only a proxy" in lines[-1] and "1 stand-in" in head
    boxed(chair)
    _, lines, head = said(s)
    assert "as a box" in lines[-1]


def test_orthographic_light_beside_and_before():
    s = Scene()
    s.camera.CreateProjectionAttr("orthographic")
    s.camera.CreateHorizontalApertureAttr(40)
    s.camera.CreateVerticalApertureAttr(40)
    card = put(UsdLux.RectLight.Define(s.stage, "/lights/card"), z=2)
    card.CreateWidthAttr(.3)
    card.CreateHeightAttr(.3)
    assert '"card" stands in front of "crate"' in said(s)[1][2]
    put(card, x=1.0, z=2)
    assert '"card" stands' not in said(s)[1][2]
    put(card, z=-2)
    assert '"card" stands' not in said(s)[1][2]


def test_every_stand_in_is_in_the_object_count():
    s = Scene()                    # a crate, and beside it:
    layer = Sdf.Layer.CreateAnonymous(".usda")
    layer.ImportFromString('#usda 1.0\ndef Cube "x" {}\n')
    s.stage.DefinePrim("/set/piano", "Xform").GetPayloads().AddPayload(layer.identifier, "/x")
    s.stage.Unload("/set/piano")
    UsdGeom.Imageable(s.box("/set/lamp", x=.5, size=.2)).CreatePurposeAttr("proxy")
    sofa = component(s.stage, "/set/sofa")
    s.box("/set/sofa/geo", x=-.6, size=.2)
    boxed(sofa)
    _, lines, head = said(s)
    assert lines[0] == "4 objects, 2 checked: all with a material."
    assert lines[1] == "/cam/main sees 2 of the 2 checked."
    assert head == "In the scene now: 4 objects, 2 checked: all with a material, 2 in view, 3 stand-ins"


def test_an_object_wholly_past_far_clipping_is_not_called_cut():
    s = Scene()
    s.box("/set/hill", z=-40, size=2)
    s.box("/set/fence", x=.5, z=-20, size=2)
    s.camera.CreateClippingRangeAttr((.1, 25))
    _, lines, head = said(s)
    assert 'Removed whole by far clipping: "hill". Cut by far clipping: "fence".' in lines[1]
    assert "1 removed by clipping, 1 cut by clipping" in head


def test_a_prim_named_like_a_word_cannot_be_read_as_one():
    s = Scene()
    s.box("/set/and", x=.5, size=.2, material=False)
    s.box("/set/no", x=-.5, size=.2, material=False)
    UsdLux.DistantLight.Define(s.stage, "/lights/nothing")
    _, lines, _ = said(s)
    assert 'No material on "and", "no".' in lines[0]
    assert '"nothing" shines one way across the whole scene' in lines[2]


def test_a_distant_light_says_why_it_has_no_aim():
    s = Scene()
    sun = UsdLux.DistantLight.Define(s.stage, "/lights/sun")
    sun.CreateIntensityAttr(2)
    assert '"sun" shines one way across the whole scene' in said(s)[1][2]
