"""What changed between two looks: exactly the right lines, and none where nothing did."""
import random
import time

import pytest

pytest.importorskip("pxr")
import shot_scenes  # noqa: E402, F401 -- skips these tests where there is no real USD
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, UsdUtils  # noqa: E402

from shot_scenes import SURFACE, T, TEXTURE, after, bind, kept, lines, material, result, scene, shader, wire  # noqa: E402
from synapse.shot import compare, compare_shaders, mark  # noqa: E402


def at(stage, path):
    return stage.GetPrimAtPath(path)


def put(stage, path, value):
    attr = stage.GetAttributeAtPath(path)
    assert attr, path
    attr.Set(value)


def change(**values):
    """{"/path.name": value} set on the scene."""
    return lambda stage: [put(stage, p, v) for p, v in values["to"].items()]


# -- one change, one line -----------------------------------------------------------------

@pytest.mark.parametrize("to, line", [
    ({"/lights/key.inputs:exposure": .5}, {("value", "/lights/key", "exposure"): (1.5, .5)}),
    ({"/lights/key.inputs:enableColorTemperature": True}, {("value", "/lights/key", "enable color temperature"): (False, True)}),
    ({"/lights/sky.inputs:texture:file": "/tex/dusk.exr"}, {("value", "/lights/sky", "texture file"): ("/tex/sky.exr", "/tex/dusk.exr")}),
    ({"/cam/main.focalLength": .65}, {("value", "/cam/main", "focal length"): (50, 65)}),
    ({"/cam/main.fStop": 2.8}, {("value", "/cam/main", "f-stop"): (0, 2.8)}),
    ({"/Render/settings.resolution": Gf.Vec2i(960, 540)}, {("value", "/Render/settings", "resolution"): ((1920, 1080), (960, 540))}),
    ({"/Render/settings.karma:global:pathtracedsamples": 64}, {("value", "/Render/settings", "pathtracedsamples"): (128, 64)}),
    ({"/set/crate.visibility": "invisible"}, {("value", "/set/crate", "shown"): (True, False)}),
    ({"/set/crate/trim.purpose": "proxy"}, {("value", "/set/crate/trim", "purpose"): ("default", "proxy")}),
    ({"/materials/wood/wood.inputs:specular_roughness": .6, "/materials/wood/wood_preview.inputs:roughness": .6},
     {("value", "/materials/wood/wood", "specular roughness"): (.35, .6)}),
    # where the picture is written isn't how it looks
    ({"/Render/products/beauty.productName": "/render/look_v002.exr"}, {}),
])
def test_a_setting(to, line):
    assert after(change(to=to)) == line


def test_a_material_given_to_a_group_is_one_line_at_the_group():
    assert after(lambda s: bind(s, "/set/crate", "/materials/stone")) == {
        ("material", "/set/crate", ""): ("/materials/wood", "/materials/stone")}


def test_a_material_on_one_part_of_a_group():
    assert after(lambda s: bind(s, "/set/crate/trim", "/materials/stone")) == {
        ("material", "/set/crate/trim", ""): ("/materials/wood", "/materials/stone")}


def test_a_material_on_a_few_faces():
    def faces(stage):
        api = UsdShade.MaterialBindingAPI.Apply(at(stage, "/set/crate/shape"))
        api.CreateMaterialBindSubset("lid", [0, 1])
        bind(stage, "/set/crate/shape/lid", "/materials/stone")
    assert after(faces) == {("material", "/set/crate/shape/lid", ""): ("/materials/wood", "/materials/stone")}


def test_a_material_taken_away():
    def bare(stage):
        UsdShade.MaterialBindingAPI(at(stage, "/set/crate")).UnbindAllBindings()
    assert after(bare) == {("material", "/set/crate", ""): ("/materials/wood", None)}


def test_a_new_group_is_one_line_and_an_empty_one_none():
    def add(stage):
        UsdGeom.Xform.Define(stage, "/set/trees")
        for n in range(30):
            UsdGeom.Mesh.Define(stage, "/set/trees/tree_%d/leaves" % n)
        UsdGeom.Scope.Define(stage, "/set/nothing/here")
    assert after(add) == {("added", "/set/trees", ""): (None, "group")}


def test_gone_things_are_told_by_what_they_were():
    def drop(stage):
        stage.RemovePrim("/set/crate")
        stage.RemovePrim("/lights/key")
    assert after(drop) == {("gone", "/set/crate", ""): ("group", None), ("gone", "/lights/key", ""): ("light", None)}


def test_switched_off_and_on_again_is_one_line_each_way():
    on, off = scene(), scene()
    at(off, "/set/crate").SetActive(False)
    assert lines(on, off) == {("value", "/set/crate", "shown"): (True, False)}
    assert lines(off, on) == {("value", "/set/crate", "shown"): (False, True)}


def test_a_new_pass_is_one_line_and_not_a_second_for_the_list_it_is_in():
    def add(stage):
        UsdRender.Var.Define(stage, "/Render/products/vars/depth")
        at(stage, "/Render/products/beauty").GetRelationship("orderedVars").AddTarget("/Render/products/vars/depth")
    assert after(add) == {("added", "/Render/products/vars/depth", ""): (None, "pass")}


def test_a_pass_that_is_only_taken_off_the_list():
    def off(stage):
        at(stage, "/Render/products/beauty").GetRelationship("orderedVars").SetTargets(["/Render/products/vars/C"])
    assert after(off) == {("value", "/Render/products/beauty", "ordered vars"): (
        "/Render/products/vars/C, /Render/products/vars/albedo", "/Render/products/vars/C")}


def test_what_a_light_is_linked_to():
    def link(stage):
        links = UsdLux.LightAPI(at(stage, "/lights/key")).GetLightLinkCollectionAPI()
        links.CreateIncludeRootAttr(False)
        links.CreateIncludesRel().SetTargets(["/set/floor", "/set/crate"])
        links.CreateExcludesRel().SetTargets(["/set/crate/trim"])
    assert after(link) == {("value", "/lights/key", "light link"): (
        "everything", "/set/crate, /set/floor but not /set/crate/trim")}


def test_another_kind_of_light_doesnt_list_what_the_other_kind_lacks():
    def swap(stage):
        put(stage, "/lights/key.inputs:width", 5.0)
        old = kept(mark.read(stage, 1))
        at(stage, "/lights/key").SetTypeName("SphereLight")
        return old
    stage = scene()
    assert lines(swap(stage), stage) == {("value", "/lights/key", "type"): ("RectLight", "SphereLight")}


def test_a_mesh_that_is_made_a_light():
    assert after(lambda s: UsdLux.MeshLightAPI.Apply(at(s, "/set/crate/shape"))) == {
        ("value", "/set/crate/shape", "type"): ("object", "light")}


def test_the_points_of_a_mesh_light_are_not_the_lights():
    def glow(stage, points, intensity):
        mesh = UsdGeom.Mesh(at(stage, "/set/crate/shape"))
        mesh.CreatePointsAttr(points)
        UsdLux.MeshLightAPI.Apply(mesh.GetPrim())
        UsdLux.LightAPI(mesh).CreateIntensityAttr(intensity)
        return stage
    assert lines(glow(scene(), [(0, 0, 0)], 3.0), glow(scene(), [(1, 0, 0)], 4.0)) == {
        ("value", "/set/crate/shape", "intensity"): (3, 4)}


def test_a_group_material_that_every_part_overrides_is_no_change():
    assert after(lambda s: bind(s, "/set", "/materials/wood")) == {}


def test_the_same_shaders_inside_a_node_graph_are_no_change():
    def move(stage):
        graph = UsdShade.NodeGraph.Define(stage, "/materials/wood/graph")
        inside = shader(stage, "/materials/wood/graph/grain", TEXTURE, file="/tex/grain.png")
        graph.CreateOutput("o", T.Color3f).ConnectToSource(inside.CreateOutput("out", T.Color3f))
        UsdShade.Shader(at(stage, "/materials/wood/wood")).GetInput("base_color").ConnectToSource(graph.GetOutput("o"))
    assert after(move) == {}


def test_one_knob_on_the_material_is_one_line():
    def knob(stage, value):
        wood = UsdShade.Material(at(stage, "/materials/wood"))
        rough = wood.CreateInput("rough", T.Float)
        rough.Set(value)
        for name in ("specular_roughness", "coat"):
            UsdShade.Shader(at(stage, "/materials/wood/wood")).CreateInput(name, T.Float).ConnectToSource(rough)
        return stage
    assert lines(knob(scene(), .2), knob(scene(), .4)) == {("value", "/materials/wood", "rough"): (.2, .4)}


def test_a_shader_input_that_was_never_set_is_at_its_default():
    def drop(stage):
        at(stage, "/materials/wood/wood").RemoveProperty("inputs:specular_roughness")
    assert after(drop) == {("value", "/materials/wood/wood", "specular roughness"): (.35, .2)}
    shown_default = scene()
    put(shown_default, "/materials/wood/wood.inputs:specular_roughness", .2)
    bare = scene()
    drop(bare)
    assert lines(bare, shown_default) == lines(shown_default, bare) == {}


def test_an_unknown_shader_says_not_set():
    def add(stage):
        UsdShade.Shader(at(stage, "/materials/wood/grain")).CreateInput("gamma", T.Float).Set(2.2)
    assert after(add) == {("value", "/materials/wood/grain", "gamma"): ("not set", 2.2)}


def test_the_shader_default_comes_from_usd_itself():
    assert compare_shaders.shader_default("UsdPreviewSurface", "roughness") == (True, .5)
    assert compare_shaders.shader_default("UsdPreviewSurface", "nope")[0] is False
    assert compare_shaders.shader_default("nobody knows it", "x") == (False, None)


def test_a_changed_color_space():
    def space(stage):
        stage.GetAttributeAtPath("/materials/wood/grain.inputs:file").SetColorSpace("lin_rec709")
    assert after(space) == {("value", "/materials/wood/grain", "file color space"): ("auto", "lin_rec709")}


def test_a_shader_nobody_uses_is_no_change():
    assert after(lambda s: shader(s, "/materials/wood/spare", SURFACE, coat=1.0)) == {}


# -- files and variants --------------------------------------------------------------------

@pytest.fixture
def assets(tmp_path):
    for name in ("crate_v1", "crate_v2"):
        part = Usd.Stage.CreateNew(str(tmp_path / (name + ".usda")))
        part.SetDefaultPrim(UsdGeom.Xform.Define(part, "/crate").GetPrim())
        UsdGeom.Mesh.Define(part, "/crate/shape")
        sets = part.GetDefaultPrim().GetVariantSets().AddVariantSet("size")
        for variant in ("big", "small"):
            sets.AddVariant(variant)
        part.GetRootLayer().Save()
    return tmp_path


def test_another_file_and_another_variant(assets):
    def build(file, size):
        stage = scene()
        prim = stage.DefinePrim("/set/box")
        prim.GetReferences().AddReference(str(assets / file))
        prim.GetVariantSet("size").SetVariantSelection(size)
        return stage
    one, two = str(assets / "crate_v1.usda"), str(assets / "crate_v2.usda")
    assert lines(build(one, "big"), build(two, "small")) == {
        ("value", "/set/box", "asset file"): (one, two), ("value", "/set/box", "variant size"): ("big", "small")}


def test_a_file_under_a_stronger_one_is_no_change(assets):
    def build(weak):
        stage = scene()
        for layer, file in ((Sdf.Layer.CreateAnonymous(), "crate_v2.usda"), (Sdf.Layer.CreateAnonymous(), weak)):
            stage.GetRootLayer().subLayerPaths.append(layer.identifier)
            stage.kept = getattr(stage, "kept", []) + [layer]
            with Usd.EditContext(stage, layer):
                stage.DefinePrim("/set/box").GetReferences().SetReferences([Sdf.Reference(str(assets / file))])
        return stage
    assert lines(build("crate_v1.usda"), build("nowhere.usda")) == {}


def test_the_scenes_own_name_in_a_path_is_no_change():
    old, new = scene(), scene()
    put(old, "/lights/sky.inputs:texture:file", "/job/shot_v011/sky_v011.exr")
    put(new, "/lights/sky.inputs:texture:file", "/job/shot_v012/sky_v011.exr")
    names = ("shot_v011.hip", "C:\\job\\shot_v012.hiplc")
    assert lines(old, new, names) == {}
    put(new, "/lights/sky.inputs:texture:file", "/job/shot_v012/sky_v012.exr")
    assert len(lines(old, new, names)) == 1


def test_only_a_file_leaves_the_scenes_name_out():
    def note(text):
        stage = scene()
        at(stage, "/Render/settings").CreateAttribute("karma:global:note", T.String).Set(text)
        return stage
    assert lines(note("from shot_v011"), note("from shot_v012"), ("shot_v011.hip", "shot_v012.hip")) == {
        ("value", "/Render/settings", "note"): ("from shot_v011", "from shot_v012")}


@pytest.mark.parametrize("one, two, folders", [
    ("a.hip", "b.hip", ("a", "b")),                             # no version: the name may be a folder of its own
    ("v1.hip", "v2.hip", ("v1", "v2")),                         # nothing but a version: so may an asset's
    ("v001.hiplc", "v002.hiplc", ("v001", "v002")),
    ("shot.hip", "shot_v002.hip", ("shot", "shot_v002")),       # one of them says no version
    ("shot_v011.hip", "shot_v012.hip", ("v011", "v012")),       # the version alone isn't the scene's name
])
def test_a_texture_that_moved_is_told(one, two, folders):
    old, new = scene(), scene()
    put(old, "/lights/sky.inputs:texture:file", "/job/%s/sky.exr" % folders[0])
    put(new, "/lights/sky.inputs:texture:file", "/job/%s/sky.exr" % folders[1])
    assert list(lines(old, new, (one, two))) == [("value", "/lights/sky", "texture file")]


def test_names_that_houdini_makes_for_its_own_geometry_are_no_change():
    def sop(name):
        stage = scene()
        at(stage, "/set/crate").GetReferences().AddReference("op:/stage/%s.sop.usd" % name, "/x")
        return stage
    assert lines(sop("import1"), sop("import2")) == {}


# -- no change, no line ----------------------------------------------------------------------

def layered(stage):
    """The same look, cut into other layers under other names."""
    top = Usd.Stage.CreateInMemory("somebody_else.usda")
    under = Sdf.Layer.CreateAnonymous("lop_77")
    under.TransferContent(stage.GetRootLayer())
    top.GetRootLayer().subLayerPaths.append(under.identifier)
    UsdGeom.SetStageMetersPerUnit(top, 1.0)
    put(under and Usd.Stage.Open(under), "/lights/key.inputs:exposure", -3.0)       # and hidden by the one on top
    top.OverridePrim("/lights/key").CreateAttribute("inputs:exposure", T.Float).Set(1.5)
    top.kept = under
    return top


def saved(stage, tmp_path):
    stage.GetRootLayer().Export(str(tmp_path / "other.usdc"))
    return Usd.Stage.Open(str(tmp_path / "other.usdc"))


def reordered(stage):
    root = stage.GetRootLayer()
    for path in ("/set", "/lights", "/Render/products/vars"):
        spec = root.GetPrimAtPath(path)
        spec.nameChildrenOrder = list(reversed([c.name for c in spec.nameChildren]))
    assert [str(p.GetPath()) for p in at(stage, "/set").GetChildren()] == ["/set/floor", "/set/crate"]
    return stage


def retargeted(stage):
    product = at(stage, "/Render/products/beauty").GetRelationship("orderedVars")
    product.SetTargets(list(reversed(product.GetTargets())))
    return stage


def noisy(stage):
    put(stage, "/lights/key.inputs:exposure", 1.5000001)
    put(stage, "/cam/main.focalLength", .50000006)
    put(stage, "/lights/key.xformOp:translate", Gf.Vec3d(1e-9, 3.0000001, 4))
    put(stage, "/materials/wood/wood.inputs:specular_roughness", .349999994)
    return stage


def defaults_written(stage):
    light = UsdLux.RectLight(at(stage, "/lights/key"))
    light.CreateIntensityAttr(1.0)
    UsdLux.ShapingAPI.Apply(light.GetPrim()).CreateShapingConeAngleAttr(90.0)
    UsdGeom.Camera(at(stage, "/cam/main")).CreateFStopAttr(0.0)
    for name in ("/set/crate", "/lights/sky"):
        UsdGeom.Imageable(at(stage, name)).CreateVisibilityAttr("inherited")
    UsdGeom.Xformable(at(stage, "/set/crate")).AddTranslateOp().Set((0, 0, 0))
    return stage


def marked_by_houdini(stage):
    stage.DefinePrim("/HoudiniLayerInfo", "HoudiniLayerInfo")
    at(stage, "/set/crate").CreateAttribute("houdini:editable", T.Bool).Set(True)
    at(stage, "/lights/key").CreateAttribute("houdini:guidescale", T.Float).Set(3.0)
    return stage


@pytest.mark.parametrize("other", [
    layered, reordered, retargeted, noisy, defaults_written, marked_by_houdini,
    lambda s: s.Flatten() and Usd.Stage.Open(s.Flatten()), lambda s: Usd.Stage.Open(UsdUtils.FlattenLayerStack(layered(s)))],
    ids=["other layers", "other order", "targets in another order", "float noise", "defaults written", "houdini's own", "flat",
         "layers flat"])
def test_quiet(other):
    stage = other(scene())
    assert lines(scene(), stage) == {} and lines(stage, scene()) == {}


def test_quiet_after_saving_and_opening(tmp_path):
    assert lines(scene(), saved(scene(), tmp_path)) == {}


def test_quiet_when_flattening_writes_relative_files_out(tmp_path, assets):
    stage = Usd.Stage.CreateNew(str(tmp_path / "shot.usda"))
    light = UsdLux.DomeLight.Define(stage, "/sky")
    light.CreateTextureFileAttr("./tex/sky.exr")
    stage.DefinePrim("/box").GetReferences().AddReference("./crate_v1.usda")
    for name in ("a", "b"):
        prim = stage.DefinePrim("/copy_" + name)
        prim.GetReferences().AddReference("./crate_v1.usda")
        prim.SetInstanceable(True)
    flat = Usd.Stage.Open(stage.Flatten())
    assert flat.GetAttributeAtPath("/sky.inputs:texture:file").Get().path != "./tex/sky.exr"
    assert lines(stage, flat) == {} and lines(flat, stage) == {}
    assert str(tmp_path) not in str(mark.read(stage, 1))        # a mark names no folder that the scene doesn't


# -- several at once, some under a stronger value ----------------------------------------------

#: What an artist does: (how, the lines it must give).
ACTS = [
    (change(to={"/lights/key.inputs:exposure": -1.0}), {("value", "/lights/key", "exposure")}),
    (change(to={"/lights/key.xformOp:translate": Gf.Vec3d(5, 3, 4)}), {("moved", "/lights/key", "position")}),
    (change(to={"/lights.xformOp:translate": Gf.Vec3d(0, 1, 0)}), {("moved", "/lights", "position")}),
    (change(to={"/cam/main.focalLength": .85}), {("value", "/cam/main", "focal length")}),
    (change(to={"/materials/stone/stone.inputs:specular_roughness": .1}), {("value", "/materials/stone/stone", "specular roughness")}),
    (lambda s: wire(UsdShade.Shader(at(s, "/materials/wood/wood")), "base_color", shader(s, "/materials/wood/noise", "ND_noise")),
     {("wired", "/materials/wood/wood", "base color")}),
    (lambda s: bind(s, "/set/floor/trim", "/materials/wood"), {("material", "/set/floor/trim", "")}),
    (lambda s: UsdGeom.Sphere.Define(s, "/set/ball"), {("added", "/set/ball", "")}),
    (lambda s: s.RemovePrim("/lights/sky"), {("gone", "/lights/sky", "")}),
    (change(to={"/Render/settings.karma:global:pathtracedsamples": 9}), {("value", "/Render/settings", "pathtracedsamples")}),
    (lambda s: UsdGeom.Imageable(at(s, "/set/crate")).MakeInvisible(), {("value", "/set/crate", "shown")}),
    (lambda s: UsdLux.DiskLight.Define(s, "/lights/rim"), {("added", "/lights/rim", "")}),
    (lambda s: material(s, "/materials/glass"), {("added", "/materials/glass", "")}),
]
#: Changes that a stronger layer hides.
HIDDEN = [{"/lights/key.inputs:intensity": 7.0}, {"/set/crate/trim.purpose": "guide"}, {"/cam/main.fStop": 8.0},
          {"/materials/stone/rock.inputs:file": "/tex/lost.png"}]
STRONG = {"/lights/key.inputs:intensity": 2.0, "/set/crate/trim.purpose": "default", "/cam/main.fStop": 4.0,
          "/materials/stone/rock.inputs:file": "/tex/kept.png"}


def two_layers(acts=(), hidden=()):
    weak = scene()
    for act in acts:
        act(weak)
    for values in hidden:
        for path, value in values.items():
            prim, _, name = path.partition(".")
            made = at(weak, prim).GetAttribute(name)
            made.Set(value)
    top = Usd.Stage.CreateInMemory()
    top.GetRootLayer().subLayerPaths.append(weak.GetRootLayer().identifier)
    UsdGeom.SetStageMetersPerUnit(top, 1.0)
    top.kept = weak
    for path, value in STRONG.items():
        put(top, path, value)
    return top


@pytest.mark.parametrize("seed", range(40))
def test_several_changes_and_some_hidden(seed):
    pick = random.Random(seed)
    acts, hidden = pick.sample(ACTS, pick.randint(3, 8)), pick.sample(HIDDEN, pick.randint(1, 3))
    told = lines(two_layers(), two_layers([a for a, _ in acts], hidden))
    assert set(told) == set().union(*(want for _, want in acts))


# -- not read to the end -----------------------------------------------------------------------

def test_a_read_cut_short_calls_nothing_gone_and_never_ends():
    old = kept(mark.read(scene(), 1))
    asked = []

    def stop():
        asked.append(1)
        return True
    stage = scene()
    cut = mark.read(stage, 1, stop)
    assert asked and cut.stopped and not cut.finished and cut.unread
    told = compare.compare(old, cut)
    assert not told.changes and not told.finished and told.stopped and told.unread


def test_a_read_cut_short_still_tells_what_it_found(monkeypatch):
    monkeypatch.setattr(mark, "ASK_EVERY", 0)
    old, stage = kept(mark.read(scene(), 1)), scene()
    put(stage, "/lights/key.inputs:exposure", 9.0)
    stage.RemovePrim("/cam")
    left = iter([False] * 12)
    cut = mark.read(stage, 1, lambda: next(left, True))
    told = compare.compare(old, cut)
    assert [(c.kind, c.path) for c in told.changes] == [("value", "/lights/key")] and not told.finished


def test_a_comparison_cut_short_never_ends():
    old, new = kept(mark.read(scene(), 1)), mark.read(scene(), 1)
    told = compare.compare(old, new, stopped=lambda: True)
    assert told.stopped and not told.finished and told.unread


def test_what_isnt_loaded_is_not_read(assets):
    stage = scene()
    stage.DefinePrim("/set/box").GetPayloads().AddPayload(str(assets / "crate_v1.usda"))
    stage.Unload("/set/box")
    assert mark.read(stage, 1).unread == (("/set/box", mark.NOT_LOADED),)


def test_a_very_long_row_of_shaders_is_named_as_not_read():
    def build():
        stage = scene()
        last = shader(stage, "/materials/wood/n0", "ND_x")
        for n in range(1, 3000):
            last, before = shader(stage, "/materials/wood/n%d" % n, "ND_x"), last
            wire(last, "in", before)
        wire(UsdShade.Shader(at(stage, "/materials/wood/wood")), "base_color", last)
        return stage
    told = result(build(), build())
    assert not told.changes and not told.finished and told.unread == (("/materials/wood", "its shaders are nested too deep"),)


# -- hundreds ------------------------------------------------------------------------------------

def many(count):
    layer = Sdf.Layer.CreateAnonymous()
    with Sdf.ChangeBlock():
        for n in range(count):
            for path, kind in (("/set", "Xform"), ("/set/a%d" % n, "Xform"), ("/set/a%d/shape" % n, "Mesh")):
                spec = Sdf.CreatePrimInLayer(layer, path)
                spec.specifier, spec.typeName = Sdf.SpecifierDef, kind
            spec = layer.GetPrimAtPath("/set/a%d" % n)
            Sdf.AttributeSpec(spec, "xformOp:translate", T.Double3).default = Gf.Vec3d(n, 0, 0)
            Sdf.AttributeSpec(spec, "xformOpOrder", T.TokenArray, Sdf.VariabilityUniform).default = ["xformOp:translate"]
    return Usd.Stage.Open(layer)


def test_a_change_on_hundreds_of_objects_is_told_for_each():
    stage = many(600)
    old = kept(mark.read(stage, 1))
    with Sdf.ChangeBlock():
        for n in range(600):
            put(stage, "/set/a%d.xformOp:translate" % n, Gf.Vec3d(n, 1, 0))
    began = time.perf_counter()
    assert len(lines(old, stage)) == 600
    assert time.perf_counter() - began < 10


# -- what the renderer is told about an object, copies, light filters ------------------------

def karma(name, value):
    return lambda s: UsdGeom.PrimvarsAPI(at(s, "/set/crate/shape")).CreatePrimvar(
        "karma:object:" + name, T.String).Set(value)


def test_an_objects_karma_settings_and_how_it_is_subdivided():
    def change(stage):
        karma("rendervisibility", "-primary")(stage)
        mesh = UsdGeom.Mesh(at(stage, "/set/crate/shape"))
        mesh.CreateSubdivisionSchemeAttr("none")
        mesh.CreateDoubleSidedAttr(True)
    assert after(change) == {
        ("value", "/set/crate/shape", "rendervisibility"): (None, "-primary"),
        ("value", "/set/crate/shape", "subdivision scheme"): ("catmullClark", "none"),
        ("value", "/set/crate/shape", "double sided"): (False, True)}


def test_a_karma_setting_on_a_group_is_one_line_at_the_group():
    def change(stage):
        UsdGeom.PrimvarsAPI(at(stage, "/set")).CreatePrimvar("karma:object:holdoutmode", T.Int).Set(1)
    assert after(change) == {("value", "/set", "holdoutmode"): (None, 1)}


def scattered(indices, files=("rock", "tree"), hidden=()):
    stage = scene()
    copies = UsdGeom.PointInstancer.Define(stage, "/scatter")
    for name in ("rock", "tree"):
        UsdGeom.Mesh.Define(stage, "/scatter/prototypes/" + name)
    copies.CreatePrototypesRel().SetTargets(["/scatter/prototypes/" + name for name in files])
    copies.CreateProtoIndicesAttr(indices)
    if hidden:
        copies.CreateInvisibleIdsAttr(list(hidden))
    return stage


def test_which_copies_an_instancer_places():
    base = scattered([0, 0, 1])
    assert lines(base, scattered([0, 0, 1])) == {}
    assert lines(base, scattered([0, 0, 1, 1, 1])) == {("value", "/scatter", "copies"): (3, 5)}
    for other in (scattered([1, 1, 1]), scattered([0, 0, 1], files=("tree", "rock")), scattered([0, 0, 1], hidden=[1])):
        assert lines(base, other) == {("value", "/scatter", "which copies"): (None, None)}
    many = [0] * 3000
    assert lines(scattered(many), scattered(many[:1500] + [1] + many[1501:])) == {
        ("value", "/scatter", "which copies"): (None, None)}


def test_a_light_filters_settings_and_whether_it_is_there():
    def filtered(width):
        stage = scene()
        barn = UsdLux.LightFilter.Define(stage, "/lights/barn")
        barn.GetPrim().CreateAttribute("inputs:barn:width", T.Float).Set(width)
        UsdLux.LightAPI(at(stage, "/lights/key")).GetFiltersRel().AddTarget("/lights/barn")
        return stage
    assert lines(filtered(1.0), filtered(5.0)) == {("value", "/lights/barn", "barn width"): (1, 5)}
    gone = lines(filtered(1.0), scene())
    assert gone[("gone", "/lights/barn", "")] == ("light filter", None)


# -- far from the origin ----------------------------------------------------------------------

@pytest.mark.parametrize("out, move", [(1e4, .01), (1e6, .5), (1e6, .9)])
def test_a_small_move_far_out_is_told(out, move):
    old, new = scene(), scene()
    put(old, "/lights/key.xformOp:translate", Gf.Vec3d(out, 3, 4))
    put(new, "/lights/key.xformOp:translate", Gf.Vec3d(out + move, 3, 4))
    told = lines(old, new)
    assert list(told) == [("moved", "/lights/key", "position")]
    before, after_ = told[("moved", "/lights/key", "position")]
    assert before != after_                                     # and the line shows it


@pytest.mark.parametrize("out", [1e2, 1e4, 1e6, 1e8])
def test_floats_and_doubles_far_out_are_one_place(out):
    def put_at(precision):
        stage = Usd.Stage.CreateInMemory()
        where = (out * 1.0000001234, out / 3, -out / 7)
        made = UsdGeom.Xform.Define(stage, "/x").AddTranslateOp(precision)
        made.Set(Gf.Vec3d(*where) if precision == UsdGeom.XformOp.PrecisionDouble else Gf.Vec3f(*where))
        UsdGeom.Mesh.Define(stage, "/x/shape")
        return stage
    assert lines(put_at(UsdGeom.XformOp.PrecisionDouble), put_at(UsdGeom.XformOp.PrecisionFloat)) == {}


def test_quiet_for_what_was_added_to_the_list(tmp_path):
    def build():
        stage = scattered([0, 1, 1], hidden=[2])
        at(stage, "/scatter").SetMetadata("inactiveIds", Sdf.Int64ListOp.Create(prependedItems=[1]))
        karma("rendervisibility", "-primary")(stage)
        UsdGeom.Mesh(at(stage, "/set/crate/shape")).CreateSubdivisionSchemeAttr("catmullClark")   # its default
        UsdGeom.Mesh(at(stage, "/set/crate/trim")).CreateDoubleSidedAttr(False)
        UsdLux.LightFilter.Define(stage, "/lights/barn")
        UsdLux.LightAPI(at(stage, "/lights/key")).GetFiltersRel().AddTarget("/lights/barn")
        return stage
    for other in (build(), saved(build(), tmp_path), Usd.Stage.Open(build().Flatten())):
        assert lines(build(), other) == {} and lines(other, build()) == {}


def limit(prim, value):
    prim.CreateAttribute("primvars:karma:object:diffuselimit", Sdf.ValueTypeNames.Int).Set(value)


def test_a_karma_setting_that_a_group_already_gave_is_no_change():
    stage = scene()
    limit(stage.GetPrimAtPath("/set"), 2)
    old = kept(mark.read(stage, 1))
    limit(stage.GetPrimAtPath("/set/crate/shape"), 2)
    assert lines(old, stage) == {}
    limit(stage.GetPrimAtPath("/set/crate/shape"), 3)
    (found, values), = lines(old, stage).items()
    assert found[1] == "/set/crate/shape" and values == (2, 3)


def test_the_scenes_own_name_in_any_case():
    def cache(version):
        stage = scene()
        stage.GetPrimAtPath("/materials/wood/grain").GetAttribute("inputs:file").Set(Sdf.AssetPath("/cache/shot_%s/a.exr" % version))
        return stage
    assert lines(cache("v011"), cache("v012"), ("/p/Shot_v011.hip", "/p/shot_v012.hip")) == {}
