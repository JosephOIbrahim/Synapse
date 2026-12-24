"""The shot as it stands (sight/shot.py), on stages made in memory with real OpenUSD.

Each fact has a scene where the easy answer is wrong. The sealed exam for this module
was written by someone who had not seen it: harness/vision/shot_facts.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

pytest.importorskip("numpy")
try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade
except ImportError:
    pytest.skip("needs OpenUSD", allow_module_level=True)
if not isinstance(getattr(Usd, "__file__", None), str):
    pytest.skip("pxr in sys.modules is not the real package", allow_module_level=True)

from synapse.sight import shot, words  # noqa: E402


def put(prim, x=0, y=0, z=0, turn=(0, 0, 0)):
    ops = UsdGeom.XformCommonAPI(prim)
    ops.SetTranslate((x, y, z))
    ops.SetRotate(turn)
    return prim


class Scene:
    """A crate at the origin, a camera 5 in front of it, a light above it that points down."""

    def __init__(self):
        self.stage = Usd.Stage.CreateInMemory()
        self.metal = self.material("/mat/metal")
        self.crate = self.box("/set/crate")
        self.camera = put(UsdGeom.Camera.Define(self.stage, "/cam/main"), z=5)
        self.camera.CreateClippingRangeAttr((.1, 1000))
        self.lamp = put(UsdLux.RectLight.Define(self.stage, "/lights/top"), y=6, turn=(-90, 0, 0))
        self.lamp.CreateIntensityAttr(20)

    def material(self, path, output="surface"):
        made = UsdShade.Material.Define(self.stage, path)
        shader = UsdShade.Shader.Define(self.stage, path + "/shader")
        shader.CreateIdAttr("UsdPreviewSurface")
        made.CreateOutput(output, Sdf.ValueTypeNames.Token).ConnectToSource(
            shader.CreateOutput("surface", Sdf.ValueTypeNames.Token))
        return made

    def box(self, path, x=0, y=0, z=0, size=1.0, material=True):
        """A box as a mesh."""
        mesh = UsdGeom.Mesh.Define(self.stage, path)
        h = size / 2
        mesh.CreatePointsAttr([(i * h, j * h, k * h) for k in (-1, 1) for j in (-1, 1) for i in (-1, 1)])
        mesh.CreateFaceVertexCountsAttr([4] * 6)
        mesh.CreateFaceVertexIndicesAttr([0, 1, 3, 2, 4, 5, 7, 6, 0, 1, 5, 4, 2, 3, 7, 6, 0, 2, 6, 4, 1, 3, 7, 5])
        mesh.CreateExtentAttr([(-h, -h, -h), (h, h, h)])
        put(mesh, x, y, z)
        if material:
            self.bind(mesh)
        return mesh

    def sheet(self, path, points):
        mesh = UsdGeom.Mesh.Define(self.stage, path)
        mesh.CreatePointsAttr(points)
        mesh.CreateFaceVertexCountsAttr([4])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
        self.bind(mesh)
        return mesh

    def bind(self, prim, material=None):
        UsdShade.MaterialBindingAPI.Apply(prim.GetPrim()).Bind(material or self.metal)

    def read(self, **kwargs):
        got = shot.read(self.stage, **{"seconds": 30, **kwargs})
        assert not got.why
        return got


@pytest.fixture
def scene():
    return Scene()


def thing(got, path):
    return next(t for t in got.things if t.path == path)


def faults(got):
    return {(c.name, c.facts.get("object") or c.facts.get("light") or c.facts.get("camera"))
            for c in shot.checks(got) if c.answer == "fault"}


def test_a_good_shot_has_no_fault(scene):
    got = scene.read()
    crate = thing(got, "/set/crate")
    assert (crate.material, crate.view) == ("bound", "in") and got.camera == "/cam/main"
    assert [(light.aims, light.misses, light.untouched) for light in got.lights] == [("/set/crate", False, False)]
    assert [c.name for c in shot.checks(got)] == ["shot"]


# -- materials

def test_a_material_that_does_not_work(scene):
    scene.box("/set/bare", x=1.5, material=False)
    gone = scene.box("/set/gone", x=-1.5)
    UsdShade.MaterialBindingAPI(gone).GetDirectBindingRel().SetTargets(["/mat/nowhere"])
    empty = scene.box("/set/empty", y=1.5)
    scene.bind(empty, UsdShade.Material.Define(scene.stage, "/mat/empty"))
    loose = scene.box("/set/loose", y=-1.5)
    hollow = UsdShade.Material.Define(scene.stage, "/mat/hollow")
    graph = UsdShade.NodeGraph.Define(scene.stage, "/mat/hollow/graph")
    hollow.CreateSurfaceOutput().ConnectToSource(graph.CreateOutput("out", Sdf.ValueTypeNames.Token))
    scene.bind(loose, hollow)
    got = scene.read()
    assert thing(got, "/set/bare").material == "bare"
    assert {p: thing(got, "/set/" + p).why for p in ("gone", "empty", "loose")} == {
        "gone": "/mat/nowhere", "empty": "/mat/empty", "loose": "/mat/hollow"}


def test_materials_that_arrive_another_way(scene):
    group = UsdGeom.Xform.Define(scene.stage, "/group")
    scene.bind(group)
    scene.box("/group/child", x=1.5, material=False)
    split = scene.box("/set/split", x=-1.5, material=False)
    for name, face in (("a", [0, 1, 2]), ("b", [3, 4, 5])):
        scene.bind(UsdShade.MaterialBindingAPI.Apply(split.GetPrim()).CreateMaterialBindSubset(name, face))
    scene.bind(scene.box("/set/other", y=1.5), scene.material("/mat/ri", "ri:surface"))
    many = UsdGeom.PointInstancer.Define(scene.stage, "/set/pebbles")
    scene.box("/set/pebbles/kinds/one", size=.1)
    many.CreatePrototypesRel().SetTargets(["/set/pebbles/kinds/one"])
    many.CreatePositionsAttr([(0, -1, 0), (.5, -1, 0)])
    many.CreateProtoIndicesAttr([0, 0])
    got = scene.read()
    assert {t.path: t.material for t in got.things} == dict.fromkeys(
        ("/set/crate", "/group/child", "/set/split", "/set/other", "/set/pebbles"), "bound")
    assert not faults(got)


# -- objects

def test_an_object_is_what_the_artist_would_name(scene):
    chair = scene.stage.DefinePrim("/set/chair", "Xform")
    Usd.ModelAPI(chair).SetKind("component")
    scene.box("/set/chair/geo/leg", x=1.5)
    scene.box("/set/chair/geo/seat", x=1.5, material=False)
    file = Sdf.Layer.CreateAnonymous(".usda")
    other = Usd.Stage.Open(file)
    UsdGeom.Cube.Define(other, "/lamp/geo/foot")
    UsdGeom.Cube.Define(other, "/lamp/geo/shade")
    other.SetDefaultPrim(other.GetPrimAtPath("/lamp"))
    scene.stage.DefinePrim("/set/lamp", "Xform").GetReferences().AddReference(file.identifier)
    got = scene.read()
    assert {t.path: (t.parts, t.material) for t in got.things} == {
        "/set/crate": (1, "bound"), "/set/chair": (2, "some"), "/set/lamp": (2, "bare")}


def test_what_is_hidden_is_not_an_object(scene):
    hidden = UsdGeom.Xform.Define(scene.stage, "/hidden")
    hidden.CreateVisibilityAttr("invisible")
    scene.box("/hidden/thing", material=False)
    scene.box("/set/guide", material=False).CreatePurposeAttr("guide")
    scene.box("/set/off", material=False).GetPrim().SetActive(False)
    assert [t.path for t in scene.read().things] == ["/set/crate"]


# -- the camera

def test_clipping_that_removes_or_cuts(scene):
    scene.camera.GetClippingRangeAttr().Set((6, 1000))
    got = thing(scene.read(), "/set/crate")
    assert (got.view, got.cut, got.whole) == ("clipped", "near", True)
    scene.camera.GetClippingRangeAttr().Set((5, 1000))
    got = thing(scene.read(), "/set/crate")
    assert (got.view, got.cut, got.whole) == ("clipped", "near", False)
    scene.camera.GetClippingRangeAttr().Set((.1, 4))
    assert thing(scene.read(), "/set/crate").cut == "far"
    assert ("sees_nothing", "/cam/main") in faults(scene.read())


def test_a_floor_that_runs_under_the_camera_is_not_clipped(scene):
    scene.sheet("/set/floor", [(-90, -.5, -90), (90, -.5, -90), (90, -.5, 90), (-90, -.5, 90)])
    got = scene.read()
    assert thing(got, "/set/floor").view == "partly" and not faults(got)


def test_a_box_around_the_frame_does_not_mean_the_shape_is_in_it(scene):
    # A ring of four sheets around what the camera sees: its box holds the whole view.
    ring = scene.stage.DefinePrim("/set/ring", "Xform")
    Usd.ModelAPI(ring).SetKind("component")
    for i, (x, y) in enumerate(((-9, 0), (9, 0), (0, -9), (0, 9))):
        scene.box(f"/set/ring/part{i}", x, y)
    got = thing(scene.read(), "/set/ring")
    assert (got.view, got.sure) == ("out", True)


def test_behind_and_no_camera(scene):
    scene.box("/set/behind", z=9)
    assert thing(scene.read(), "/set/behind").view == "out"
    other = UsdGeom.Camera.Define(scene.stage, "/cam/spare")
    got = scene.read()
    assert got.camera == "" and len(got.cameras) == 2 and not faults(got)
    settings = UsdRender.Settings.Define(scene.stage, "/Render/settings")
    settings.CreateCameraRel().SetTargets([other.GetPath()])
    assert scene.read().camera == "/cam/spare"
    assert scene.read(camera="/cam/main").camera == "/cam/main"
    assert scene.read(camera="/cam/none").camera == ""


# -- lights

def test_a_light_that_faces_away(scene):
    back = put(UsdLux.RectLight.Define(scene.stage, "/lights/back"), z=-4)          # its -Z points further away
    got = scene.read()
    light = next(x for x in got.lights if x.path == "/lights/back")
    assert light.misses and light.untouched and not light.aims and ("light_misses", "/lights/back") in faults(got)
    put(back, z=-4, turn=(0, 180, 0))
    light = next(x for x in scene.read().lights if x.path == "/lights/back")
    assert not light.misses and light.aims == "/set/crate" and light.at_camera


def test_a_light_reaches_the_first_thing_on_its_way(scene):
    # The hall's box holds the lamp and everything else. Its faces are far off.
    hall = scene.box("/set/hall", size=40)
    assert hall and scene.read().lights[0].aims == "/set/crate"
    scene.box("/set/shade", y=3)
    assert scene.read().lights[0].aims == "/set/shade"
    put(scene.lamp, x=5, y=6, turn=(-90, 0, 0))
    assert scene.read().lights[0].aims == "/set/hall"


def test_a_light_in_front_of_the_subject(scene):
    put(scene.lamp, z=2)
    assert scene.read().lights[0].in_front == ("/set/crate",)
    put(scene.lamp, x=9, z=2)
    assert scene.read().lights[0].in_front == ()


def test_a_light_that_shines_all_round_has_no_aim(scene):
    put(UsdLux.SphereLight.Define(scene.stage, "/lights/bulb"), z=-4)
    UsdLux.DomeLight.Define(scene.stage, "/lights/sky")
    UsdLux.DistantLight.Define(scene.stage, "/lights/sun")
    assert not any(light.directed or light.misses for light in scene.read().lights if light.path != "/lights/top")


# -- stand-ins

def test_stand_ins_are_named(scene):
    file = Sdf.Layer.CreateAnonymous(".usda")
    UsdGeom.Cube.Define(Usd.Stage.Open(file), "/a")
    for name in ("heavy", "light"):
        prim = scene.stage.DefinePrim("/set/" + name, "Xform")
        prim.GetPayloads().AddPayload(file.identifier, "/a")
        scene.bind(UsdGeom.Xform(prim))
    scene.stage.GetPrimAtPath("/set/heavy").Unload()
    crowd = scene.stage.DefinePrim("/set/crowd", "Xform")
    Usd.ModelAPI(crowd).SetKind("component")
    scene.box("/set/crowd/one", x=1.5, material=False)
    UsdGeom.ModelAPI.Apply(crowd).CreateModelDrawModeAttr("bounds")
    for name, both in (("pair", True), ("half", False)):
        root = scene.stage.DefinePrim("/set/" + name, "Xform")
        Usd.ModelAPI(root).SetKind("component")
        scene.box(f"/set/{name}/proxy", y=1.5, material=False).CreatePurposeAttr("proxy")
        if both:
            scene.box(f"/set/{name}/render", y=1.5).CreatePurposeAttr("render")
    for path in ("/set",):
        Usd.ModelAPI(scene.stage.GetPrimAtPath(path)).SetKind("group")
    got = scene.read()
    assert set(got.stand_ins) == {("/set/heavy", "unloaded"), ("/set/crowd", "box"), ("/set/half", "proxy")}
    assert thing(got, "/set/pair").material == "bound"
    left_out = scene.read(loaded=lambda path: path != "/set/light")
    assert ("/set/light", "unloaded") in left_out.stand_ins


# -- not in time, not readable

def test_half_a_scene_is_never_an_answer(scene):
    got = shot.read(scene.stage, seconds=0)
    assert got.why and not got.things and [c.answer for c in shot.checks(got)] == ["unsure"]
    assert shot.read(None).why
    empty = shot.read(Usd.Stage.CreateInMemory())
    assert not empty.why and [c.answer for c in shot.checks(empty)] == ["unsure"]
