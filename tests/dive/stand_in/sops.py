"""SOP nodes that really compute. Each cook takes the input data and returns new data."""
from __future__ import annotations

import fnmatch

import numpy as np

from . import _strict as S
from . import node as N
from .geometry import DETAIL, POINT, PRIM, VERTEX, Data, Geo, Geometry


class CookError(Exception):
    pass


class Cook:
    """What one cook sees. A test's own cook function gets this too."""

    def __init__(self, node):
        self.node = node
        self.scene = node._scene
        self.frame = node._scene.frame

    def parm(self, name):
        return self.node.parm(name).eval()

    def token(self, name):
        """The menu choice by name, also for parms the catalog types as Int with a menu."""
        parm = self.node.parm(name)
        tokens, value = parm.menuItems(), parm.eval()
        return tokens[value] if tokens and not isinstance(value, str) else parm.evalAsString()

    def vector(self, name):
        return np.array(self.node.parmTuple(name).eval(), np.float32)

    def geo(self, index=0):
        source = self.node._source(index)
        if source is None:
            return None
        return self.scene._output(source)

    def need(self, index=0):
        geo = self.geo(index)
        if geo is None:
            raise CookError(f"input {index + 1} is not connected")
        return geo

    def inputs(self):
        return [self.geo(i) for i in sorted(self.node._wires)]


def _box(c):
    size = c.vector("size") * c.parm("scale") / 2.0
    center = c.vector("t")
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], np.float32)
    geo = Geo()
    geo.set_topology(corners * size + center,
                     [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4],
                      [1, 5, 7, 3]])
    return geo


def _grid(c):
    rows, cols = max(2, c.parm("rows")), max(2, c.parm("cols"))
    sx, sy = c.vector("size")
    xs = np.linspace(-sx / 2, sx / 2, cols)
    zs = np.linspace(-sy / 2, sy / 2, rows)
    points = np.array([[x, 0.0, z] for z in zs for x in xs], np.float32) + c.vector("t")
    prims = [[r * cols + k, r * cols + k + 1, (r + 1) * cols + k + 1, (r + 1) * cols + k]
             for r in range(rows - 1) for k in range(cols - 1)]
    geo = Geo()
    geo.set_topology(points, prims)
    return geo


def _pass(c):
    geo = c.geo(0)
    return Geo() if geo is None else geo.copy()


def _group_mask(geo, cls, text):
    count = geo.count(cls)
    mask = np.zeros(count, bool)
    if not text.strip():
        mask[:] = True
        return mask
    for word in text.split():
        invert = word.startswith("!")
        word = word.lstrip("!")
        hit = np.zeros(count, bool)
        if word == "*":
            hit[:] = True
        elif word.replace("-", "").isdigit():
            a, _, b = word.partition("-")
            hit[int(a):int(b or a) + 1] = True
        else:
            for name, (members, _) in geo.groups.get(cls, {}).items():
                if fnmatch.fnmatchcase(name, word):
                    hit |= members
        mask = mask & ~hit if invert else mask | hit
    return mask


def _color(c):
    geo = c.need().copy()
    cls = c.token("class")
    rgb = c.vector("color")
    if geo.has(cls, "Cd"):
        values = geo.get(cls, "Cd")
    else:
        values = np.ones((geo.count(cls), 3), np.float32)
    group = c.parm("group")
    mask = _group_mask(geo, cls, group) if cls in (POINT, PRIM) else np.ones(len(values), bool)
    values[mask] = rgb
    geo.set(cls, "Cd", values, "float")
    return geo


def _wrangle(c):
    geo = c.need().copy() if c.node._wires else Geo()
    if c.node._python is not None:
        c.node._python(geo, c)
    return geo


def _attribcreate(c):
    geo = c.geo(0)
    geo = Geo() if geo is None else geo.copy()
    modern = c.node._type.endswith("::2.0")
    tail = "1" if modern else ""
    name = c.parm("name" + tail)
    if not name:
        return geo
    cls, kind = c.token("class" + tail), c.token("type" + tail)
    size = c.parm("size" + tail)
    if kind in ("index", "stringarray"):
        geo.set(cls, name, c.parm("string" + tail), "string")
        return geo
    stem = f"value{tail}v" if modern else "value"
    value = [c.parm(f"{stem}{i + 1}") for i in range(min(size, 4))]
    number = "int" if kind.startswith("int") else "float"
    geo.set(cls, name, np.tile(value, (geo.count(cls), 1)), number)
    return geo


def _promote(c):
    geo = c.need().copy()
    name, source, target = c.parm("inname"), c.token("inclass"), c.token("outclass")
    if not geo.has(source, name):
        raise CookError(f"no {source} attribute '{name}'")
    data = geo.attribs[source][name]
    new_name = c.parm("outname") if c.parm("useoutname") else name
    count = geo.count(target)
    if data.kind == "string":
        values = [data.values[0] if data.values else ""] * count
    elif (source, target) == (POINT, VERTEX):
        values = data.values[geo.vertex_point]
    else:
        method = {"max": np.max, "min": np.min, "mean": np.mean, "sum": np.sum,
                  "first": lambda a, axis: a[0], "last": lambda a, axis: a[-1],
                  "median": np.median}.get(c.token("method"), np.mean)
        if (source, target) == (POINT, PRIM):
            values = np.array([method(data.values[geo.prim_points(i)], axis=0)
                               for i in range(count)])
        else:
            one = method(data.values, axis=0) if len(data.values) else np.zeros(data.size)
            values = np.tile(one, (count, 1))
        values = values.astype(data.values.dtype)
    if c.parm("deletein") and not (source == POINT and name == "P"):
        geo.remove(source, name)
    geo.set(target, new_name, values, data.kind)
    return geo


def _attribdelete(c):
    geo = c.need().copy()
    for cls, parm in ((POINT, "ptdel"), (VERTEX, "vtxdel"), (PRIM, "primdel"), (DETAIL, "dtldel")):
        for pattern in c.parm(parm).split():
            for name in [n for n in geo.attribs[cls] if fnmatch.fnmatchcase(n, pattern) and n != "P"]:
                geo.remove(cls, name)
    return geo


def _attribrename(c):
    geo = c.need().copy()
    pairs = ((POINT, "frompt", "topt"), (VERTEX, "fromvtx", "tovtx"),
             (PRIM, "frompr", "topr"), (DETAIL, "fromdtl", "todtl"))
    for cls, source, target in pairs:
        for i in range(1, 9):
            old, new = c.node.parm(f"{source}{i}"), c.node.parm(f"{target}{i}")
            if old is None or new is None or not old.eval() or not new.eval():
                continue
            if old.eval() in geo.attribs[cls]:
                geo.attribs[cls][new.eval()] = geo.attribs[cls].pop(old.eval())
    return geo


def _normal(c):
    geo = c.need().copy()
    points = geo.attribs[POINT]["P"].values
    normals = np.zeros_like(points)
    for i in range(geo.nprims):
        ids = geo.prim_points(i)
        if len(ids) >= 3:
            a, b, d = points[ids[0]], points[ids[1]], points[ids[2]]
            normals[ids] += np.cross(b - a, d - a)
    length = np.linalg.norm(normals, axis=1)
    normals[length > 0] /= length[length > 0][:, None]
    geo.set(POINT, "N", normals, "float")
    return geo


def _merge(c):
    return Geo.merge([g for g in c.inputs() if g is not None])


def _switch(c):
    wired = sorted(c.node._wires)
    if not wired:
        raise CookError("nothing is connected")
    index = max(0, min(c.parm("input"), len(wired) - 1))
    return c.geo(wired[index]).copy()


def _switchif(c):
    """Its tests are not worked out here: the scene's cook of the node returns the number of the input."""
    return c.geo(c.node._python(None, c)).copy()


def _object_merge(c):
    found = []
    number = 1
    while True:
        path = c.node.parm(f"objpath{number}")
        if path is None:
            break
        enable = c.node.parm(f"enable{number}")
        if path.eval() and (enable is None or enable.eval()):
            target = c.node.node(path.eval())
            number += 1
            if target is None:              # measured in 22.0.508: nothing comes in, and errors() is empty
                continue
            if target._category == "Object":
                target = target.displayNode() or target.renderNode()
            found.append(c.scene._output(target))
        else:
            number += 1
    return Geo.merge([g for g in found if g is not None])


def _blast(c):
    geo = c.need()
    kind = c.token("grouptype")
    text = c.parm("group")
    cls = PRIM if kind == "prims" else POINT
    if kind == "guess" and not any(w in geo.groups[POINT] for w in text.split()):
        cls = PRIM
    if not text.strip():
        return geo.copy()
    mask = _group_mask(geo, cls, text)
    keep = mask if c.parm("negate") else ~mask
    if cls == POINT:
        return geo.rebuild(np.flatnonzero(keep))
    prims = np.flatnonzero(keep)
    used = sorted({int(p) for i in prims for p in geo.prim_points(i)})
    return geo.rebuild(used, list(prims))


def _sort(c):
    geo = c.need()
    kind = c.token("ptsort")
    order = np.arange(geo.npoints)
    points = geo.attribs[POINT]["P"].values
    if kind in ("byx", "byy", "byz"):
        order = np.argsort(points[:, "xyz".index(kind[-1])], kind="stable")
    elif kind == "rev":
        order = order[::-1]
    elif kind == "seed":
        order = np.random.default_rng(c.parm("pointseed")).permutation(geo.npoints)
    elif kind == "shif":
        order = np.roll(order, c.parm("pointoffset"))
    if c.parm("pointreverse"):
        order = order[::-1]
    return geo.rebuild(order, list(range(geo.nprims)))


def _scatter(c):
    geo = c.need()
    count = max(0, c.parm("npts"))
    rng = np.random.default_rng(int(c.parm("seed")))
    out = Geo()
    if geo.nprims:
        chosen = rng.integers(0, geo.nprims, count)
        points = geo.attribs[POINT]["P"].values
        rows = []
        for i in chosen:
            ids = geo.prim_points(i)
            weight = rng.random(len(ids))
            rows.append(weight @ points[ids] / weight.sum())
        out.set_topology(rows, [])
        near = np.array([geo.prim_points(i)[0] for i in chosen], int)
        for name, data in geo.attribs[POINT].items():
            if name != "P" and count:
                out.attribs[POINT][name] = data.take(near)
    return out


def _copytopoints(c):
    source, targets = c.need(0), c.need(1)
    copies = []
    for i, where in enumerate(targets.attribs[POINT]["P"].values):
        one = source.copy()
        one.set(POINT, "P", source.attribs[POINT]["P"].values + where, "float")
        for name, data in targets.attribs[POINT].items():
            if name != "P":
                one.attribs[POINT][name] = data.take([i] * one.npoints)
        copies.append(one)
    return Geo.merge(copies)


def _rotation(degrees):
    out = np.eye(3)
    for axis, angle in enumerate(np.radians(degrees)):
        a, b = [(1, 2), (2, 0), (0, 1)][axis]
        m = np.eye(3)
        m[a, a] = m[b, b] = np.cos(angle)
        m[a, b], m[b, a] = -np.sin(angle), np.sin(angle)
        out = m @ out
    return out


def _xform(c):
    geo = c.need().copy()
    move, rotate = c.vector("t"), c.vector("r")
    scale = c.vector("s") * c.parm("scale")
    if not (np.any(move) or np.any(rotate) or np.any(scale != 1)):
        return geo
    points = geo.attribs[POINT]["P"].values * scale
    geo.set(POINT, "P", points @ _rotation(rotate).T + move, "float")
    if geo.has(POINT, "N") and np.any(rotate):
        geo.set(POINT, "N", geo.attribs[POINT]["N"].values @ _rotation(rotate).T, "float")
    return geo


def _groupcreate(c):
    geo = c.need().copy()
    name = c.parm("groupname")
    cls = PRIM if c.token("grouptype") in ("primitive", "prims", "prim") else POINT
    if name:
        geo.set_group(cls, name, _group_mask(geo, cls, c.parm("basegroup") if c.parm("groupbase")
                                             else ""))
    return geo


def _subnet(c):
    inner = c.node._children
    outputs = sorted((n for n in inner if n._type == "output"), key=lambda n: n.parm("outputidx").eval())
    chosen = outputs[0] if outputs else next((n for n in inner if n._display), None)
    if chosen is None:
        return _pass(c)
    return c.scene._output(chosen).copy()


def later_output(node, index):
    """The Output node inside a subnet that makes output ``index``. Its errors aren't modelled."""
    found = next((n for n in node._children
                  if n._type == "output" and n.parm("outputidx").eval() == index), None)
    if found is None:
        raise S.OperationFailed(f"{node.path()} has no output {index}")
    return found


def _loop_end(c):
    geo = c.need().copy()
    geo.renumber()           # what comes out of a loop is rebuilt, not passed on
    return geo


def _dopimport(c):
    geo = Geo()
    geo.set_topology([[0.1 * c.frame, float(i), 0.0] for i in range(16)], [])
    if c.node._python is not None:
        c.node._python(geo, c)
    return geo


def _file(c):
    path = c.parm("file")
    if c.token("filemode") in ("write", "none"):
        return _pass(c)
    if path not in c.scene.disk:
        raise CookError(f"cannot read {path}")
    return c.scene.disk[path].copy()


def _filecache(c):
    if c.parm("loadfromdisk"):
        path = c.parm("file") if c.token("filemethod") != "constructed" else c.parm("basename")
        if path in c.scene.disk:
            return c.scene.disk[path].copy()
        if not c.node._wires:
            raise CookError(f"cannot read {path}")
    return _pass(c)


COOKS = {
    "box": _box, "grid": _grid, "null": _pass, "output": _pass, "block_begin": _pass,
    "compile_begin": _pass, "compile_end": _pass, "block_end": _loop_end, "color": _color,
    "attribwrangle": _wrangle, "attribcreate": _attribcreate, "attribpromote": _promote,
    "attribdelete": _attribdelete, "attribute": _attribrename, "normal": _normal,
    "merge": _merge, "switch": _switch, "switchif": _switchif, "object_merge": _object_merge,
    "blast": _blast,
    "sort": _sort, "scatter": _scatter, "copytopoints": _copytopoints, "xform": _xform,
    "groupcreate": _groupcreate, "subnet": _subnet, "dopimport": _dopimport, "file": _file,
    "filecache": _filecache,
}


def cook(node):
    base = node._type.split("::")[0]
    if node._locked_asset or base == "subnet":
        return _subnet(Cook(node))
    if node._python is not None and base not in ("dopimport", "attribwrangle", "switchif"):
        geo = _pass(Cook(node))
        node._python(geo, Cook(node))
        return geo
    maker = COOKS.get(base)
    if maker is None:
        if node._python is None:
            raise CookError(f"the stand-in cannot compute a {base} node: give it a cook with "
                            "scene.set_python")
    return maker(Cook(node))


@N._flagged
@S.hou_class("hou.SopNode")
class SopNode(N.OpNodeBase):
    def geometry(self, output_index=0):
        if output_index:
            return later_output(self, output_index).geometry()
        geo = self._scene._geometry_of(self)
        return None if geo is None else Geometry(geo, self)

    def geometryAtFrame(self, frame, output_index=0):
        geo = self._scene._at_frame(frame, lambda: self._scene._output(self))
        return None if geo is None else Geometry(geo, self)

    def inputGeometry(self, index):
        source = self._source(index)
        return None if source is None else source.geometry()

    def renderNode(self):
        return next((c for c in self.children() if c._render), None)

    def isHardLocked(self):
        return self._hard

    def isSoftLocked(self):
        return False

    def setHardLocked(self, on):
        """Freeze the geometry: the node keeps what it last gave, whatever is above."""
        self._scene._mutating(f"lock {self.path()}")
        if on:
            self._scene._pull(self)
        self.__dict__["_hard"] = bool(on)
        self._scene._changed(self, f"lock {self.path()}")

    def createDigitalAsset(self, name, hda_file_name, description=None,
                           ignore_external_references=False):
        """This subnet becomes a locked asset. Nothing is written to disk."""
        self._scene._mutating(f"createDigitalAsset {self.path()}")
        self.__dict__.update(_type=name, _locked_asset=True, _library=hda_file_name,
                             _matches=True, _unlocked=False)
        self._scene._changed(self, f"asset {self.path()}")
        return self

    def managesAttribDataIds(self):
        return self._scene.world.data_ids == "shared"
