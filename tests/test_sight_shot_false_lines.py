"""Sentences about the shot that were false, or misled, each found by a reader who had
not written them. The scenes are theirs."""
from __future__ import annotations

from test_sight_shot import Gf, Scene, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, put, words
from synapse.sight.contract import CHANGED, UNCHANGED, UNCLEAR, Frames


def said(scene):
    got = scene.read()
    lines, head = words.shot_lines(got), words.shot_headline(got)
    print("\n".join(lines) + "\n" + head)
    return "\n".join(lines), head


def fresh():
    s = Scene()
    s.stage.RemovePrim("/set/crate")
    return s


def subset(s, mesh, name, faces, material=None):
    s.bind(UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).CreateMaterialBindSubset(name, faces), material)


def test_01_one_face_of_six_bound_is_not_with_a_material():
    s = fresh()
    subset(s, s.box("/set/table", material=False), "top", [0])
    assert "with a material" not in said(s)[0]


def test_02_second_subset_with_a_shaderless_material_is_told():
    s = fresh()
    table = s.box("/set/table", material=False)
    subset(s, table, "top", [0, 1, 2])
    subset(s, table, "legs", [3, 4, 5], UsdShade.Material.Define(s.stage, "/mat/empty"))
    assert "with a material." not in said(s)[0]


def test_03_shape_wholly_in_frame_is_not_partly_in_view():
    s = fresh()
    gem, r = UsdGeom.Mesh.Define(s.stage, "/set/gem"), .7
    gem.CreatePointsAttr([(r, 0, 0), (-r, 0, 0), (0, r, 0), (0, -r, 0), (0, 0, r), (0, 0, -r)])
    gem.CreateFaceVertexCountsAttr([3] * 8)
    gem.CreateFaceVertexIndicesAttr([0, 2, 4, 2, 1, 4, 1, 3, 4, 3, 0, 4, 2, 0, 5, 1, 2, 5, 3, 1, 5, 0, 3, 5])
    gem.CreateExtentAttr([(-r, -r, -r), (r, r, r)])
    gem.CreateSubdivisionSchemeAttr("none")
    s.bind(gem)
    assert "Partly in view" not in said(s)[0]


def test_04_object_inside_the_render_resolution_is_not_out_of_view():
    s = Scene()
    s.box("/set/lamp", x=1.5, size=.4)
    settings = UsdRender.Settings.Define(s.stage, "/Render/s")
    settings.CreateCameraRel().SetTargets(["/cam/main"])
    settings.CreateResolutionAttr(Gf.Vec2i(1920, 800))      # expandAperture, USD's default
    assert 'Out of view: "lamp"' not in said(s)[0]


def test_05_a_light_inside_what_is_copied_is_not_no_light():
    s = Scene()
    s.stage.RemovePrim("/lights/top")
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/lanterns")
    s.box("/set/lanterns/kinds/one", size=.1)
    UsdLux.SphereLight.Define(s.stage, "/set/lanterns/kinds/one/bulb").CreateIntensityAttr(30)
    copies.CreatePrototypesRel().SetTargets(["/set/lanterns/kinds/one"])
    copies.CreatePositionsAttr([(0, .6, 0)])
    copies.CreateProtoIndicesAttr([0])
    lines, head = said(s)
    assert "The only lights are inside copies, which were not looked at." in lines and "no light" not in head


def test_06_light_between_two_instances_does_not_point_at_them():
    s = Scene()
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/pebbles")
    s.box("/set/pebbles/kinds/one", size=.2)
    copies.CreatePrototypesRel().SetTargets(["/set/pebbles/kinds/one"])
    copies.CreatePositionsAttr([(-2, 2, -2), (2, 2, 2)])
    copies.CreateProtoIndicesAttr([0, 0])
    assert '"top" points at "pebbles"' not in said(s)[0]


def test_07_light_on_a_proxy_is_not_facing_away_from_every_object():
    s = fresh()
    s.box("/set/behind", y=10, size=.3)
    s.box("/set/sofa", size=.3).CreatePurposeAttr("proxy")   # right under the lamp, and visible
    assert "faces away from every object" not in said(s)[0]


def test_08_prototype_nobody_copies_does_not_make_the_copies_partly_bare():
    s = Scene()
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/pebbles")
    s.box("/set/pebbles/kinds/one", size=.1)
    s.box("/set/pebbles/kinds/two", size=.1, material=False)
    copies.CreatePrototypesRel().SetTargets(["/set/pebbles/kinds/one", "/set/pebbles/kinds/two"])
    copies.CreatePositionsAttr([(0, .6, 0)])
    copies.CreateProtoIndicesAttr([0])
    assert "some parts only" not in said(s)[0]


def test_09_empty_mesh_is_not_maybe_out_of_view():
    s = Scene()
    empty = UsdGeom.Mesh.Define(s.stage, "/set/scatter")
    empty.CreatePointsAttr([])
    empty.CreateFaceVertexCountsAttr([])
    empty.CreateFaceVertexIndicesAttr([])
    s.bind(empty)
    assert 'out of view: "scatter"' not in said(s)[0].lower()


def test_10_count_does_not_assert_what_the_list_calls_maybe():
    s = fresh()
    from pxr import UsdSkel
    root = UsdSkel.Root.Define(s.stage, "/set/hero")        # posed by a skeleton, rest shape off frame
    Usd.ModelAPI(root).SetKind("component")
    s.box("/set/hero/body", x=4, size=.5)
    lines, head = said(s)
    assert "Maybe out of view" in lines
    assert "sees 0 of 1" not in lines and "0 in view" not in head


def test_11_no_render_settings_are_not_said_to_name_no_camera():
    s = Scene()
    UsdGeom.Camera.Define(s.stage, "/cam/spare")
    assert "the render settings" not in said(s)[0]


def run(*rows):
    hit = {"share": .1, "regions": [{"share": .1, "kind": "brighter", "box": (0, 0, .2, .2)}]}
    out = words.sequence_lines(Frames("change", tuple(
        {"frame": f, "status": st, **(hit if st == CHANGED else {})} for f, st in rows)))
    print(out)
    return " ".join(out)


def test_12_only_is_not_said_when_the_rest_were_not_compared():
    text = run((1, UNCHANGED), (2, UNCHANGED), (3, CHANGED), *((f, "missing") for f in range(4, 11)))
    assert "Only frame 3" not in text


def test_13_from_frame_on_is_not_said_when_the_later_frames_could_not_be_judged():
    text = run((1, UNCHANGED), (2, UNCHANGED), (3, CHANGED), (4, CHANGED), *((f, UNCLEAR) for f in range(5, 11)))
    assert "from frame 3 on" not in text


def test_14_the_count_of_more_frames_is_not_read_as_a_frame_number():
    text = run(*((f, "missing" if f % 2 else UNCHANGED) for f in range(1, 22)))
    assert "7 and 7 more" not in text


def test_15_a_scatter_with_one_copy_met_by_its_box_is_said_as_maybe():
    s = fresh()
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/pebbles")
    s.box("/set/pebbles/kinds/one", size=.2)
    copies.CreatePrototypesRel().SetTargets(["/set/pebbles/kinds/one"])
    copies.CreatePositionsAttr([(0, 0, 0)])
    copies.CreateProtoIndicesAttr([0])
    assert '"top" may point at "pebbles"' in said(s)[0]


def test_16_the_picture_shape_of_the_render_can_also_cut_an_object_off():
    s = Scene()
    s.box("/set/lamp", x=1.5, size=.4)
    s.box("/set/chair", y=1.2, size=.2)
    settings = UsdRender.Settings.Define(s.stage, "/Render/s")
    settings.CreateCameraRel().SetTargets(["/cam/main"])
    settings.CreateResolutionAttr(Gf.Vec2i(1920, 800))
    settings.CreateAspectRatioConformPolicyAttr("cropAperture")
    assert 'Out of view: "lamp", "chair"' in said(s)[0]


def test_17_a_mesh_with_its_own_material_and_a_dead_one_on_a_part():
    s = fresh()
    table = s.box("/set/table")
    subset(s, table, "top", [0], UsdShade.Material.Define(s.stage, "/mat/empty"))
    assert 'a material that does not work on "table"' in said(s)[0].replace("A material", "a material")


def test_18_frames_that_all_differ_to_the_end_still_read_from_the_first_on():
    assert "from frame 3 on: 3 of 5" in run((1, UNCHANGED), (2, UNCHANGED), (3, CHANGED), (4, CHANGED), (5, CHANGED))


def copies(s, kind):
    made = UsdGeom.PointInstancer.Define(s.stage, "/set/scatter")
    made.CreatePrototypesRel().SetTargets([kind])
    made.CreateProtoIndicesAttr([0])
    made.CreatePositionsAttr([(0, 0, 0)])
    return made


def test_19_product_resolution_overrides_when_the_camera_is_on_the_settings():
    s = fresh()
    s.box("/set/lamp", x=1.5, size=.4)
    st = UsdRender.Settings.Define(s.stage, "/Render/s")
    st.CreateCameraRel().SetTargets(["/cam/main"])
    st.CreateResolutionAttr(Gf.Vec2i(1000, 1000))
    UsdRender.Product.Define(s.stage, "/Render/p").CreateResolutionAttr(Gf.Vec2i(2400, 1000))
    st.CreateProductsRel().SetTargets(["/Render/p"])
    assert 'Out of view: "lamp"' not in said(s)[0]


def test_20_spare_prototype_of_a_nested_instancer():
    s = fresh()
    base = "/set/scatter/protos/clump"
    UsdGeom.Xform.Define(s.stage, base)
    inner = UsdGeom.PointInstancer.Define(s.stage, base + "/inner")
    s.box(base + "/inner/p/used", size=.3)
    s.box(base + "/inner/p/spare", size=.3, material=False)
    inner.CreatePrototypesRel().SetTargets([base + "/inner/p/used", base + "/inner/p/spare"])
    inner.CreateProtoIndicesAttr([0])
    inner.CreatePositionsAttr([(0, 0, 0)])
    copies(s, base)
    assert "some parts only" not in said(s)[0]


def test_21_hidden_part_inside_a_prototype():
    s = fresh()
    s.box("/set/scatter/protos/c/body", size=.3)
    s.box("/set/scatter/protos/c/cage", size=.3, material=False).MakeInvisible()
    copies(s, "/set/scatter/protos/c")
    assert "some parts only" not in said(s)[0]


def test_22_mesh_binding_that_no_face_uses():
    s = fresh()
    table = s.box("/set/table", material=False)
    s.bind(table, UsdShade.Material.Define(s.stage, "/mat/empty"))
    for name, faces in (("top", [0, 1, 2]), ("legs", [3, 4, 5])):
        s.bind(UsdShade.MaterialBindingAPI.Apply(table.GetPrim()).CreateMaterialBindSubset(name, faces))
    assert "does not work" not in said(s)[0]


def test_23_render_proxy_pair_without_a_kind():
    s = fresh()
    UsdGeom.Xform.Define(s.stage, "/set/chair")
    s.box("/set/chair/render", size=.5).CreatePurposeAttr("render")
    s.box("/set/chair/proxy", size=.5).CreatePurposeAttr("proxy")
    assert "Not the real asset" not in said(s)[0]


def test_24_a_proxy_with_nothing_real_beside_it_is_still_told():
    s = Scene()
    UsdGeom.Xform.Define(s.stage, "/set/chair")
    s.box("/set/chair/proxy", size=.5).CreatePurposeAttr("proxy")
    assert "(only a proxy)" in said(s)[0]


def test_25_a_scatter_with_every_copy_hidden_is_not_an_object():
    s = Scene()
    s.box("/set/scatter/kinds/one", size=.3)
    copies(s, "/set/scatter/kinds/one").CreateInvisibleIdsAttr([0])
    assert said(s)[0].startswith("1 object, with a material.")


def test_a_proxy_beside_what_it_stands_for_when_that_has_every_purpose():
    s = fresh()
    UsdGeom.Xform.Define(s.stage, "/set/chair")
    s.box("/set/chair/geo", size=.5)
    s.box("/set/chair/proxy", size=.45).CreatePurposeAttr("proxy")
    lines, head = said(s)
    assert "Not the real asset" not in lines and "stand-in" not in head


def test_a_proxy_beside_the_pieces_of_what_it_stands_for():
    s = fresh()
    UsdGeom.Xform.Define(s.stage, "/set/chair")
    s.box("/set/chair/left", x=-.3, size=.4)
    s.box("/set/chair/right", x=.3, size=.4)
    UsdGeom.Imageable(s.sheet("/set/chair/proxy", [(-.5, -.2, 0), (.5, -.2, 0), (.5, .2, 0), (-.5, .2, 0)])).CreatePurposeAttr("proxy")
    assert "Not the real asset" not in said(s)[0]


def test_a_proxy_at_the_top_of_the_scene_beside_its_render_shape():
    s = fresh()
    s.box("/render", size=.5).CreatePurposeAttr("render")
    s.box("/proxy", size=.5).CreatePurposeAttr("proxy")
    assert "Not the real asset" not in said(s)[0]


def test_another_object_beside_a_proxy_does_not_make_it_real():
    s = Scene()
    s.box("/set/sofa", x=1.2).CreatePurposeAttr("proxy")       # as big as the crate, next to it
    s.box("/lamp", x=-1.2, size=.3).CreatePurposeAttr("proxy")
    assert said(s)[0].count("only a proxy") == 2 and "2 stand-ins" in said(s)[1]


def unloaded(s, path):
    s.stage.DefinePrim(path, "Xform").GetPayloads().AddPayload("no-such-file.usda")
    s.stage.Unload(path)


def test_no_camera_or_light_is_said_only_of_what_is_loaded():
    s = Scene()
    for path in ("/cam/main", "/lights/top"):
        s.stage.RemovePrim(path)
    unloaded(s, "/set/shot")
    lines, head = said(s)
    assert "There is no camera in what is loaded." in lines and "no camera loaded" in head
    assert "There is no light in what is loaded, or it is hidden." in lines and "no light loaded" in head


def test_the_camera_to_look_through_may_be_in_what_is_not_loaded():
    s = Scene()
    unloaded(s, "/set/shot")
    settings = UsdRender.Settings.Define(s.stage, "/Render/s")
    settings.CreateCameraRel().SetTargets(["/set/shot/cam"])
    lines, head = said(s)
    assert "/set/shot/cam, is in an asset that is not loaded." in lines and "is missing" not in lines
    settings.GetCameraRel().SetTargets(["/set/shot2/cam"])
    assert "/set/shot2/cam, is missing" in said(s)[0]
