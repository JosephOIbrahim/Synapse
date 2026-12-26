"""Files a shot names and this computer can't find (synapse/shot/files.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
pytest.importorskip("numpy")
try:
    from pxr import Sdf, Usd, UsdGeom, UsdLux, UsdShade, UsdVol
except ImportError:
    pytest.skip("needs OpenUSD", allow_module_level=True)
if not isinstance(getattr(Usd, "__file__", None), str):
    pytest.skip("pxr in sys.modules is not the real package", allow_module_level=True)

from test_sight_shot import Scene  # noqa: E402

from synapse.shot import check  # noqa: E402
from synapse.shot.report import FILE, UNSURE, WILL_BITE  # noqa: E402


@pytest.fixture
def shot(tmp_path):
    """The usual crate, saved, with a folder of textures beside it and a picture in its material."""
    s = Scene()
    root = Sdf.Layer.CreateNew(str(tmp_path / "shot.usda"))
    root.TransferContent(s.stage.GetRootLayer())
    s.stage = Usd.Stage.Open(root)
    (tmp_path / "tex").mkdir()
    for name in ("wood.png", "tile.1001.exr", "tile.1002.exr", "uv.u1_v1.tif", "sea.0012.exr", "old.rat", "sky.exr"):
        (tmp_path / "tex" / name).write_bytes(b"x")
    return s


def texture(s, file, material="/mat/metal", name="picture", output="surface"):
    top = UsdShade.Shader.Define(s.stage, material + "/top_" + name)
    picture = UsdShade.Shader.Define(s.stage, material + "/" + name)
    picture.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(file))
    top.CreateInput("color", Sdf.ValueTypeNames.Color3f).ConnectToSource(
        picture.CreateOutput("rgb", Sdf.ValueTypeNames.Color3f))
    UsdShade.Material(s.stage.GetPrimAtPath(material)).CreateOutput(output, Sdf.ValueTypeNames.Token).ConnectToSource(
        top.CreateOutput("surface", Sdf.ValueTypeNames.Token))
    return picture


def files(s, **more):
    report = check.read(s.stage, frame=12.0, **more)
    assert all(x.kind == FILE for x in report.lines), report.lines
    return [(x.group, x.path, x.target, x.setting) for x in report.lines]


@pytest.mark.parametrize("name", ["./tex/wood.png", "tex/wood.png", "./tex/tile.<UDIM>.exr", "./tex/tile.%(UDIM)d.exr",
                                  "./tex/uv.<UVTILE>.tif", "./tex/sea.$F4.exr", "./tex/sea.####.exr",
                                  "./tex/sea.%04d.exr", ""])
def test_a_file_that_is_there_gets_no_line(shot, name):
    texture(shot, name)
    assert files(shot) == []


@pytest.mark.parametrize("name", ["./tex/gone.png", "tex/gone.png", "/nowhere/gone.png", "./tex/gone.<UDIM>.exr",
                                  "./nowhere/a.<UDIM>.exr", "./tex/gone.<UVTILE>.tif", "C:/nowhere/gone.png"])
def test_a_file_that_is_gone_will_bite(shot, name):
    texture(shot, name)
    assert files(shot) == [(WILL_BITE, "/mat/metal/picture", name, "file")]


@pytest.mark.parametrize("name", ["https://example.com/a.png", "op:/stage/cop1/OUT", "./tex/gone.$F4.exr",
                                  "$JOB/tex/gone.png", "./tex/gone.<asset>.png", "./tex/old.exr", "vault:wood"])
def test_a_name_nobody_can_settle_is_unsure(shot, name):
    texture(shot, name)
    assert files(shot) == [(UNSURE, "/mat/metal/picture", name, "file")]


def test_a_picture_made_in_the_scene_is_there(shot):
    texture(shot, "op:/stage/cop1/OUT")
    assert files(shot, there=lambda name: name == "op:/stage/cop1/OUT") == []


def test_only_what_a_shown_object_uses_counts(shot):
    shot.material("/mat/spare")
    texture(shot, "/nowhere/a.png", "/mat/spare")
    assert files(shot) == []
    UsdGeom.Imageable(shot.box("/set/x", material=False)).MakeInvisible()
    UsdShade.MaterialBindingAPI.Apply(shot.stage.GetPrimAtPath("/set/x")).Bind(
        UsdShade.Material(shot.stage.GetPrimAtPath("/mat/spare")))
    assert files(shot) == []


def test_a_picture_that_nothing_reads_is_left_out(shot):
    loose = UsdShade.Shader.Define(shot.stage, "/mat/metal/loose")
    loose.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("/nowhere/a.png"))
    assert files(shot) == []


def test_a_picture_only_the_preview_reads_is_unsure(shot):
    texture(shot, "/nowhere/small.png", name="small")
    texture(shot, "./tex/wood.png", name="big", output="mtlx:surface")
    assert files(shot) == [(UNSURE, "/mat/metal/small", "/nowhere/small.png", "file")]


def test_the_same_file_in_render_and_preview_is_one_line(shot):
    texture(shot, "/nowhere/a.png", name="small")
    texture(shot, "/nowhere/a.png", name="big", output="mtlx:surface")
    assert files(shot) == [(WILL_BITE, "/mat/metal/big", "/nowhere/a.png", "file")]


def test_a_file_set_on_the_material_itself(shot):
    picture = texture(shot, "")
    knob = UsdShade.Material(shot.stage.GetPrimAtPath("/mat/metal")).CreateInput("wood", Sdf.ValueTypeNames.Asset)
    knob.Set(Sdf.AssetPath("/nowhere/a.png"))
    picture.GetInput("file").ConnectToSource(knob)
    assert files(shot) == [(WILL_BITE, "/mat/metal", "/nowhere/a.png", "wood")]


def test_a_picture_named_beside_another_file(shot, tmp_path):
    """A relative name is looked for beside the file it stands in, not beside the shot."""
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "near.png").write_bytes(b"x")
    lib = Scene()
    texture(lib, "./near.png")
    lib.stage.GetRootLayer().Export(str(tmp_path / "lib" / "lib.usda"))
    shot.stage.GetPrimAtPath("/mat/metal").GetReferences().AddReference("./lib/lib.usda", "/mat/metal")
    assert files(shot) == []


def test_a_picture_that_moves_is_looked_for_at_the_frame_that_renders(shot):
    attr = texture(shot, "").GetInput("file").GetAttr()
    attr.Set(Sdf.AssetPath("./tex/sea.0012.exr"), 12)
    attr.Set(Sdf.AssetPath("./tex/sea.0013.exr"), 13)
    assert files(shot) == []
    assert [x.target for x in check.read(shot.stage, frame=13.0).lines] == ["./tex/sea.0013.exr"]


def test_the_files_of_a_light_its_filter_and_a_volume(shot):
    sky = UsdLux.DomeLight.Define(shot.stage, "/lights/sky")
    sky.CreateTextureFileAttr("./tex/sky.exr")
    assert files(shot) == []
    sky.GetTextureFileAttr().Set("./tex/gone.exr")
    gobo = UsdLux.LightFilter.Define(shot.stage, "/lights/gobo").GetPrim()
    gobo.CreateAttribute("inputs:map", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("./tex/leaves.exr"))
    UsdLux.LightAPI(shot.stage.GetPrimAtPath("/lights/top")).CreateFiltersRel().SetTargets([gobo.GetPath()])
    smoke = UsdVol.Volume.Define(shot.stage, "/fx/smoke")
    smoke.CreateExtentAttr([(-1, -1, -1), (1, 1, 1)])
    UsdVol.OpenVDBAsset.Define(shot.stage, "/fx/smoke/density").CreateFilePathAttr("./tex/smoke.vdb")
    smoke.CreateFieldRelationship("density", "/fx/smoke/density")
    assert {(path, name) for _, path, _, name in files(shot)} == {
        ("/lights/sky", "texture:file"), ("/lights/gobo", "map"), ("/fx/smoke/density", "filePath")}


def test_a_missing_layer_belongs_to_the_whole_shot(shot):
    shot.stage.GetRootLayer().subLayerPaths.append("./anim_v002.usda")
    group, path, target, setting = files(shot)[0]
    assert (group, path, setting) == (WILL_BITE, "", "sublayer") and target.endswith("anim_v002.usda")


@pytest.mark.parametrize("name", ["broken.usda", "scan.vendorcache"])
@pytest.mark.parametrize("how", ["reference", "payload", "sublayer"])
def test_a_file_that_is_there_and_does_not_open_is_unread_and_not_missing(shot, tmp_path, name, how):
    (tmp_path / name).write_text("this is no layer")
    if how == "sublayer":
        shot.stage.GetRootLayer().subLayerPaths.append("./" + name)
    else:
        prim = UsdGeom.Xform.Define(shot.stage, "/set/x").GetPrim()
        (prim.GetReferences().AddReference if how == "reference" else prim.GetPayloads().AddPayload)("./" + name)
    report = check.read(shot.stage, frame=1.0)
    assert not [x for x in report.lines if x.kind == FILE]
    (path, why), = report.unread
    assert path == ("" if how == "sublayer" else "/set/x") and name in why and "can't be opened" in why
    assert report.finished and report.read < report.total        # listed as unread, so not read in full


def test_a_missing_library_of_materials_is_unsure_as_nothing_may_use_it(shot):
    UsdShade.Material.Define(shot.stage, "/mat/other").GetPrim().GetReferences().AddReference("/nowhere/lib.usd")
    assert [(g, p) for g, p, _, _ in files(shot)] == [(UNSURE, "/mat/other")]


@pytest.mark.parametrize("name", ["./tex/gone.png", "tex/gone.png", "tex/gone.<UDIM>.exr"])
def test_a_relative_name_in_a_layer_that_was_never_saved_is_unsure(name):
    s = Scene()
    texture(s, name)
    assert files(s) == [(UNSURE, "/mat/metal/picture", name, "file")]


def test_a_full_name_in_a_layer_that_was_never_saved_will_bite():
    s = Scene()
    texture(s, "/nowhere/gone.png")
    assert files(s) == [(WILL_BITE, "/mat/metal/picture", "/nowhere/gone.png", "file")]


@pytest.mark.parametrize("name", ["pic/a.pic", "./tex/gone.png"])
def test_what_is_on_the_search_path_is_found(shot, name):
    texture(shot, name)
    asked = []
    assert files(shot, find=lambda x: asked.append(x) or x == name) == [] and asked == [name]
    assert files(shot, find=lambda x: False) == [(WILL_BITE, "/mat/metal/picture", name, "file")]


def test_a_full_name_is_not_looked_for_on_the_search_path(shot):
    texture(shot, "/nowhere/gone.png")
    assert files(shot, find=lambda x: True) == [(WILL_BITE, "/mat/metal/picture", "/nowhere/gone.png", "file")]


def test_a_stronger_layer_that_only_speaks_of_the_color_space(shot, tmp_path):
    (tmp_path / "asset" / "tex").mkdir(parents=True)
    (tmp_path / "asset" / "tex" / "a.1001.exr").write_text("")
    texture(shot, "/gone/unused.exr")
    under = Sdf.Layer.CreateNew(str(tmp_path / "asset" / "look.usda"))
    where = "/mat/metal/picture.inputs:file"
    spec = shot.stage.GetRootLayer().GetAttributeAtPath(where)
    spec.ClearDefaultValue()
    spec.colorSpace = "raw"
    Sdf.CreatePrimInLayer(under, "/mat/metal/picture")
    Sdf.AttributeSpec(under.GetPrimAtPath("/mat/metal/picture"), "inputs:file", Sdf.ValueTypeNames.Asset).default = \
        Sdf.AssetPath("./tex/a.<UDIM>.exr")
    shot.stage.GetRootLayer().subLayerPaths.append(under.identifier)
    assert files(shot) == []


def test_what_a_sop_brings_in_stands_for_its_node():
    from types import SimpleNamespace

    from synapse.server.shot_read import _in_scene
    hou = SimpleNamespace(node=lambda path: path == "/obj/pyro/OUT" or None)
    assert _in_scene(hou, "op:/obj/pyro/OUT.sop.volumes:SDF_FORMAT_ARGS:t=0.04") and _in_scene(hou, "op:/obj/pyro/OUT.sop")
    assert not _in_scene(hou, "op:/obj/pyro/GONE.sop")
