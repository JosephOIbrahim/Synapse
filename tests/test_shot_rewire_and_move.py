"""The two cases that the Houdini probe left out: a rewired material and a moved light."""
import pytest

pytest.importorskip("pxr")
import shot_scenes  # noqa: F401 -- skips these tests where there is no real USD
from pxr import Gf, UsdGeom, UsdShade  # noqa: E402

from shot_scenes import TEXTURE, after, lines, material, scene, shader, wire  # noqa: E402

WOOD = "/materials/wood/wood"


def surface(stage):
    return UsdShade.Shader(stage.GetPrimAtPath(WOOD))


def test_another_texture_node_in_an_input_is_one_line():
    def change(stage):
        wire(surface(stage), "base_color", shader(stage, "/materials/wood/bark", TEXTURE, file="/tex/bark.png"))
        assert stage.GetPrimAtPath("/materials/wood/grain")     # the old one lies there unused
    assert after(change) == {("wired", WOOD, "base color"): ("/materials/wood/grain", "/materials/wood/bark")}


def test_the_same_when_the_old_node_is_gone():
    def change(stage):
        wire(surface(stage), "base_color", shader(stage, "/materials/wood/bark", TEXTURE, file="/tex/bark.png"))
        stage.RemovePrim("/materials/wood/grain")
    assert after(change) == {("wired", WOOD, "base color"): ("/materials/wood/grain", "/materials/wood/bark")}


def test_another_kind_of_shader_under_the_same_name():
    def change(stage):
        stage.RemovePrim("/materials/wood/grain")
        wire(surface(stage), "base_color", shader(stage, "/materials/wood/grain", "ND_noise3d_color3"))
    assert after(change) == {("wired", WOOD, "base color"): (
        "/materials/wood/grain (ND_image_color3)", "/materials/wood/grain (ND_noise3d_color3)")}


def test_a_node_put_in_between_is_one_line():
    def change(stage):
        middle = shader(stage, "/materials/wood/grade", "ND_colorcorrect_color3", gain=2.0)
        wire(middle, "in", UsdShade.Shader(stage.GetPrimAtPath("/materials/wood/grain")))
        wire(surface(stage), "base_color", middle)
    assert after(change) == {("wired", WOOD, "base color"): ("/materials/wood/grain", "/materials/wood/grade")}


def test_a_wire_pulled_out_leaves_the_value_or_the_default():
    def pulled(stage):
        surface(stage).GetInput("base_color").DisconnectSource()
    assert after(pulled) == {("wired", WOOD, "base color"): ("/materials/wood/grain", (.8, .8, .8))}

    def value(stage):
        pulled(stage)
        surface(stage).GetInput("base_color").Set(Gf.Vec3f(1, 0, 0))
    assert after(value) == {("wired", WOOD, "base color"): ("/materials/wood/grain", (1, 0, 0))}


def test_another_output_of_the_same_node():
    def change(stage):
        wire(surface(stage), "base_color", UsdShade.Shader(stage.GetPrimAtPath("/materials/wood/grain")), "outg")
    assert after(change) == {("wired", WOOD, "base color"): ("/materials/wood/grain (out)", "/materials/wood/grain (outg)")}


def test_the_same_wiring_under_other_names_is_no_change():
    def change(stage):
        stage.RemovePrim("/materials/wood")
        material(stage, "/materials/wood", top="oak", texture="oak_grain")
    assert after(change) == {}


def test_a_changed_setting_deep_in_the_wiring_is_named_where_it_is():
    def change(stage):
        UsdShade.Shader(stage.GetPrimAtPath("/materials/wood/grain")).GetInput("file").Set("/tex/bark.png")
    assert after(change) == {("value", "/materials/wood/grain", "file"): ("/tex/grain.png", "/tex/bark.png")}


def test_a_moved_light_is_one_line():
    def change(stage):
        stage.GetPrimAtPath("/lights/key").GetAttribute("xformOp:translate").Set(Gf.Vec3d(0, 3, 6))
    assert after(change) == {("moved", "/lights/key", "position"): ((0, 3, 4), (0, 3, 6))}


def test_a_turned_light_says_so():
    def change(stage):
        stage.GetPrimAtPath("/lights/key").GetAttribute("xformOp:rotateXYZ").Set(Gf.Vec3f(-30, 45, 0))
    assert after(change) == {("moved", "/lights/key", "rotation"): ((-30, 20, 0), (-30, 45, 0))}


def test_a_moved_group_is_one_line_and_not_one_for_its_lights():
    def change(stage):
        stage.GetPrimAtPath("/lights").GetAttribute("xformOp:translate").Set(Gf.Vec3d(1, 0, 0))
    assert after(change) == {("moved", "/lights", "position"): ((0, 0, 0), (1, 0, 0))}


def test_one_matrix_that_stands_in_the_same_place_is_no_change():
    def change(stage):
        light = UsdGeom.Xformable(stage.GetPrimAtPath("/lights/key"))
        stands = light.GetLocalTransformation(1)
        light.ClearXformOpOrder()
        light.MakeMatrixXform().Set(stands)
    assert after(change) == {}


def test_the_scene_itself_is_quiet():
    assert lines(scene(), scene()) == {}
