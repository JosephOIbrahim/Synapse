"""A stand-in for Houdini's /stage, for the scene-recipe tests.

It holds a node network, parameters, wires, one display flag and an undo stack,
and composes a real USD stage from them when ``pxr`` is installed. Parameter
names, defaults and menus come from Houdini 22.0.508 (fixtures/scene_recipes_h22_parms.json); any
other name does not exist here, so an invented one fails a test.

What it cannot show, and only a Houdini run can: default values, menu tokens,
how a node really cooks, and undo inside a real session. Prim authoring below
is this file's guess at each LOP's result.
"""
from __future__ import annotations

import copy
import json
import re
import types
from contextlib import contextmanager
from pathlib import Path

_PARMS = json.loads((Path(__file__).parent / "fixtures" / "scene_recipes_h22_parms.json")
                    .read_text(encoding="utf-8"))["types"]
_VERSIONS = {"light": "light::2.0", "domelight": "domelight::3.0"}
_LOPS = dict.fromkeys(_PARMS)
_NOTHING = {"names": (), "defaults": {}, "menus": {}}
_SURFACE = {p + c for p in ("base_color", "specular_color", "opacity", "emission_color")
            for c in "rgb"} | {"base", "metalness", "specular", "specular_roughness", "specular_IOR",
                               "coat", "coat_roughness", "transmission", "emission", "subsurface"}


class OperationFailed(Exception):
    pass


class _Type:
    def __init__(self, name, category):
        self._name, self._category = name, category

    def name(self):
        return self._name

    def nameComponents(self):
        return ("", "", self._name.split("::")[0], "")

    def category(self):
        return self._category

    def maxNumInputs(self):
        return 9999 if self._name == "merge" else 1

    def maxNumOutputs(self):
        return 0 if self._name == "usdrender_rop" else 1

    def hasUnorderedInputs(self):
        return self._name == "merge"

    def definition(self):
        return None


class _Category:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class _Parm:
    def __init__(self, node, name):
        self._node, self._name = node, name

    def name(self):
        return self._name

    def path(self):
        return self._node.path() + "/" + self._name

    def node(self):
        return self._node

    def _held(self):
        known = _PARMS.get(self._node.type().name(), _NOTHING)["defaults"]
        generic = re.sub(r"\d+$", "#", self._name)
        return self._node._values.get(self._name, known.get(self._name, known.get(generic, 0)))

    def _menu(self):
        return _PARMS.get(self._node.type().name(), _NOTHING)["menus"].get(self._name)

    def eval(self):
        held, menu = self._held(), self._menu()
        if menu and menu["reads_index"] and isinstance(held, str):
            return menu["tokens"].index(held)
        return held.replace("$OS", self._node.name()) if isinstance(held, str) else held

    def rawValue(self):
        return str(self._held())

    def evalAsString(self):
        held, menu = self.eval(), self._menu()
        return menu["tokens"][held] if menu and isinstance(held, int) else str(held)

    unexpandedString = rawValue

    def set(self, value):
        if self._name in self._node._stuck:      # a parm that ignores writes, for broken-build tests
            return
        if self._name in self._node._locked:
            raise PermissionError("Parameter is locked: " + self._name)
        menu = self._menu()
        if menu and isinstance(value, str) and value not in menu["tokens"]:
            raise OperationFailed("Invalid menu item: " + value)
        self._node._hou._edit("Parameter Change")
        self._node._values[self._name] = value

    def pressButton(self):
        if self._name == "res_mode" and self.evalAsString() == "manual":    # its callback, 22.0.508
            self._node._locked.discard("resolutiony")

    def isDisabled(self):
        return False

    isHidden = isLocked = isDisabled

    def keyframes(self):
        return ()


class Node:
    def __init__(self, hou, parent, type_name, name, category):
        self._hou, self._parent, self._name = hou, parent, name
        self._type = _Type(type_name, category)
        self._values, self._inputs, self._children = {}, {}, {}
        self._display, self._errors, self._stuck = False, (), set()
        # A new Karma Render Settings holds its height with an expression (22.0.508).
        self._locked = {"resolutiony"} if type_name.startswith("karmarendersettings") else set()
        self._pos, self._comment, self._alive = (0.0, 0.0), "", True

    # identity
    def name(self): return self._name
    def type(self): return self._type
    def parent(self): return self._parent
    def isEditable(self): return True
    def isBypassed(self): return False
    def isInsideLockedHDA(self): return False
    isLockedHDA = isInsideLockedHDA
    def sessionId(self): return id(self)

    def path(self):
        return "/" + self._name if self._parent is None else self._parent.path() + "/" + self._name

    def __eq__(self, other):
        return isinstance(other, Node) and other.path() == self.path()

    def __hash__(self):
        return hash(self.path())

    # children
    def childTypeCategory(self):
        base = self._type.name().split("::")[0]
        return self._hou.categories[{"stage": "Lop", "obj": "Object", "materiallibrary": "Vop",
                                     "geo": "Sop"}.get(base, "Lop")]

    def children(self): return tuple(self._children.values())

    def node(self, path):
        if path.startswith("/"):
            return self._hou.node(path)
        found = self
        for part in path.split("/"):
            found = found._parent if part == ".." else found._children.get(part)
            if found is None:
                return None
        return found

    def createNode(self, type_name, node_name=None, **_kwargs):
        category = self.childTypeCategory()
        real = self._hou._resolve(category, type_name)
        if real is None:
            raise OperationFailed("Invalid node type name: " + type_name)
        base = node_name or type_name.split("::")[0] + "1"
        name, n = base, 0
        while name in self._children:            # Houdini takes the next free number
            n += 1
            name = re.sub(r"\d+$", "", base) + str(n)
        self._hou._edit("Create " + type_name)
        self._children[name] = Node(self._hou, self, real, name, category)
        return self._children[name]

    def destroy(self, **_kwargs):
        self._hou._edit("Delete")
        for sibling in self._parent.children():
            sibling._inputs = {i: v for i, v in sibling._inputs.items() if v[0] is not self}
        self._alive = False
        del self._parent._children[self._name]

    # parameters
    def _known(self, name):
        base = self._type.name()
        if base == "mtlxstandard_surface":
            return name in _SURFACE
        names = _PARMS.get(base, _NOTHING)["names"]
        return name in names or re.sub(r"\d+$", "#", name) in names

    def parm(self, name): return _Parm(self, name) if self._known(name) else None

    def parmTuple(self, name):
        for suffixes in ("xyz", "rgb", "xy"):
            if all(self._known(name + s) for s in suffixes):
                parms = [self.parm(name + s) for s in suffixes]
                return types.SimpleNamespace(
                    eval=lambda: tuple(p.eval() for p in parms),
                    set=lambda vs: [p.set(v) for p, v in zip(parms, vs, strict=True)],
                    __len__=lambda: len(parms))
        return None

    def parms(self): return tuple(self.parm(n) for n in self._values)

    # wires
    def setInput(self, index, source, output=0):
        self._hou._edit("Connect")
        if source is None:
            self._inputs.pop(index, None)
        else:
            self._inputs[index] = (source, output)

    def inputs(self):
        top = max(self._inputs, default=-1)
        return tuple(self._inputs.get(i, (None,))[0] for i in range(top + 1))

    def input(self, index): return self._inputs.get(index, (None,))[0]

    def inputConnections(self):
        return tuple(types.SimpleNamespace(
            inputNode=lambda s=s: s, outputNode=lambda: self, inputIndex=lambda i=i: i,
            outputIndex=lambda o=o: o, inputItem=lambda s=s: s, inputItemOutputIndex=lambda o=o: o)
            for i, (s, o) in sorted(self._inputs.items()))

    def outputs(self):
        return tuple(n for n in self._parent.children() if any(s is self for s, _ in n._inputs.values()))

    def dependents(self):
        return self.outputs()        # nothing here reads a node by reference

    def outputConnections(self):
        return tuple(c for n in self.outputs() for c in n.inputConnections() if c.inputNode() is self)

    def inputAncestors(self, **_kwargs):
        seen, todo = [], list(self.inputs())
        while todo:
            node = todo.pop()
            if node is not None and node not in seen:
                seen.append(node)
                todo.extend(node.inputs())
        return tuple(seen)

    def numOrderedInputs(self): return 0

    # state
    def errors(self): return self._errors
    def warnings(self): return ()
    def cook(self, force=False, frame_range=()):
        if self._errors:
            raise OperationFailed(self._errors[0])

    def position(self): return self._pos
    def size(self): return (1.0, 0.3)
    def setPosition(self, pos): self._pos = (pos[0], pos[1])
    def moveToGoodPosition(self, **_kwargs): raise AssertionError("shifts the artist's nodes; not allowed")
    def setComment(self, text): self._comment = text
    def comment(self): return self._comment
    def setGenericFlag(self, *_args): return None
    def isGenericFlagSet(self, *_args): return False
    def networkBoxes(self): return ()
    def setUserData(self, *_args): return None
    def userData(self, *_args): return None

    def __getattr__(self, name):
        lop = self.__dict__.get("_type") and self._type.category().name() == "Lop" \
            and self._type.name() != "usdrender_rop"
        if lop and name == "isDisplayFlagSet":
            return lambda: self._display
        if lop and name == "setDisplayFlag":
            return self._set_display
        if lop and name == "stage":
            return lambda: compose(self)
        if name == "displayNode":
            return lambda: next((n for n in self.children() if n._display), None)
        if name == "geometry" and self._type.category().name() == "Sop":
            return lambda: types.SimpleNamespace(intrinsicValue=lambda _n: 6, prims=lambda: range(6),
                                                 points=lambda: range(8))
        raise AttributeError(name)

    def _set_display(self, on):
        if "display" in self._stuck:
            return
        self._hou._edit("Display Flag")
        for sibling in self._parent.children():
            sibling._display = False
        self._display = bool(on)


class StandIn:
    """``hou``, as far as a recipe needs it."""

    OperationFailed = OperationFailed
    LopNode = Node
    Node = Node
    nodeFlag = types.SimpleNamespace(DisplayComment="DisplayComment", Display="Display")

    def __init__(self):
        self.categories = {n: _Category(n) for n in ("Lop", "Object", "Sop", "Vop", "Driver")}
        self._depth, self._label, self._undo, self._dirty, self._nested_undo_calls = 0, "", [], None, 0
        self.roots = {}
        for name in ("stage", "obj"):
            self.roots[name] = Node(self, None, name, name, self.categories["Object"])
        self.undos = types.SimpleNamespace(
            group=self._group, performUndo=self._perform_undo, areEnabled=lambda: True,
            undoLabels=lambda: tuple(label for label, _ in reversed(self._undo)),
            disabler=lambda: _nothing())

    # lookup
    def node(self, path):
        parts = path.strip("/").split("/")
        found = self.roots.get(parts[0])
        for part in parts[1:]:
            found = found and found._children.get(part)
        return found

    def _resolve(self, category, name):
        if category.name() == "Lop":
            name = _VERSIONS.get(name, name)
            return name if name in _LOPS or name in ("merge", "sphere", "cube", "sublayer") else None
        if category.name() == "Vop":
            return name if name == "mtlxstandard_surface" else None
        return name

    def nodeType(self, category, name=None):
        if name is None:
            cat, name = category.split("/", 1)
            category = self.categories[cat]
        real = self._resolve(category, name)
        return _Type(real, category) if real else None

    def preferredNodeType(self, full_name, _parent=None): return self.nodeType(full_name)
    def nodeTypeCategories(self): return self.categories
    def isUIAvailable(self): return False
    def applicationVersionString(self): return "22.0.508"
    def applicationVersion(self): return (22, 0, 508)
    def frame(self): return 1.0
    @staticmethod
    def Vector2(*xy): return tuple(xy[0]) if len(xy) == 1 else tuple(xy)

    # undo: one entry per outermost group, or per loose edit
    def _edit(self, label):
        if self._depth == 0:
            self._undo.append((label, self._save()))
        elif self._dirty is not None:
            self._undo.append((self._label, self._dirty))
            self._dirty = None

    def _save(self):
        return copy.deepcopy({n: _freeze(r) for n, r in self.roots.items()})

    @contextmanager
    def _group(self, label):
        if self._depth == 0:
            self._label, self._dirty = label, self._save()
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if self._depth == 0:
                self._dirty = None

    def _perform_undo(self):
        if self._depth:
            self._nested_undo_calls += 1
            raise OperationFailed("Cannot undo inside an undo group")
        if self._undo:
            _label, saved = self._undo.pop()
            for name, state in saved.items():
                _thaw(self.roots[name], state)
            _relink(self, saved)
        return True

    def state(self):
        """The whole scene as plain data, to compare before and after."""
        return self._save()


@contextmanager
def _nothing():
    yield


def _freeze(node):
    return {"type": node._type.name(), "cat": node._type.category().name(), "values": dict(node._values),
            "inputs": {i: (s.path(), o) for i, (s, o) in node._inputs.items()},
            "display": node._display, "pos": node._pos,
            "children": {n: _freeze(c) for n, c in node._children.items()}}


def _thaw(node, state):
    node._values, node._display, node._pos = dict(state["values"]), state["display"], state["pos"]
    kept = {}
    for name, child in state["children"].items():
        kept[name] = node._children.get(name) or Node(node._hou, node, child["type"], name,
                                                      node._hou.categories[child["cat"]])
        _thaw(kept[name], child)
    node._children = kept


def _relink(hou, saved):
    def walk(node, state):
        node._inputs = {i: (hou.node(p), o) for i, (p, o) in state["inputs"].items()}
        for name, child in state["children"].items():
            walk(node._children[name], child)
    for name, state in saved.items():
        walk(hou.roots[name], state)


def compose(node):
    """A USD stage for ``node``: every upstream LOP's prims, first input first."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)

    def place(prim, n):
        api = UsdGeom.XformCommonAPI(prim)
        api.SetTranslate(Gf.Vec3d(*(float(n.parm("t" + a).eval()) for a in "xyz")))
        api.SetRotate(Gf.Vec3f(*(float(n.parm("r" + a).eval()) for a in "xyz")))

    def author(n):
        kind, val = n.type().name().split("::")[0], lambda p: n.parm(p).eval()
        own = lambda root: val("primpath") or root + n.name()
        if kind in ("sphere", "cube"):
            shape = getattr(UsdGeom, kind.capitalize()).Define(stage, n._values.get("prim") or "/" + n.name())
            if "at" in n._values:            # a test's own shape: where it stands and how large it is
                UsdGeom.XformCommonAPI(shape).SetTranslate(Gf.Vec3d(*n._values["at"]))
                UsdGeom.XformCommonAPI(shape).SetScale(Gf.Vec3f(*n._values["scale"]))
        elif kind in ("light", "domelight"):
            token = "" if kind == "domelight" else n.parm("lighttype").evalAsString()
            schema = getattr(UsdLux, token[6:]) if token else UsdLux.DomeLight_1     # read in 22.0.400
            light = schema.Define(stage, own("/lights/"))
            light.CreateIntensityAttr(float(n._values.get("xn__inputsintensity_i0a", 1.0)))
            light.CreateExposureAttr(float(val("xn__inputsexposure_vya")))
            light.CreateNormalizeAttr(bool(n._values.get("xn__inputsnormalize_i0a", False)))
            light.CreateColorAttr(Gf.Vec3f(*(float(n._values.get("xn__inputscolor_zta" + c, 1.0)) for c in "rgb")))
            if token == "UsdLuxRectLight":
                light.CreateWidthAttr(float(n._values.get("xn__inputswidth_zta", 1.0)))
                light.CreateHeightAttr(float(n._values.get("xn__inputsheight_mva", 1.0)))
            place(light, n)
        elif kind == "camera":
            cam = UsdGeom.Camera.Define(stage, own("/cameras/"))
            cam.CreateFocalLengthAttr(float(val("focalLength")))
            cam.CreateHorizontalApertureAttr(float(val("horizontalAperture")))
            cam.CreateClippingRangeAttr(Gf.Vec2f(float(val("clippingRange1")), float(val("clippingRange2"))))
            place(cam, n)
        elif kind == "karmarendersettings":
            rs = UsdRender.Settings.Define(stage, val("primpath") or "/Render/rendersettings")
            rs.CreateResolutionAttr(Gf.Vec2i(int(val("resolutionx")), int(val("resolutiony"))))
            rs.GetPrim().CreateAttribute("husk:default_delegate", Sdf.ValueTypeNames.Token).Set(
                {"cpu": "BRAY_HdKarma", "xpu": "BRAY_HdKarmaXPU"}[n.parm("engine").evalAsString()])
            if val("camera"):
                rs.CreateCameraRel().SetTargets([val("camera")])
        elif kind == "materiallibrary":
            for shader in n.children():
                path = val("matpathprefix").rstrip("/") + "/" + shader.name()
                mat = UsdShade.Material.Define(stage, path)
                surf = UsdShade.Shader.Define(stage, path + "/" + shader.type().name())
                surf.CreateIdAttr("ND_standard_surface_surfaceshader")
                mat.CreateSurfaceOutput("mtlx").ConnectToSource(surf.ConnectableAPI(), "out")
        elif kind == "assignmaterial":
            target, mat = val("primpattern1"), val("matspecpath1")
            if target and stage.GetPrimAtPath(target) and stage.GetPrimAtPath(mat):
                prim = stage.GetPrimAtPath(target)
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material(stage.GetPrimAtPath(mat)))
        elif kind == "scatterinstances":
            scatter(n)
        elif kind == "sopimport" and n._hou.node(val("soppath") or "/none"):
            prefix = val("pathprefix") if val("enable_pathprefix") else "/" + n.name()
            root = val("primpath") if val("asreference") else prefix
            mesh = UsdGeom.Mesh.Define(stage, root + "/mesh_0")
            mesh.CreatePointsAttr([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
            mesh.CreateFaceVertexCountsAttr([3])
            mesh.CreateFaceVertexIndicesAttr([0, 1, 2])

    def scatter(n):
        root = val_of(n, "primpath") + "/pointinstancer"
        source = val_of(n, "protogroupprims0")
        inst = UsdGeom.PointInstancer.Define(stage, root)
        UsdGeom.Xform.Define(stage, root + "/Prototypes/a").GetPrim().GetReferences().AddInternalReference(source)
        if val_of(n, "addprototypesfromsecondinput"):
            return                      # measured in 22.0.508: an empty input leaves nothing to copy
        inst.CreatePrototypesRel().SetTargets([root + "/Prototypes/a"])
        count = int(val_of(n, "scattercount"))
        inst.CreatePositionsAttr([(i, 0, 0) for i in range(count)])
        inst.CreateProtoIndicesAttr([0] * count)

    def val_of(n, name):
        return n.parm(name).eval()

    seen = set()

    def walk(n):
        if n is None or n.path() in seen:
            return
        seen.add(n.path())
        for source in n.inputs():
            walk(source)
        author(n)

    walk(node)
    return stage


def scene(with_geometry=True):
    """A /stage with a displayed sphere, and /obj/geo1/OUT to import."""
    hou = StandIn()
    geo = hou.node("/obj").createNode("geo", "geo1")
    geo.createNode("null", "OUT")._display = True
    if with_geometry:
        hou.node("/stage").createNode("sphere", "ball").setDisplayFlag(True)
    hou._undo.clear()
    return hou


def install(monkeypatch, hou):
    """Point the real build_graph handler, and any module already importing hou, at ``hou``."""
    import sys
    from synapse.server import handlers_solaris_graph, main_thread
    monkeypatch.setitem(sys.modules, "hou", hou)
    for name, module in list(sys.modules.items()):
        if name.startswith("synapse.") and hasattr(module, "HOU_AVAILABLE"):
            monkeypatch.setattr(module, "hou", hou, raising=False)
            monkeypatch.setattr(module, "HOU_AVAILABLE", True)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    return handlers_solaris_graph
