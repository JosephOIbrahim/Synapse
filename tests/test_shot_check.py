"""Check this shot (synapse/shot/check.py and server/shot_read.py): faulty, clean and unreadable scenes.

A clean scene here is one where a quick check would complain. Under "will bite" it must stay silent.
"""
from __future__ import annotations

import gc
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "dive"))
pytest.importorskip("numpy")
try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, UsdSkel, UsdVol
except ImportError:
    pytest.skip("needs OpenUSD", allow_module_level=True)
if not isinstance(getattr(Usd, "__file__", None), str):
    pytest.skip("pxr in sys.modules is not the real package", allow_module_level=True)

from stand_in import WORLDS, Scene as Houdini, World  # noqa: E402
from test_sight_shot import Scene, put  # noqa: E402

from synapse.server import shot_read  # noqa: E402
from synapse.shot import check, made_by  # noqa: E402
from synapse.shot.report import (BARE, BOX, BROKEN, CLIPPED, FILE, LIGHT_MISSES, LINKED_TO_NOTHING,  # noqa: E402
                                 NO_CAMERA, NO_LIGHT, NO_OBJECTS, PART, PROXY, SEES_NOTHING, STANDS_IN, UNSURE,
                                 WILL_BITE)


@pytest.fixture
def s():
    return Scene()


def read(s, **more):
    before = s.stage.GetRootLayer().ExportToString()
    report = check.read(s.stage, frame=1.0, **more)
    assert s.stage.GetRootLayer().ExportToString() == before
    return report


def lines(s, group=None, **more):
    return [(x.kind, x.path) for x in read(s, **more).lines if group in (None, x.group)]


def binding(prim):
    return UsdShade.MaterialBindingAPI.Apply(prim.GetPrim() if hasattr(prim, "GetPrim") else prim)


def karma(prim, name, value):
    UsdGeom.PrimvarsAPI(prim).CreatePrimvar("karma:object:" + name, Sdf.ValueTypeNames.String).Set(value)


# -- faults --------------------------------------------------------------------------------

def bare(s):
    s.box("/set/bad", x=1, material=False)
    return BARE, "/set/bad"


def leads_nowhere(s):
    binding(s.box("/set/bad", x=1)).GetDirectBindingRel().SetTargets(["/mat/gone"])
    return BROKEN, "/set/bad"


def shades_nothing(s):
    binding(s.box("/set/bad", x=1)).Bind(UsdShade.Material.Define(s.stage, "/mat/empty"))
    return BROKEN, "/set/bad"


def nowhere_through_a_collection(s):
    s.box("/set/bad", x=1, material=False)
    top = s.stage.GetPrimAtPath("/set")
    group = Usd.CollectionAPI.Apply(top, "all")
    group.IncludePath("/set/bad")
    binding(top).GetCollectionBindingRel("all").SetTargets([group.GetCollectionPath(), "/mat/gone"])
    return BROKEN, "/set/bad"


def nowhere_below_a_good_one(s):
    parent = UsdGeom.Xform.Define(s.stage, "/set/group")
    binding(parent).Bind(s.metal)
    binding(s.box("/set/group/bad", x=1, material=False)).GetDirectBindingRel().SetTargets(["/mat/gone"])
    return BROKEN, "/set/group/bad"


def nowhere_by_a_parent_that_overrules(s):
    parent = binding(UsdGeom.Xform.Define(s.stage, "/set/group"))
    parent.GetDirectBindingRel().SetTargets(["/mat/gone"])
    parent.SetMaterialBindingStrength(parent.GetDirectBindingRel(), UsdShade.Tokens.strongerThanDescendants)
    s.box("/set/group/bad", x=1)
    return BROKEN, "/set/group/bad"


def cut_near(s):
    s.box("/set/bad", z=4.7, size=.5).CreateSubdivisionSchemeAttr("none")
    return CLIPPED, "/set/bad"


def cut_far(s):
    s.box("/set/bad", x=2, z=-995, size=30)
    return CLIPPED, "/set/bad"


def smooth_and_cut(s):
    s.camera.CreateClippingRangeAttr((1, 1000))
    s.box("/set/bad", z=4.2).CreateSubdivisionSchemeAttr("catmullClark")
    return CLIPPED, "/set/bad"


def sees_nothing(s):
    put(s.camera, z=5, turn=(0, 180, 0))
    return SEES_NOTHING, "/cam/main"


def light_misses(s):
    put(s.lamp, y=6, turn=(90, 0, 0))
    return LIGHT_MISSES, "/lights/top"


def spot_misses(s):
    spot = put(UsdLux.SphereLight.Define(s.stage, "/lights/spot"), x=5, turn=(0, -90, 0))
    UsdLux.ShapingAPI.Apply(spot.GetPrim()).CreateShapingConeAngleAttr(30)
    return LIGHT_MISSES, "/lights/spot"


def light_misses_what_it_is_linked_to(s):
    s.box("/set/ceiling", y=9)
    links = UsdLux.LightAPI(s.lamp).GetLightLinkCollectionAPI()
    links.CreateIncludeRootAttr(False)
    links.IncludePath("/set/ceiling")
    return LIGHT_MISSES, "/lights/top"


def missing_reference(s):
    UsdGeom.Xform.Define(s.stage, "/set/bad").GetPrim().GetReferences().AddReference("/nowhere/crate.usd")
    return FILE, "/set/bad"


def missing_payload(s):
    UsdGeom.Xform.Define(s.stage, "/set/bad").GetPrim().GetPayloads().AddPayload("/nowhere/crate.usd")
    return FILE, "/set/bad"


def missing_sky(s):
    UsdLux.DomeLight.Define(s.stage, "/lights/sky").CreateTextureFileAttr("/nowhere/sky.exr")
    return FILE, "/lights/sky"


FAULTS = (bare, leads_nowhere, shades_nothing, nowhere_through_a_collection, nowhere_below_a_good_one,
          nowhere_by_a_parent_that_overrules, cut_near, cut_far, smooth_and_cut, sees_nothing, light_misses, spot_misses, light_misses_what_it_is_linked_to,
          missing_reference, missing_payload, missing_sky)


@pytest.mark.parametrize("plant", FAULTS, ids=lambda f: f.__name__)
def test_a_fault_will_bite_and_nothing_else_does(s, plant):
    fault = plant(s)
    assert lines(s, WILL_BITE) == [fault]
    assert all(x.target == "/mat/gone" for x in read(s).lines if x.kind == BROKEN and "nowhere" in plant.__name__)


# -- clean ---------------------------------------------------------------------------------

def hidden(s):
    UsdGeom.Imageable(s.box("/set/x", material=False)).MakeInvisible()
    s.box("/set/y", material=False).GetPrim().SetActive(False)


def guide(s):
    UsdGeom.Imageable(s.box("/set/x", material=False)).CreatePurposeAttr("guide")


def proxy_beside_the_real_one(s):
    part = Usd.ModelAPI(UsdGeom.Xform.Define(s.stage, "/set/asset"))
    part.SetKind("component")
    s.box("/set/asset/render", x=1)
    UsdGeom.Imageable(s.box("/set/asset/proxy", x=1, material=False)).CreatePurposeAttr("proxy")


def helper(s):
    s.box("/__helper/x", material=False)


def by_collection(s):
    s.box("/set/x", x=1, material=False)
    top = s.stage.GetPrimAtPath("/set")
    group = Usd.CollectionAPI.Apply(top, "all")
    group.IncludePath("/set/x")
    binding(top).Bind(group, s.metal)


def by_parts(s):
    mesh = s.box("/set/x", x=1, material=False)
    for name, faces in (("a", [0, 1, 2]), ("b", [3, 4, 5])):
        subset = binding(mesh).CreateMaterialBindSubset(name, faces)
        binding(subset).Bind(s.metal)


def by_parent(s):
    binding(s.stage.GetPrimAtPath("/set")).Bind(s.metal)
    s.box("/set/x", x=1, material=False)


def light_filter(s):
    UsdLux.LightFilter.Define(s.stage, "/lights/top/gobo")


def flat_camera(s):
    s.camera.CreateProjectionAttr("orthographic")
    s.camera.CreateHorizontalApertureAttr(100)
    s.camera.CreateVerticalApertureAttr(100)
    s.box("/set/x", x=30)


def instances(s):
    source = UsdGeom.Xform.Define(s.stage, "/__lib/chair")
    mesh = s.box("/__lib/chair/seat", material=False)
    binding(mesh).Bind(s.metal)
    for i in range(3):
        copy = put(UsdGeom.Xform.Define(s.stage, "/set/chair%d" % i), x=i)
        copy.GetPrim().GetReferences().AddInternalReference(source.GetPath())
        copy.GetPrim().SetInstanceable(True)


def light_of_geometry(s):
    glow = s.box("/lights/neon", y=2, material=False)
    UsdLux.MeshLightAPI.Apply(glow.GetPrim())


def holdout(s):
    karma(s.box("/set/x", x=1, material=False), "holdoutmode", "matte")


def not_for_the_camera(s):
    karma(s.box("/set/x", z=4.9, size=.5, material=False), "rendervisibility", "-primary")


def empty_mesh(s):
    UsdGeom.Mesh.Define(s.stage, "/set/x")
    UsdGeom.Mesh.Define(s.stage, "/set/y").CreatePointsAttr([])


def smoothed_away_from_the_clipping(s):
    s.camera.CreateClippingRangeAttr((.5, 1000))
    s.box("/set/x", z=3.62, size=2).CreateSubdivisionSchemeAttr("catmullClark")


def skeleton(s):
    root = UsdSkel.Root.Define(s.stage, "/set/hero")
    UsdSkel.Skeleton.Define(s.stage, "/set/hero/bones")
    root.CreateExtentAttr([(-1, -1, -1), (1, 1, 1)])
    s.box("/set/hero/body")


def loaded_payload(s):
    part = s.other = Usd.Stage.CreateInMemory()
    UsdGeom.Cube.Define(part, "/x")
    group = UsdGeom.Xform.Define(s.stage, "/set/x")
    group.GetPrim().GetPayloads().AddPayload(part.GetRootLayer().identifier, "/x")
    binding(group).Bind(s.metal)


def copies_of_hidden_prototypes(s):
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/trees")
    UsdGeom.Imageable(UsdGeom.Xform.Define(s.stage, "/set/trees/protos")).MakeInvisible()
    s.box("/set/trees/protos/tree")
    copies.CreatePrototypesRel().SetTargets(["/set/trees/protos/tree"])
    copies.CreateProtoIndicesAttr([0, 0])
    copies.CreatePositionsAttr([(1, 0, 0), (-1, 0, 0)])


def scaled_to_nothing(s):
    UsdGeom.XformCommonAPI(s.box("/set/x", material=False)).SetScale((0, 0, 0))


def lit_by_the_group(s):
    links = UsdLux.LightAPI(s.lamp).GetLightLinkCollectionAPI()
    links.CreateIncludeRootAttr(False)
    links.IncludePath("/set")


def lit_by_a_pattern(s):
    links = UsdLux.LightAPI(s.lamp).GetLightLinkCollectionAPI()
    links.CreateIncludeRootAttr(False)
    links.CreateMembershipExpressionAttr(Sdf.PathExpression("//crate"))


def light_that_is_off(s):
    off = put(UsdLux.RectLight.Define(s.stage, "/lights/spare"), y=6, turn=(90, 0, 0))
    off.CreateIntensityAttr(0)


def box_out_of_date(s):
    s.crate.CreateExtentAttr([(500, 0, 0), (501, 1, 1)])


def hidden_with_a_missing_file(s):
    group = UsdGeom.Xform.Define(s.stage, "/set/old")
    group.MakeInvisible()
    UsdGeom.Xform.Define(s.stage, "/set/old/x").GetPrim().GetReferences().AddReference("/nowhere/x.usd")


CLEAN = (hidden, guide, proxy_beside_the_real_one, helper, by_collection, by_parts, by_parent, light_filter,
         flat_camera, instances, light_of_geometry, holdout, not_for_the_camera, empty_mesh, skeleton, loaded_payload,
         copies_of_hidden_prototypes, scaled_to_nothing, lit_by_the_group, lit_by_a_pattern, light_that_is_off, box_out_of_date, hidden_with_a_missing_file)


@pytest.mark.parametrize("make", CLEAN, ids=lambda f: f.__name__)
def test_a_clean_scene_gets_no_line(s, make):
    make(s)
    report = read(s)
    assert report.lines == () and report.unread == ()
    assert report.finished and report.read == report.total > 0


def test_a_smoothed_mesh_that_only_its_cage_puts_in_the_clipping_is_unsure(s):
    smoothed_away_from_the_clipping(s)
    assert lines(s) == [(CLIPPED, "/set/x")] and not lines(s, WILL_BITE)
    s.stage.GetPrimAtPath("/set/x").GetAttribute("subdivisionScheme").Set("none")
    assert lines(s, WILL_BITE) == [(CLIPPED, "/set/x")]


# -- not read, or not sure -------------------------------------------------------------------

def volume(s):
    UsdVol.Volume.Define(s.stage, "/fx/smoke").CreateExtentAttr([(-1, -1, -1), (1, 1, 1)])
    return "/fx/smoke"


def copies_of_nothing(s):
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/trees")
    copies.CreatePrototypesRel().SetTargets(["/set/gone"])
    copies.CreateProtoIndicesAttr([0])
    copies.CreatePositionsAttr([(0, 0, 0)])
    return "/set/trees"


def hair_made_while_rendering(s):
    s.box("/char/hair", material=False).GetPrim().AddAppliedSchema("HoudiniHairProceduralAPI:fur")
    return "/char/hair"


def reference_into_nothing(s):
    s.other = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(s.stage, "/set/x").GetPrim().GetReferences().AddReference(
        s.other.GetRootLayer().identifier, "/gone")
    return "/set/x"


def shape_without_a_size(s):
    put(s.box("/set/x"), x=float("nan"))
    return "/set/x"


def copies_of_a_volume(s):
    copies = UsdGeom.PointInstancer.Define(s.stage, "/fx/puffs")
    UsdVol.Volume.Define(s.stage, "/fx/puffs/puff")
    copies.CreatePrototypesRel().SetTargets(["/fx/puffs/puff"])
    copies.CreateProtoIndicesAttr([0])
    copies.CreatePositionsAttr([(0, 0, 0)])
    return "/fx/puffs"


UNREAD = (volume, copies_of_nothing, hair_made_while_rendering, reference_into_nothing, shape_without_a_size,
          copies_of_a_volume)


@pytest.mark.parametrize("make", UNREAD, ids=lambda f: f.__name__)
def test_what_cant_be_read_is_named_and_gets_no_sure_line(s, make):
    path = make(s)
    put(s.camera, z=5, turn=(0, 180, 0))                    # so that "sees nothing" would be the easy answer
    report = read(s)
    assert path in dict(report.unread) and all(why for _, why in report.unread)
    assert not [x for x in report.lines if x.group == WILL_BITE]


def test_curves_by_their_box_are_never_surely_cut(s):
    hair = UsdGeom.BasisCurves.Define(s.stage, "/set/hair")
    hair.CreatePointsAttr([(0, 0, 4), (0, 0, 4.95), (0, .1, 5), (0, .2, 5.1)])
    hair.CreateCurveVertexCountsAttr([4])
    binding(hair).Bind(s.metal)
    assert lines(s) == [(CLIPPED, "/set/hair")] and not lines(s, WILL_BITE)


def test_part_of_an_object_without_a_material_is_unsure(s):
    Usd.ModelAPI(UsdGeom.Xform.Define(s.stage, "/set/floor")).SetKind("component")
    s.box("/set/floor/a"), s.box("/set/floor/b", material=False)
    assert lines(s, UNSURE) == lines(s) == [(PART, "/set/floor")]


def test_a_light_linked_to_nothing_is_no_light(s):
    UsdLux.LightAPI(s.lamp).GetLightLinkCollectionAPI().CreateIncludeRootAttr(False)
    assert lines(s) == [(LINKED_TO_NOTHING, "/lights/top"), (NO_LIGHT, "")]
    assert {x.group for x in read(s).lines} == {UNSURE}


def test_lights_without_an_aim_are_listed_and_get_no_line(s):
    UsdLux.DomeLight.Define(s.stage, "/lights/sky")
    UsdLux.DistantLight.Define(s.stage, "/lights/sun")
    put(UsdLux.SphereLight.Define(s.stage, "/lights/bulb"), y=3)
    report = read(s)
    assert set(report.no_aim) == {"/lights/sky", "/lights/sun", "/lights/bulb"} and not report.lines


def test_stand_ins_have_a_group_of_their_own(s):
    asset = UsdGeom.Xform.Define(s.stage, "/set/tree")
    Usd.ModelAPI(s.stage.GetPrimAtPath("/set")).SetKind("group")
    Usd.ModelAPI(asset).SetKind("component")
    s.box("/set/tree/leaves", x=1, material=False)
    UsdGeom.ModelAPI.Apply(asset.GetPrim()).CreateModelDrawModeAttr("bounds")
    UsdGeom.Imageable(s.box("/set/rock", x=-1, material=False)).CreatePurposeAttr("proxy")
    assert lines(s) == lines(s, STANDS_IN) and set(lines(s)) == {(BOX, "/set/tree"), (PROXY, "/set/rock")}


def test_the_camera_the_render_names(s):
    other = put(UsdGeom.Camera.Define(s.stage, "/cam/other"), z=5, turn=(0, 180, 0))
    for name, camera in (("a", s.camera), ("b", other)):
        UsdRender.Settings.Define(s.stage, "/Render/" + name).CreateCameraRel().SetTargets([camera.GetPath()])
    assert read(s).camera == "/cam/main"
    assert lines(s, WILL_BITE, settings="/Render/b") == [(SEES_NOTHING, "/cam/other")]
    assert lines(s, WILL_BITE, camera="/cam/other") == [(SEES_NOTHING, "/cam/other")]
    assert lines(s, camera="/cam/gone") == [(NO_CAMERA, "/cam/gone")]


def test_two_render_settings_with_two_cameras_leave_the_camera_open(s):
    away = put(UsdGeom.Camera.Define(s.stage, "/cam/other"), z=5, turn=(0, 180, 0))
    for name, camera in (("a", away), ("b", s.camera)):
        UsdRender.Settings.Define(s.stage, "/Render/" + name).CreateCameraRel().SetTargets([camera.GetPath()])
    assert not lines(s, WILL_BITE)


def test_an_empty_stage(s):
    s.stage = Usd.Stage.CreateInMemory()
    assert lines(s) == [(NO_CAMERA, ""), (NO_OBJECTS, ""), (NO_LIGHT, "")]


# -- stopped ---------------------------------------------------------------------------------

class Esc:
    """Pressed once a number of objects was read."""

    def __init__(self, monkeypatch, objects):
        monkeypatch.setattr(check, "ASK_EVERY", -1)
        self.left, real = objects, check._Shot.look

        def look(*args):
            self.left -= 1
            return real(*args)
        monkeypatch.setattr(check._Shot, "look", look)

    def __call__(self):
        return self.left <= 0


def test_a_stopped_read_keeps_what_it_read_and_names_the_rest(s, monkeypatch):
    s.box("/set/bare", x=1, material=False)
    for i in range(80):
        s.box("/far/trees/t%d" % i, x=i)
    report = read(s, stopped=Esc(monkeypatch, 5))
    assert report.stopped and not report.finished
    assert 2 <= report.read < report.total == 82
    assert [(x.kind, x.path) for x in report.lines] == [(BARE, "/set/bare")]
    assert [p for p, _ in report.unread][-1].startswith("/far/trees") and "missing files" in report.not_checked


def test_a_branch_nobody_read_is_named_once(s, monkeypatch):
    s.box("/set/a"), s.box("/set/b")
    for i in range(80):
        s.box("/far/trees/t%d" % i, x=i)
    report = read(s, stopped=Esc(monkeypatch, 3))
    assert report.read == 3 and [p for p, _ in report.unread] == ["/far"]


def test_stopped_before_anything_was_counted(s, monkeypatch):
    monkeypatch.setattr(check, "ASK_EVERY", -1)
    report = read(s, stopped=lambda: True)
    assert report.stopped and not report.finished and (report.read, report.total) == (0, 0)


def test_pythons_clean_up_is_on_again_whatever_happens(s, monkeypatch):
    read(s)
    assert gc.isenabled()
    monkeypatch.setattr(check._Shot, "report", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        read(s)
    assert gc.isenabled()


# -- in Houdini --------------------------------------------------------------------------------

@pytest.fixture
def houdini(monkeypatch):
    scene = Houdini(World()).install(monkeypatch)
    scene.geo()
    box = scene.node("/obj/geo1", "box", "box1")
    scene.display(box)
    thing = scene.node("/stage", "sopimport", "thing", soppath=box.path(), primpath="/thing")
    cam = scene.node("/stage", "camera", "cam", thing, primpath="/cam", tz=20)
    karma_ = scene.node("/stage", "karmarendersettings", "karma", cam, camera="/cam")
    scene.node("/stage", "usdrender_rop", "render", karma_)
    return scene


def ask(scene, cook=False, **more):
    before = scene.fingerprint()[0]
    with scene.read_only(cook=cook):
        report = shot_read.check(scene.hou, cook=cook, **more)
    assert scene.fingerprint()[0] == before
    return report


def test_nothing_cooks_without_a_yes(houdini):
    houdini.reset_counts()
    report = ask(houdini)
    assert report.would_cook == ("/stage/karma",) and not report.lines and not houdini.cooks
    assert (report.node, report.source) == ("/stage/render", "/stage/karma")
    assert ask(houdini, cook=True).finished


def test_a_line_knows_the_node_that_made_the_prim(houdini):
    houdini.cook_all()
    report = ask(houdini)
    assert [(x.kind, x.path, x.node) for x in report.lines if x.group == WILL_BITE] == \
        [(BARE, "/thing/mesh_0", "/stage/thing")]
    assert report.camera == "/cam" and report.read == report.total == 1


@pytest.mark.parametrize("world", WORLDS, ids=lambda w: w.name)
def test_the_maker_is_found_past_a_merge_and_later_edits(monkeypatch, world):
    scene = Houdini(world).install(monkeypatch)
    key = scene.node("/stage", "light", "key", primpath="/lights/key", tz=3)
    fill = scene.node("/stage", "light", "fill", primpath="/lights/fill", tz=3)
    both = scene.node("/stage", "merge", "both", key, fill)
    edit = scene.node("/stage", "edit", "edit", both, primpattern="/lights/fill", tx=1)
    scene.node("/stage", "usdrender_rop", "render", edit)
    scene.cook_all()
    before = scene.fingerprint()
    with scene.read_only():
        made = made_by.nodes(scene.hou, edit.path(), 0, ["/lights/key", "/lights/fill/gone", "/nowhere"])
    assert scene.fingerprint() == before
    assert made == {"/lights/key": key.path(), "/lights/fill/gone": fill.path()}


def test_a_failed_cook_is_the_answer(houdini):
    houdini.set_error(houdini.hou.node("/stage/thing"), "no such geometry")
    report = ask(houdini, cook=True)
    assert "no such geometry" in report.why and not report.finished and not report.lines


def test_several_render_nodes_are_asked_about(houdini):
    houdini.node("/stage", "usdrender_rop", "again", "/stage/karma")
    assert ask(houdini).choose == ("/stage/again", "/stage/render")


def test_a_scene_that_breaks_the_reader_gives_a_why(houdini, monkeypatch):
    houdini.cook_all()
    monkeypatch.setattr(check, "read", lambda *a, **k: 1 / 0)
    report = ask(houdini)
    assert report.why and report.node == "/stage/render" and not report.finished


# -- what can't be told is never "will bite" --------------------------------------------------

def test_a_light_that_shines_both_ways_has_no_aim(s):
    light_misses(s)
    assert lines(s, WILL_BITE) == [(LIGHT_MISSES, "/lights/top")]
    one = s.lamp.GetPrim().CreateAttribute("inputs:karma:light:singlesided", Sdf.ValueTypeNames.Bool)
    one.Set(True)
    assert lines(s, WILL_BITE) == [(LIGHT_MISSES, "/lights/top")]
    one.Set(False)
    assert not lines(s) and read(s).no_aim == ("/lights/top",)


@pytest.mark.parametrize("own, group", [(True, UNSURE), (False, WILL_BITE)])
def test_bare_copies_of_an_instancer_with_a_material(s, own, group):
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/trees")
    UsdGeom.Imageable(UsdGeom.Xform.Define(s.stage, "/set/protos")).MakeInvisible()
    s.box("/set/protos/tree", material=False)
    copies.CreatePrototypesRel().SetTargets(["/set/protos/tree"])
    copies.CreateProtoIndicesAttr([0])
    copies.CreatePositionsAttr([(1, 0, 0)])
    if own:
        binding(copies).Bind(s.metal)
    assert lines(s) == lines(s, group) == [(PART if own else BARE, "/set/trees")]


def test_a_light_behind_which_something_unread_has_no_box(s):
    light_misses(s)
    smoke = UsdVol.Volume.Define(s.stage, "/fx/smoke")
    assert lines(s, UNSURE) == [(LIGHT_MISSES, "/lights/top")] and not lines(s, WILL_BITE)
    smoke.CreateExtentAttr([(-1, -1, -1), (1, 1, 1)])           # with a box, and behind the light
    assert lines(s, WILL_BITE) == [(LIGHT_MISSES, "/lights/top")]


def hair(s, points, extent):
    s.stage.RemovePrim("/set/crate")
    curves = UsdGeom.BasisCurves.Define(s.stage, "/set/hair")
    curves.CreatePointsAttr(points)
    curves.CreateCurveVertexCountsAttr([len(points)])
    curves.CreateWidthsAttr([.01])
    curves.CreateExtentAttr(extent)
    binding(curves).Bind(s.metal)


AWAY = [(500, 0, 0), (501, 1, 0)]


def test_a_box_of_curves_that_is_out_of_date(s):
    hair(s, [(0, 0, 0), (0, .5, 0)], AWAY)
    assert not lines(s)                                          # the points are in the picture
    hair(s, [(0, 0, 0), (0, 500, 0)], AWAY)                      # partly: it can't be told
    assert lines(s) == lines(s, UNSURE) == [(SEES_NOTHING, "/cam/main")]
    hair(s, AWAY, AWAY)
    assert lines(s) == lines(s, WILL_BITE) == [(SEES_NOTHING, "/cam/main")]


@pytest.mark.parametrize("scale", [(.01, .01, .01), (2, 1, 1), (1, 1, -1)])
def test_what_a_scaled_camera_clips_is_not_known(s, scale):
    cut_near(s)
    assert [k for k, _ in lines(s, WILL_BITE)] == [CLIPPED]
    UsdGeom.Xformable(s.camera).AddScaleOp().Set(Gf.Vec3f(*scale))
    assert not lines(s, WILL_BITE)


def past_the_end(mesh):
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 3, 99] * 6)


def below_zero(mesh):
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 3, -2] * 6)


def too_few(mesh):
    mesh.GetFaceVertexIndicesAttr().Set([0, 1, 3, 2])


def not_numbers(mesh):
    mesh.GetPointsAttr().Set([(float("nan"), 0, 0)] * 8)


@pytest.mark.parametrize("break_", [past_the_end, below_zero, too_few, not_numbers], ids=lambda f: f.__name__)
@pytest.mark.parametrize("smooth", ["none", "catmullClark"])
def test_a_mesh_put_together_wrongly_is_named_and_the_rest_is_read(s, break_, smooth):
    s.box("/set/bare", x=1, material=False)
    broken = s.box("/set/broken", x=1.4, size=2)                 # across the edge, so its faces are asked
    broken.CreateSubdivisionSchemeAttr(smooth)
    break_(broken)
    report = read(s)
    assert [p for p, _ in report.unread] == ["/set/broken"] and "read" in report.unread[0][1]
    assert (report.read, report.total, report.finished) == (2, 3, True)
    assert [(x.kind, x.path) for x in report.lines] == [(BARE, "/set/bare")]


def test_a_broken_mesh_whose_faces_are_only_asked_for_later(s):
    s.stage.RemovePrim("/set/crate")
    past_the_end(s.box("/set/broken", x=50))                     # out by its box, so nothing sees anything
    report = read(s)
    assert [p for p, _ in report.unread] == ["/set/broken"] and (report.read, report.total) == (0, 1)
    assert not [x for x in report.lines if x.group == WILL_BITE]


def test_a_broken_mesh_is_named_though_its_box_says_enough(s):
    past_the_end(s.box("/set/broken", x=1, size=.1))             # in the middle of the picture
    report = read(s)
    assert [p for p, _ in report.unread] == ["/set/broken"] and (report.read, report.total) == (1, 2)


def test_houdinis_own_prim_is_not_a_thing_of_the_shot(s):
    s.stage.DefinePrim("/HoudiniLayerInfo", "HoudiniLayerInfo")
    assert read(s).unread == ()


@pytest.mark.parametrize("kind, why", [("GolaemCrowdProcedural", "procedural"), ("RmanThing", "doesn't know (RmanThing)")])
def test_a_type_nobody_knows_is_named_and_what_is_under_it_is_read(s, kind, why):
    s.stage.DefinePrim("/fx/crowd", kind)
    s.box("/fx/crowd/bare", x=1, material=False)
    report = read(s)
    assert why in dict(report.unread)["/fx/crowd"]
    assert (report.read, report.total) == (2, 3)
    assert [(x.kind, x.path) for x in report.lines] == [(BARE, "/fx/crowd/bare")]


def test_a_copy_of_a_type_nobody_knows_is_not_read(s):
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/trees")
    s.stage.DefinePrim("/set/trees/protos/tree", "RmanThing")
    copies.CreatePrototypesRel().SetTargets(["/set/trees/protos/tree"])
    copies.CreateProtoIndicesAttr([0])
    copies.CreatePositionsAttr([(1, 0, 0)])
    assert "/set/trees" in dict(read(s).unread)


def containers(s):
    for i, kind in enumerate(("", "Scope", "Xform", "Material", "NodeGraph", "Shader", "RenderProduct", "RenderVar",
                              "RenderPass", "PhysicsScene", "SkelAnimation", "GeomSubset")):
        s.stage.DefinePrim("/other/p%d" % i, kind)
    Usd.CollectionAPI.Apply(s.stage.DefinePrim("/other"), "all")


def unknown_but_never_rendered(s):
    s.stage.DefinePrim("/fx/off", "RmanThing").SetActive(False)
    hidden = s.stage.DefinePrim("/fx/hidden", "RmanThing")
    hidden.CreateAttribute("visibility", Sdf.ValueTypeNames.Token).Set("invisible")
    guide = UsdGeom.Xform.Define(s.stage, "/fx/guides")
    guide.CreatePurposeAttr("guide")
    s.stage.DefinePrim("/fx/guides/x", "RmanThing")
    s.stage.DefinePrim("/fx/proxy", "RmanThing").CreateAttribute("purpose", Sdf.ValueTypeNames.Token).Set("proxy")


@pytest.mark.parametrize("make", [containers, unknown_but_never_rendered], ids=lambda f: f.__name__)
def test_what_holds_nothing_to_draw_stays_quiet(s, make):
    make(s)
    report = read(s)
    assert report.lines == () and report.unread == () and report.read == report.total == 1


def test_a_relative_file_that_houdini_finds_is_not_missing(houdini):
    scene = houdini

    def bring(author, cook):
        dome = author.define("/sky", "DomeLight")
        dome.CreateAttribute("inputs:texture:file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("pic/sky.exr"))
    asset = scene.node("/stage", "pythonscript", "sky", "/stage/thing")
    scene.set_python(asset, bring)
    with scene.building():
        scene.hou.node("/stage/cam").setInput(0, asset)
    scene.cook_all()
    missing = lambda: [x.group for x in ask(scene).lines if x.kind == FILE]  # noqa: E731
    assert missing() == [UNSURE]                                 # its layer was never saved
    scene.search_path["pic/sky.exr"] = "/houdini/pic/sky.exr"
    assert missing() == []


def procedural(s):
    s.stage.DefinePrim("/fx/fur", "GolaemCrowdProcedural")


def procedural_api(s):
    s.stage.DefinePrim("/fx/fur", "Scope").SetMetadata("apiSchemas", Sdf.TokenListOp.CreateExplicit(["HoudiniProceduralAPI:fur"]))


def smoke_alone(s):
    UsdVol.Volume.Define(s.stage, "/fx/smoke")


def smoke_beside_a_mesh(s):
    crate = s.stage.GetPrimAtPath("/set/crate").GetPath()
    UsdVol.Volume.Define(s.stage, crate.AppendChild("smoke"))


@pytest.mark.parametrize("make", [procedural, procedural_api, smoke_alone, smoke_beside_a_mesh], ids=lambda f: f.__name__)
def test_what_is_listed_as_unread_is_never_counted_as_read(s, make):
    make(s)
    report = read(s)
    assert report.unread and report.finished and 0 <= report.read < report.total


def test_a_camera_that_is_unread_is_no_object(s):
    s.camera.GetPrim().GetAttribute("focalLength").Set(0.0)
    report = read(s)
    assert dict(report.unread) and report.read == report.total == 1


def test_a_box_written_on_an_instancer_or_curves_may_be_out_of_date(s):
    s.stage.RemovePrim("/set/crate")
    copies = UsdGeom.PointInstancer.Define(s.stage, "/set/trees")
    UsdGeom.Cube.Define(s.stage, "/set/trees/protos/tree")
    binding(s.stage.GetPrimAtPath("/set/trees/protos/tree")).Bind(s.metal)
    copies.CreatePrototypesRel().SetTargets(["/set/trees/protos/tree"])
    copies.CreateProtoIndicesAttr([0])
    copies.CreatePositionsAttr([(0, 0, 0)])
    copies.CreateExtentAttr(AWAY)
    assert (SEES_NOTHING, "/cam/main") in lines(s, UNSURE) and not lines(s, WILL_BITE)


def test_curves_behind_a_light_by_their_box_alone(s):
    light_misses(s)
    hair(s, [(0, 0, 0), (0, .5, 0)], [(0, 0, 0), (0, .5, 0)])
    assert (LIGHT_MISSES, "/lights/top") not in lines(s, WILL_BITE)
