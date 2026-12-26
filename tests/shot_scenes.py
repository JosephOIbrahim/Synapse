"""Small USD scenes for the tests of marks. Real pxr, no Houdini."""
import json

import pytest

try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade
except ImportError:
    pytest.skip("needs OpenUSD", allow_module_level=True)
if not isinstance(getattr(Usd, "__file__", None), str):
    pytest.skip("pxr in sys.modules is not the real package", allow_module_level=True)

from synapse.shot import compare, compare_shaders, mark

T = Sdf.ValueTypeNames
TEXTURE, SURFACE = "ND_image_color3", "ND_standard_surface_surfaceshader"
#: What Houdini's shader library answers; the USD here has no MaterialX.
DEFAULTS = {(SURFACE, "specular_roughness"): .2, (SURFACE, "base_color"): [.8, .8, .8], (SURFACE, "coat"): 0.0}


def defaults(shader, name):
    if (shader, name) in DEFAULTS:
        return True, DEFAULTS[shader, name]
    return compare_shaders.shader_default(shader, name)


def shader(stage, path, kind, **values):
    made = UsdShade.Shader.Define(stage, path)
    made.CreateIdAttr(kind)
    for name, value in values.items():
        sort = {str: T.Asset, float: T.Float, int: T.Int, tuple: T.Color3f}[type(value)]
        made.CreateInput(name, sort).Set(Gf.Vec3f(*value) if isinstance(value, tuple) else value)
    return made


def wire(to, name, source, out="out"):
    to.CreateInput(name, T.Color3f).ConnectToSource(source.CreateOutput(out, T.Color3f))


def material(stage, path, top="wood", texture="grain", file="/tex/grain.png", rough=.35, preview=True):
    made = UsdShade.Material.Define(stage, path)
    surface = shader(stage, path + "/" + top, SURFACE, specular_roughness=rough)
    wire(surface, "base_color", shader(stage, path + "/" + texture, TEXTURE, file=file))
    made.CreateSurfaceOutput("mtlx").ConnectToSource(surface.CreateOutput("surface", T.Token))
    if preview:                         # as Houdini writes one beside it
        plain = shader(stage, path + "/" + top + "_preview", "UsdPreviewSurface", roughness=rough)
        made.CreateSurfaceOutput().ConnectToSource(plain.CreateOutput("surface", T.Token))
    return made


def bind(stage, path, to):
    UsdShade.MaterialBindingAPI.Apply(stage.GetPrimAtPath(path)).Bind(UsdShade.Material(stage.GetPrimAtPath(to)))


def scene():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.Xform.Define(stage, "/set").AddTranslateOp().Set((0, 0, 0))
    for name in ("crate", "floor"):
        UsdGeom.Xform.Define(stage, "/set/" + name)
        UsdGeom.Mesh.Define(stage, "/set/%s/shape" % name)
        UsdGeom.Mesh.Define(stage, "/set/%s/trim" % name)
    UsdGeom.Xform.Define(stage, "/lights").AddTranslateOp().Set((0, 0, 0))
    key = UsdLux.RectLight.Define(stage, "/lights/key")
    key.CreateExposureAttr(1.5)
    key.AddTranslateOp().Set((0, 3, 4))
    key.AddRotateXYZOp().Set((-30, 20, 0))
    UsdLux.DomeLight.Define(stage, "/lights/sky").CreateTextureFileAttr("/tex/sky.exr")
    cam = UsdGeom.Camera.Define(stage, "/cam/main")
    cam.CreateFocalLengthAttr(.5)
    cam.CreateHorizontalApertureAttr(.36)
    material(stage, "/materials/wood")
    material(stage, "/materials/stone", top="stone", texture="rock", file="/tex/rock.png", rough=.8)
    bind(stage, "/set/crate", "/materials/wood")
    bind(stage, "/set/floor", "/materials/stone")
    settings = UsdRender.Settings.Define(stage, "/Render/settings")
    settings.CreateResolutionAttr(Gf.Vec2i(1920, 1080))
    settings.CreateCameraRel().SetTargets(["/cam/main"])
    settings.GetPrim().CreateAttribute("karma:global:pathtracedsamples", T.Int).Set(128)
    product = UsdRender.Product.Define(stage, "/Render/products/beauty")
    product.CreateProductNameAttr("/render/look_v001.exr")
    for name in ("C", "albedo"):
        UsdRender.Var.Define(stage, "/Render/products/vars/" + name).CreateSourceNameAttr(name)
    product.CreateOrderedVarsRel().SetTargets(["/Render/products/vars/C", "/Render/products/vars/albedo"])
    settings.CreateProductsRel().SetTargets(["/Render/products/beauty"])
    return stage


def kept(look):
    """As it comes back from the file."""
    return mark.Look(**{**look.__dict__, **json.loads(json.dumps({"prims": look.prims, "shaders": look.shaders}))})


def result(before, after, scenes=("", ""), frame=1):
    old = before if isinstance(before, mark.Look) else kept(mark.read(before, frame))
    return compare.compare(old, mark.read(after, frame), scenes, defaults)


def lines(before, after, scenes=("", "")):
    """{(kind, path, setting): (before, after)}; the reading must have come to its end."""
    told = result(before, after, scenes)
    assert told.finished and not told.unread
    found = {(c.kind, c.path, c.setting): (c.before, c.after) for c in told.changes}
    assert len(found) == len(told.changes)
    return found


def after(change):
    """The lines for one change to ``scene()``."""
    stage = scene()
    old = kept(mark.read(stage, 1))
    change(stage)
    return lines(old, stage)
