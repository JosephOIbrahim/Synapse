"""LOP nodes that author real USD layers with pxr. Each adds its own layer over its input."""
from __future__ import annotations

import fnmatch
import sys
import types

import pytest

from . import _strict as S
from . import node as N
from .sops import CookError, Cook, later_output


def _pxr():
    # GitHub's test job has no OpenUSD. A stand-in stage can't exist there, so the test that asks for one is skipped.
    pytest.importorskip("pxr", exc_type=ImportError)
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
            above = self.base[-1].identifier
            cook.scene._lines[self.layer.identifier] = cook.scene._lines.get(above, above)
            self.base = self.base[:-1]
        cook.scene._lines.setdefault(self.layer.identifier, self.layer.identifier)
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


def _edits(c, author):
    """The prims a light or camera node works on when it edits what comes in, or None when it makes its own."""
    if c.token("createprims") == "on":
        return None
    return [author.touch(p) for p in author.matching(c.parm("primpattern"))]


def _light(c, author):
    held = _edits(c, author)
    if held is not None:
        for prim in held:
            _lux_attributes(c, prim)
        return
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
    held = _edits(c, author)
    if held is not None:
        for prim in held:
            if c.parm("focalLength_control") == "set":
                UsdGeom.Camera(prim).CreateFocalLengthAttr(c.parm("focalLength") * 0.01)
        return
    prim = author.define(c.parm("primpath"), "Camera")
    camera = UsdGeom.Camera(prim)
    camera.CreateFocalLengthAttr(c.parm("focalLength") * 0.01)
    camera.CreateHorizontalApertureAttr(c.parm("horizontalAperture") * 0.01)
    camera.CreateVerticalApertureAttr(c.parm("verticalAperture") * 0.01)
    _transform(c, author, prim)


def _prune(c, author):
    UsdGeom = _pxr()[3]
    number = 1
    while c.node.parm(f"primpattern{number}") is not None:
        for prim in author.matching(c.parm(f"primpattern{number}")) if c.parm(f"enable{number}") else ():
            author.touch(prim)
            prim.SetActive(False) if c.parm("method") == "deactivate" else UsdGeom.Imageable(prim).MakeInvisible()
        number += 1


def _configure(c, author):
    UsdGeom = _pxr()[3]
    for prim in author.matching(c.parm("primpattern")):
        author.touch(prim)
        if c.parm("setvisibility") and c.parm("visibility") == "invisible":
            UsdGeom.Imageable(prim).MakeInvisible()
        if c.parm("setactivation"):
            prim.SetActive(bool(c.parm("activation")))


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
    author.define(c.parm("primpath"), "Xform")
    # Geometry without a path of its own lands under Import Path Prefix, not Primitive Path (measured, 22.0.508).
    where = c.parm("pathprefix") if c.parm("enable_pathprefix") else c.parm("primpath")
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


def _write(shader, name, spec_type, values):
    Gf, Sdf = _pxr()[:2]
    if spec_type == "Float" and len(values) == 3:
        kind, value = "Color3f", Gf.Vec3f(*values)
    elif spec_type == "Float":
        kind, value = "Float", float(values[0])
    elif spec_type == "String":
        kind, value = ("Asset" if name == "file" else "String"), values[0]
    else:
        kind, value = "Int", int(values[0])
    shader.CreateInput(name, getattr(Sdf.ValueTypeNames, kind)).Set(value)


def _shader_inputs(vop, shader):
    seen, wired = set(), {vop._input_name(i) for i, _s, _o in vop._input_entries()}
    signature = vop.parm("signature").evalAsString() if "signature" in vop._parms else ""
    for state in vop._parms.values():
        template = state.template
        if template in seen or state.spec["type"] not in ("Float", "Int", "Toggle", "String"):
            continue
        seen.add(template)
        group = vop.parmTuple(template)
        name = template.removesuffix("_" + signature) if signature else template
        if template == "signature" or group.isAtDefault() or name in wired:
            continue                      # measured: a value left at default is not written
        _write(shader, name, state.spec["type"], group.eval())


def _feeding(vop, output):
    """What really makes an output: ("node", vop, output) or ("value", parameter tuple, None)."""
    def into(node, name):
        for index, source, out in node._input_entries():
            if node._input_name(index) == name or name is None:
                return _feeding(source, source._output_name(out))
        return "value", node.parmTuple(name), None
    kind = vop._type.split("::")[0]
    if kind == "null":
        return into(vop, None)
    if kind == "subnetconnector":         # an input of the subnet it sits in
        return into(vop._parent, vop.parm("parmname").eval())
    if kind == "subnet":
        return into(_connector(vop, output), None)
    return "node", vop, output


def _connector(subnet, output):
    return next(n for n in subnet._children if n._type.startswith("subnetconnector")
                and n.parm("connectorkind").evalAsString() == "output" and n.parm("parmname").eval() == output)


def _author_shader(c, author, vop, place, done):
    """The shader and all that feeds it. ``place`` turns a node into its path on the stage."""
    _, Sdf, _, _, _, _, UsdShade = _pxr()[:7]
    path = place(vop)
    if path in done:
        return done[path]
    shader = done[path] = UsdShade.Shader(author.define(path, "Shader"))
    shader.CreateIdAttr("ND_" + vop._type.replace("mtlx", "").split("::")[0])
    _shader_inputs(vop, shader)
    for index, source, out in vop._input_entries():
        kind, made, _name = _feeding(source, source._output_name(out))
        if kind == "value":
            _write(shader, vop._input_name(index), made[0]._state.spec["type"], made.eval())
            continue
        output = _author_shader(c, author, made, place, done).CreateOutput("out", Sdf.ValueTypeNames.Color3f)
        shader.CreateInput(vop._input_name(index), Sdf.ValueTypeNames.Color3f).ConnectToSource(output)
    return shader


def _materiallibrary(c, author):
    """Each surface, and each subnet with a surface in it, becomes a material. How Houdini names the
    shaders of nested subnets isn't measured, so a test can pick: "a/b" or "a_b".

    An entry can name a shader inside a subnet. The first one then puts nothing on the stage and nothing
    is raised (22.0.508, 13 of 13); later ones come through. With the shader's material flag set the first one
    came through too (T24, two runs)."""
    _, Sdf, _, _, _, _, UsdShade = _pxr()[:7]
    prefix = c.parm("matpathprefix").rstrip("/")
    joint = c.scene.__dict__.get("shader_joint", "/")
    number = 0
    while c.node.parm(f"matnode{number + 1}") is not None:
        number += 1
        held = c.parm(f"matnode{number}")
        vop = c.node.node(held) if "/" in held and c.parm(f"enable{number}") else None
        if vop is None or number == 1 and not vop.isMaterialFlagSet():
            continue
        path = c.parm(f"matpath{number}") or vop._name
        path = path if path.startswith("/") else prefix + "/" + path
        material = UsdShade.Material(author.define(path, "Material"))
        shader = _author_shader(c, author, vop, lambda v, path=path: path + "/" + v._name, {})
        material.CreateSurfaceOutput("mtlx").ConnectToSource(shader.CreateOutput("surface", Sdf.ValueTypeNames.Token))
    for top in c.node._children:
        surface = top
        if top._type == "subnet":
            surface = next((s for n in top._children if n._type.startswith("subnetconnector")
                            for _i, s, _o in n._input_entries()
                            if n.parm("connectorkind").evalAsString() == "output"), None)
        if surface is None or not surface._type.startswith("mtlxstandard_surface"):
            continue
        path = prefix + "/" + top._name

        def place(vop, top=top, path=path):
            home = top.path() if top._type == "subnet" else c.node.path()
            return path + "/" + vop.path()[len(home) + 1:].replace("/", joint)
        material = UsdShade.Material(author.define(path, "Material"))
        shader = _author_shader(c, author, surface, place, {})
        material.CreateSurfaceOutput("mtlx").ConnectToSource(shader.CreateOutput("surface", Sdf.ValueTypeNames.Token))


def _karma(c, author):
    Gf, Sdf, _, _, _, UsdRender = _pxr()[:6]
    settings = UsdRender.Settings(author.define(c.parm("primpath"), "RenderSettings"))
    settings.CreateResolutionAttr(Gf.Vec2i(c.parm("resolutionx"), c.parm("resolutiony")))
    camera = c.parm("camera")
    if camera:
        settings.CreateCameraRel().SetTargets([Sdf.Path(camera)])
    settings.GetPrim().CreateAttribute("karma:global:pathtracedsamples",
                                       Sdf.ValueTypeNames.Int).Set(c.parm("pathtracedsamples"))


class _Pwd:
    """The node as its own code sees it while it cooks."""

    def __init__(self, node, author):
        self._node, self._author = node, author

    def __getattr__(self, name):
        return getattr(self._node, name)

    def editableStage(self):
        return self._author.stage

    def setLastModifiedPrims(self, paths):
        self._author.touched[:] = [_pxr()[1].Path(path) for path in paths]


def _script(c, author):
    """The code in the node, worked out as text first and then run, as Houdini does."""
    here = _Pwd(c.node, author)
    names = {"hou": types.SimpleNamespace(node=c.scene.hou.node, pwd=lambda: here)}
    was = sys.modules.get("hou")
    sys.modules["hou"] = names["hou"]                       # some of the code imports it
    try:
        exec(compile(c.parm("python"), c.node.path(), "exec"), names)  # noqa: S102 -- the code under test
    except (CookError, S.OperationFailed):
        raise
    except Exception as error:
        raise CookError(f"Python error: {error!r}")
    finally:
        sys.modules["hou"] = was                            # None there means absent


AUTHORS = {"light": _light, "domelight": _light, "distantlight": _light, "camera": _camera,
           "edit": _edit, "prune": _prune, "configureprimitive": _configure, "sopimport": _sopimport, "sublayer": _sublayer,
           "assignmaterial": _assignmaterial, "materiallibrary": _materiallibrary,
           "karmarendersettings": _karma, "karmarenderproperties": _karma,
           "merge": None, "switch": None, "null": None, "subnet": None, "output": None, "configurelayer": None}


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
        return list(layers(c.parm("input")))    # past the last one nothing comes out (measured in 22.0.508)
    base = layers(0)
    if base_type in ("null", "output", "configurelayer"):
        return list(base)
    author = Author(c, base, accumulate=base_type != "sublayer")
    if node._python is not None:
        node._python(author, c)
        if base_type == "pythonscript" and not scene.world.script_lists_prims:
            author.touched.clear()              # measured in 22.0.508
    elif base_type == "pythonscript":
        _script(c, author)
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
        return self._scene._shared(layers)[-1]

    def lastModifiedPrims(self):
        self._scene._asks_the_stage(self, "lastModifiedPrims()")
        self._scene._pull(self)
        return tuple(self.__dict__.get("_modified", ()))


class ExportNode(LopNode):
    """usd_rop, usdrender_rop: in 22.0.508 a hou.RopNode, with neither a stage nor a display flag."""
    _hou = "hou.RopNode"

    def _none(self):
        raise AttributeError("an export node has none")
    stage = setDisplayFlag = isDisplayFlagSet = property(_none)
