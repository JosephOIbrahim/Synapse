"""Stages on which the Solaris trace named a wrong node, said more than it saw, or kept quiet about
something it hadn't read."""
import pytest

from synapse.dive import facts
from test_trace_lop import EXP, EXP_ON, author, end, light, put
from tracing import ask, maker, told


def says(a):
    return " ".join([x.proof for x in a.steps] + list(a.notes) + [u.why for u in a.unread])


def kind(s, type_name, name, *inputs, run, **values):
    node = s.node("/stage", type_name, name, *inputs, **values)
    s.set_python(node, run)
    return node


def primvar(path, value, make=True):
    def run(a, _c):
        from pxr import Sdf, UsdGeom
        if make:
            a.define(path, "Xform")
            a.define(path + "/mesh", "Mesh")
        api = UsdGeom.PrimvarsAPI(a.touch(a.stage.OverridePrim(path)))
        api.CreatePrimvar("displayColor", Sdf.ValueTypeNames.Color3fArray, "constant").Set([value])
    return run


def test_a_color_that_comes_from_a_parent(worlds):
    s = worlds
    one = author(s, "asset", run=primvar("/chair", (1, 0, 0)))
    two = author(s, "tint", one, run=primvar("/chair", (0, 0, 1), make=False))
    a = ask(s, end(s, two), "/chair/mesh.primvars:displayColor")
    assert told(a) == [("asset", "created"), ("tint", "changed")] and "/chair" in says(a) and "parent" in says(a)


def test_color_on_a_mesh_is_its_display_color(worlds):
    s = worlds
    a = ask(s, end(s, author(s, "asset", run=primvar("/chair", (1, 0, 0)))), "/chair/mesh color")
    assert told(a) == [("asset", "created")]


def shader(a, _c):
    from pxr import Sdf, UsdShade
    a.define("/materials/red", "Material")
    surface = UsdShade.Shader(a.define("/materials/red/surface", "Shader"))
    image = UsdShade.Shader(a.define("/materials/red/image", "Shader"))
    out = image.CreateOutput("out", Sdf.ValueTypeNames.Color3f)
    color = surface.CreateInput("base_color", Sdf.ValueTypeNames.Color3f)
    color.Set((0.1, 0.2, 0.3))
    color.ConnectToSource(out)


def test_a_shader_input_that_is_wired_has_no_number(worlds):
    s = worlds
    a = ask(s, end(s, author(s, "mats", run=shader)), "/materials/red base color")
    assert told(a) == [("mats", "created")]
    assert "/materials/red/image" in a.steps[0].value and "0.1" not in a.steps[0].value


def test_wiring_a_shader_input_is_the_change(worlds):
    s = worlds

    def number(a, _c):
        from pxr import Sdf, UsdShade
        a.define("/materials/red", "Material")
        UsdShade.Shader(a.define("/materials/red/surface", "Shader")).CreateInput(
            "base_color", Sdf.ValueTypeNames.Color3f).Set((0.1, 0.2, 0.3))
    a = ask(s, end(s, author(s, "wire", author(s, "mats", run=number), run=shader)), "/materials/red base color")
    assert told(a) == [("mats", "created"), ("wire", "changed")]


def test_the_exposure_a_renderer_reads(worlds):
    s = worlds
    old = author(s, "old", light(s, "key", **{EXP: 3.0}), run=put("/lights/key", "exposure", 9.0))
    a = ask(s, end(s, old), "/lights/key exposure")
    assert told(a) == [("key", "created")] and a.steps[0].value == "3" and "also" in says(a)


def test_a_variant_that_is_not_the_nodes_choice(worlds):
    s = worlds

    def make(a, _c):
        from pxr import Sdf
        prim = a.define("/chair", "Xform")
        looks = prim.GetVariantSets().AddVariantSet("look")
        looks.AddVariant("old-red")
        looks.SetVariantSelection("old-red")
        with looks.GetVariantEditContext():
            prim.CreateAttribute("size", Sdf.ValueTypeNames.Float).Set(1.0)
    a = ask(s, end(s, author(s, "make", run=make)), "/chair.size")
    assert "look variant old-red" in a.steps[0].proof and "picked here" not in a.steps[0].proof


def graft(to, source):
    """Puts what stands at ``source`` under ``to``, as a reference inside the stage."""
    def run(a, _c):
        a.define(to, "").GetReferences().AddInternalReference(source)
    return run


@pytest.mark.parametrize("type_name", ["graftstages", "graftbranches", "duplicate", "restructurescenegraph"])
def test_a_prim_that_was_put_somewhere_else(worlds, type_name):
    """The value was set further up, at another place. The node that moved it didn't set it."""
    s = worlds
    more = [light(s, "side", path="/lights/other", **{EXP: 1.0})] if type_name.startswith("graft") else []
    move = kind(s, type_name, "move", light(s, "key", **{EXP: 3.0}), *more, run=graft("/shot/key", "/lights/key"))
    a = ask(s, end(s, move), "/shot/key exposure")
    assert maker(a) in (None, "/stage/key") or a.state != facts.PROVEN
    assert a.state == facts.PROVEN or "wasn't followed" in says(a) or "stands on /lights/key" in says(a)


def test_a_node_with_a_side_input_that_brings_a_new_value(worlds):
    s = worlds
    node = kind(s, "reference", "ref", light(s, "key"), light(s, "side", path="/lights/other", **{EXP: 1.0}),
                run=lambda a, _c: a.define("/set/lamp", "SphereLight").GetInherits())
    a = ask(s, end(s, node), "/set/lamp")
    assert a.state == facts.PARTLY and "other inputs too" in says(a)


@pytest.mark.parametrize("type_name", ["timeshift", "cache"])
def test_another_frame_of_the_stage(worlds, type_name):
    s = worlds
    node = kind(s, type_name, "then", light(s, "key", **{EXP: 3.0}), run=put("/lights/key", "inputs:exposure", 5.0))
    a = ask(s, end(s, node), "/lights/key exposure")
    assert ("then", "changed") not in told(a) and a.state == facts.PARTLY and "frame" in says(a)


def test_a_time_shift_that_gives_the_same(worlds):
    s = worlds
    node = kind(s, "timeshift", "then", light(s, "key", **{EXP: 3.0}), run=lambda a, _c: None)
    assert told(ask(s, end(s, node), "/lights/key exposure")) == [("key", "created")]


def test_objects_that_come_into_solaris(worlds):
    s = worlds
    node = kind(s, "sceneimport", "objs", light(s, "key"), run=put("/lights/key", "inputs:exposure", 5.0))
    a = ask(s, end(s, node), "/lights/key exposure")
    assert a.state == facts.PARTLY and "/obj" in says(a)


def hide(*paths):
    def run(a, _c):
        from pxr import UsdGeom
        for path in paths:
            UsdGeom.Imageable(a.touch(a.stage.OverridePrim(path))).CreateVisibilityAttr("invisible")
    return run


def test_what_hides_a_prim_is_named(worlds):
    s = worlds
    one = author(s, "asset", run=primvar("/chair", (1, 0, 0)))
    a = ask(s, end(s, author(s, "hide", one, run=hide("/chair"))), "/chair/mesh visibility")
    assert told(a)[-1] == ("hide", "changed") and a.steps[-1].value == "hidden by /chair"


def test_two_places_that_hide_a_prim(worlds):
    """Showing the parent again won't bring it back."""
    s = worlds
    one = author(s, "asset", run=primvar("/chair", (1, 0, 0)))
    two = author(s, "low", one, run=hide("/chair/mesh"))
    a = ask(s, end(s, author(s, "high", two, run=hide("/chair"))), "/chair/mesh visibility")
    assert a.steps[-1].value == "hidden by /chair and /chair/mesh"


def test_a_material_that_comes_from_a_parent(worlds):
    s = worlds

    def bind(a, _c):
        from pxr import UsdShade
        UsdShade.MaterialBindingAPI.Apply(a.touch(a.stage.GetPrimAtPath("/chair"))).Bind(
            UsdShade.Material(a.stage.GetPrimAtPath("/materials/red")))
    one = author(s, "mats", author(s, "asset", run=primvar("/chair", (1, 0, 0))), run=shader)
    a = ask(s, end(s, author(s, "bind", one, run=bind)), "/chair/mesh material")
    assert told(a) == [("bind", "created")] and "bound on /chair" in says(a)


def test_a_material_that_only_pieces_have(worlds):
    s = worlds

    def bind(a, _c):
        from pxr import UsdShade
        UsdShade.MaterialBindingAPI.Apply(a.touch(a.stage.GetPrimAtPath("/chair/mesh"))).Bind(
            UsdShade.Material(a.stage.GetPrimAtPath("/materials/red")))
    one = author(s, "mats", author(s, "asset", run=primvar("/chair", (1, 0, 0))), run=shader)
    a = ask(s, end(s, author(s, "bind", one, run=bind)), "/chair material")
    assert a.state == facts.NOT_FOUND and "/chair/mesh" in says(a)


def test_a_light_inside_an_instance_is_found(worlds, tmp_path):
    s = worlds
    path = tmp_path / "rig.usda"
    path.write_text('#usda 1.0\n(\n defaultPrim = "rig"\n)\ndef Xform "rig"\n{\n def SphereLight "key"\n {\n'
                    '  float inputs:exposure = 4\n }\n}\n')

    def run(a, _c):
        for name in ("a", "b"):
            prim = a.define(f"/{name}", "Xform")
            prim.GetReferences().AddReference(str(path))
            prim.SetInstanceable(True)
    a = ask(s, end(s, author(s, "rigs", run=run)), "exposure")
    assert "/a/key" in says(a) and "/b/key" in says(a)


def test_a_payload_that_is_not_loaded(worlds, tmp_path):
    s = worlds
    path = tmp_path / "heavy.usda"
    path.write_text('#usda 1.0\n(\n defaultPrim = "heavy"\n)\ndef Xform "heavy"\n{\n def Mesh "body"\n {\n }\n}\n')

    def run(a, _c):
        prim = a.define("/heavy", "Xform")
        prim.GetPayloads().AddPayload(str(path))
        prim.Unload()
    node = end(s, author(s, "bring", run=run))
    stage = node.stage()
    stage.Unload("/heavy")
    if stage.GetPrimAtPath("/heavy/body"):
        pytest.skip("this world hands out a new stage each time")
    a = ask(s, node, "/heavy/body.points")
    assert "loaded" in says(a) and a.state == facts.UNKNOWN


def test_nothing_sets_it_still_says_so(worlds):
    s = worlds
    a = ask(s, end(s, light(s, "key", **{EXP_ON: "none"})), "/lights/key exposure")
    assert a.state == facts.NOT_FOUND and "USD's default" in says(a)


def test_geometry_made_by_an_asset_with_a_sop_import_inside(worlds):
    """What a SOP Create is on the inside: a SOP Import that names SOPs."""
    s = worlds
    g = s.geo()
    s.display(s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0)))
    asset = s.asset("/stage", "make", "studio::make", lambda node: s.display(
        s.node(node, "sopimport", "bring", soppath="/obj/geo1/tint", pathprefix="/made")))
    a = ask(s, end(s, asset), "/made/mesh_0 Cd")
    assert told(a) == [("tint", "created")] and a.state == facts.PROVEN


def test_geometry_from_sops_that_were_not_followed(worlds):
    s = worlds
    node = kind(s, "sopcreate", "make", run=primvar("/chair", (1, 0, 0)))
    a = ask(s, end(s, node), "/chair.primvars:displayColor")
    assert a.state == facts.PARTLY and "the SOPs inside it" in says(a)
