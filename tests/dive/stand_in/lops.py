"""LOP nodes that author real USD layers with pxr. Each adds its own layer over its input."""
from __future__ import annotations

import fnmatch

from . import _strict as S
from . import node as N
from .sops import CookError, Cook, later_output


def _pxr():
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, Vt
    return Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, Vt


def compose(layers):
    """A stage for layers given weakest first."""
    _, Sdf, Usd = _pxr()[:3]
    root = Sdf.Layer.CreateAnonymous("stage.usda")
    root.subLayerPaths = [layer.identifier for layer in reversed(layers)]
    stage = Usd.Stage.Open(root)
    return stage


def _join(lists):
    """Stack several inputs' layers, weakest first, keeping a shared one once (its strongest)."""
    flat = [layer for layers in lists for layer in layers]
    out = []
    for i, layer in enumerate(flat):
        if layer not in flat[i + 1:]:
            out.append(layer)
    return out


class Author:
    """One node's own edits: ``stage`` composes everything, edits land in ``layer``."""

    def __init__(self, cook, base, accumulate=True):
        _, Sdf, Usd = _pxr()[:3]
        self.cook, self.node, self.base = cook, cook.node, list(base)
        self.layer = Sdf.Layer.CreateAnonymous(f"{cook.node._name}.usda")
        if accumulate and cook.scene.world.active_layer_accumulates and self.base:
            self.layer.TransferContent(self.base[-1])
            self.base = self.base[:-1]
        self.stage = compose(self.base + [self.layer])
        self.stage.SetEditTarget(Usd.EditTarget(self.layer))
        self.touched = []

    def touch(self, prim):
        path = prim.GetPath()
        if path not in self.touched:
            self.touched.append(path)
        return prim

    def define(self, path, type_name):
        parent = path.rsplit("/", 1)[0]
        if parent and not self.stage.GetPrimAtPath(parent):
            self.define(parent, "Xform" if not parent.startswith("/materials") else "Scope")
        return self.touch(self.stage.DefinePrim(path, type_name))

    def matching(self, pattern):
        words = pattern.split()
        return [p for p in self.stage.Traverse()
                if any(fnmatch.fnmatchcase(str(p.GetPath()), w) for w in words)]

    def done(self):
        self.node.__dict__["_modified"] = tuple(self.touched)
        return self.base + [self.layer]


def _transform(c, author, prim):
    Gf, _, _, UsdGeom = _pxr()[:4]
    move, rotate, scale = c.vector("t"), c.vector("r"), c.vector("s") * c.parm("scale")
    api = UsdGeom.XformCommonAPI(prim)
    if move.any():
        api.SetTranslate(Gf.Vec3d(*[float(x) for x in move]))
    if rotate.any():
        api.SetRotate(Gf.Vec3f(*[float(x) for x in rotate]))
    if (scale != 1).any():
        api.SetScale(Gf.Vec3f(*[float(x) for x in scale]))


_LIGHT_ATTRS = (("xn__inputsintensity", "inputs:intensity", "Float"),
                ("xn__inputsexposure", "inputs:exposure", "Float"),
                ("xn__inputscolor", "inputs:color", "Color3f"),
                ("xn__inputsenableColorTemperature", "inputs:enableColorTemperature", "Bool"),
                ("xn__inputscolorTemperature", "inputs:colorTemperature", "Float"))


def _lux_attributes(c, prim):
    Gf, Sdf = _pxr()[:2]
    for stem, usd_name, type_name in _LIGHT_ATTRS:
        names = list(c.node._parms)
        control = next((n for n in names if n.startswith(stem + "_control")), None)
        value_names = [n for n in names if n.startswith(stem + "_") and "_control" not in n]
        if not value_names or (control and c.parm(control) != "set"):
            continue
        if type_name == "Color3f":
            value = Gf.Vec3f(*[c.parm(n) for n in value_names[:3]])
        elif type_name == "Bool":
            value = bool(c.parm(value_names[0]))
        else:
            value = float(c.parm(value_names[0]))
        prim.CreateAttribute(usd_name, getattr(Sdf.ValueTypeNames, type_name)).Set(value)


def _light(c, author):
    path = c.parm("primpath")
    if c.node._type.startswith("domelight"):
        type_name = "DomeLight_1"
    elif c.node._type.startswith("distantlight"):
        type_name = "DistantLight"
    else:
        token = c.token("lighttype")
        type_name = "SphereLight" if token == "point" else token.replace("UsdLux", "")
    prim = author.define(path, type_name)
    _lux_attributes(c, prim)
    if c.node.parm("tx") is not None:
        _transform(c, author, prim)


def _camera(c, author):
    UsdGeom = _pxr()[3]
    prim = author.define(c.parm("primpath"), "Camera")
    camera = UsdGeom.Camera(prim)
    camera.CreateFocalLengthAttr(c.parm("focalLength") * 0.01)
    camera.CreateHorizontalApertureAttr(c.parm("horizontalAperture") * 0.01)
    camera.CreateVerticalApertureAttr(c.parm("verticalAperture") * 0.01)
    _transform(c, author, prim)


def _edit(c, author):
    for prim in author.matching(c.parm("primpattern")):
        author.touch(prim)
        _transform(c, author, prim)


def _sopimport(c, author):
    _, Sdf, _, UsdGeom, _, _, _, Vt = _pxr()
    path = c.parm("soppath")
    target = c.node.node(path) if path else None
    if target is None:
        if path:
            raise CookError(f"invalid SOP path {path}")
        return
    if target._category == "Object":
        target = target.displayNode()
    geo = c.scene._output(target)
    where = c.parm("primpath")
    author.define(where, "Xform")
    mesh = UsdGeom.Mesh(author.define(where + "/mesh_0", "Mesh"))
    mesh.CreatePointsAttr(Vt.Vec3fArray([tuple(map(float, p))
                                         for p in geo.attribs["point"]["P"].values]))
    mesh.CreateFaceVertexCountsAttr([int(len(geo.prim_points(i))) for i in range(geo.nprims)])
    mesh.CreateFaceVertexIndicesAttr([int(v) for v in geo.vertex_point])
    if "Cd" in geo.attribs["point"]:
        primvar = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
            "displayColor", Sdf.ValueTypeNames.Color3fArray, "vertex")
        primvar.Set(Vt.Vec3fArray([tuple(map(float, v[:3]))
                                   for v in geo.attribs["point"]["Cd"].values]))


def _sublayer(c, author):
    _, Sdf = _pxr()[:2]
    number = 1
    files = []
    while c.node.parm(f"filepath{number}") is not None:
        path = c.parm(f"filepath{number}")
        enable = c.node.parm(f"enable{number}")
        if path and (enable is None or enable.eval()):
            if path not in c.scene.disk_usd:
                raise CookError(f"cannot open {path}")
            files.append(c.scene.disk_usd[path])
        number += 1
    # the files sit above the input, the first one on top
    author.base = author.base + list(reversed(files))
    author.stage = compose(author.base + [author.layer])
    author.touched += [p.path for f in files for p in f.rootPrims]


def _assignmaterial(c, author):
    UsdShade = _pxr()[6]
    number = 1
    while c.node.parm(f"primpattern{number}") is not None:
        material = c.parm(f"matspecpath{number}")
        for prim in author.matching(c.parm(f"primpattern{number}")):
            target = author.stage.GetPrimAtPath(material) if material else None
            if target:
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material(target))
                author.touch(prim)
        number += 1


def _shader_inputs(c, author, vop, shader):
    Gf, Sdf = _pxr()[:2]
    seen = set()
    for state in vop._parms.values():
        template = state.template
        if template in seen or state.spec["type"] not in ("Float", "Int", "Toggle", "String"):
            continue
        seen.add(template)
        group = vop.parmTuple(template)
        if template == "signature" or group.isAtDefault():
            continue                      # measured: a value left at default is not written
        values = group.eval()
        if state.spec["type"] == "Float" and len(values) == 3:
            kind, value = "Color3f", Gf.Vec3f(*values)
        elif state.spec["type"] == "Float":
            kind, value = "Float", float(values[0])
        elif state.spec["type"] == "String":
            kind, value = ("Asset" if template == "file" else "String"), values[0]
        else:
            kind, value = "Int", int(values[0])
        shader.CreateInput(template, getattr(Sdf.ValueTypeNames, kind)).Set(value)


def _materiallibrary(c, author):
    _, Sdf, _, _, _, _, UsdShade = _pxr()[:7]
    prefix = c.parm("matpathprefix")
    surfaces = [n for n in c.node._children if n._type.startswith("mtlxstandard_surface")]
    for vop in surfaces:
        path = prefix.rstrip("/") + "/" + vop._name
        material = UsdShade.Material(author.define(path, "Material"))
        shader = UsdShade.Shader(author.define(f"{path}/{vop._name}", "Shader"))
        shader.CreateIdAttr("ND_standard_surface_surfaceshader")
        _shader_inputs(c, author, vop, shader)
        for index, source, _ in vop._input_entries():
            if source is None:
                continue
            upstream = UsdShade.Shader(author.define(f"{path}/{source._name}", "Shader"))
            upstream.CreateIdAttr("ND_" + source._type.replace("mtlx", "").split("::")[0])
            _shader_inputs(c, author, source, upstream)
            out = upstream.CreateOutput("out", Sdf.ValueTypeNames.Color3f)
            shader.CreateInput(vop._input_name(index),
                               Sdf.ValueTypeNames.Color3f).ConnectToSource(out)
        out = shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
        material.CreateSurfaceOutput("mtlx").ConnectToSource(out)


def _karma(c, author):
    Gf, Sdf, _, _, _, UsdRender = _pxr()[:6]
    settings = UsdRender.Settings(author.define(c.parm("primpath"), "RenderSettings"))
    settings.CreateResolutionAttr(Gf.Vec2i(c.parm("resolutionx"), c.parm("resolutiony")))
    camera = c.parm("camera")
    if camera:
        settings.CreateCameraRel().SetTargets([Sdf.Path(camera)])
    settings.GetPrim().CreateAttribute("karma:global:pathtracedsamples",
                                       Sdf.ValueTypeNames.Int).Set(c.parm("pathtracedsamples"))


AUTHORS = {"light": _light, "domelight": _light, "distantlight": _light, "camera": _camera,
           "edit": _edit, "sopimport": _sopimport, "sublayer": _sublayer,
           "assignmaterial": _assignmaterial, "materiallibrary": _materiallibrary,
           "karmarendersettings": _karma, "karmarenderproperties": _karma,
           "merge": None, "switch": None, "null": None, "subnet": None, "output": None}


def cook(node):
    """The node's output: USD layers, weakest first."""
    c = Cook(node)
    scene = node._scene
    base_type = node._type.split("::")[0]
    wired = sorted(node._wires)

    def layers(index):
        source = node._source(index)
        return [] if source is None else scene._output(source)

    node.__dict__["_modified"] = ()
    if node._locked_asset or base_type == "subnet":
        chosen = next((n for n in node._children if n._type == "output"), None) \
            or next((n for n in node._children if n._display), None)
        return list(scene._output(chosen)) if chosen else layers(0)
    if base_type == "merge":
        lists = [layers(i) for i in wired]
        if scene.world.merge_first_strongest:
            lists.reverse()
        return _join(lists)
    if base_type == "switch":
        if not wired:
            return []
        return list(layers(wired[max(0, min(c.parm("input"), len(wired) - 1))]))
    base = layers(0)
    if base_type in ("null", "output"):
        return list(base)
    author = Author(c, base, accumulate=base_type != "sublayer")
    if node._python is not None:
        node._python(author, c)
    elif base_type in AUTHORS:
        AUTHORS[base_type](c, author)
    else:
        raise CookError(f"the stand-in cannot compute a {base_type} LOP: give it a cook with "
                        "scene.set_python")
    return author.done()


@N._flagged
@S.hou_class("hou.LopNode")
class LopNode(N.OpNodeBase):
    def stage(self, use_last_cook_context_options=True, context_options=None, frame=None,
              apply_viewport_overrides=False, ignore_errors=False, apply_post_layers=True,
              output_index=0):
        if output_index:
            return later_output(self, output_index).stage(frame=frame)
        if frame is not None:
            return self._scene._at_frame(frame, lambda: self._scene._stage_of(self))
        return self._scene._stage_of(self)

    def activeLayer(self):
        layers = self._scene._pull(self)
        if not layers:
            return _pxr()[1].Layer.CreateAnonymous()
        return layers[-1]

    def lastModifiedPrims(self):
        self._scene._pull(self)
        return tuple(self.__dict__.get("_modified", ()))
