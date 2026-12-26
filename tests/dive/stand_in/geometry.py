"""Geometry that really holds numbers, in numpy, with a data id per attribute.

Arrays are never changed in place: an edit makes a new attribute, so a node that passes geometry
through shares the very same data as its input.
"""
from __future__ import annotations

import itertools

import numpy as np

from . import _strict as S

_ids = itertools.count(1000)

POINT, PRIM, VERTEX, DETAIL = "point", "prim", "vertex", "detail"
CLASSES = (POINT, PRIM, VERTEX, DETAIL)
_KIND_TYPE = {"float": S.attribData.Float, "int": S.attribData.Int, "string": S.attribData.String,
              "dict": S.attribData.Dict}
_CLASS_TYPE = {POINT: S.attribType.Point, PRIM: S.attribType.Prim,
               VERTEX: S.attribType.Vertex, DETAIL: S.attribType.Global}


class Data:
    """One attribute's values: (elements, size) numbers, or a list of strings."""

    def __init__(self, kind, values, data_id=None):
        self.kind = kind
        if kind == "string":
            self.values = [str(v) for v in values]
        elif kind == "dict":
            self.values = [dict(v) for v in values]
        else:
            array = np.asarray(values, dtype=np.float32 if kind == "float" else np.int32)
            self.values = array.reshape(len(array), -1) if array.ndim != 2 else array
        self.id = next(_ids) if data_id is None else data_id

    @property
    def size(self):
        return 1 if self.kind in ("string", "dict") else self.values.shape[1]

    def take(self, index):
        if self.kind in ("string", "dict"):
            return Data(self.kind, [self.values[i] for i in index])
        return Data(self.kind, self.values[np.asarray(index, dtype=int)])

    def blank(self, count):
        if self.kind == "string":
            return [""] * count
        if self.kind == "dict":
            return [{}] * count
        return np.zeros((count, self.size), self.values.dtype)


class Geo:
    """The data itself. Stand-in code and test-given cooks use this; code under test sees
    ``Geometry``, which only answers what hou.Geometry answers."""

    def __init__(self):
        self.attribs = {c: {} for c in CLASSES}
        self.attribs[POINT]["P"] = Data("float", np.zeros((0, 3)))
        self.vertex_point = np.zeros(0, dtype=int)   # point number of each vertex
        self.prim_start = np.zeros(1, dtype=int)     # vertices of prim i: start[i]:start[i+1]
        self.groups = {POINT: {}, PRIM: {}}          # name -> (bool array, data id)
        self.topology_id = next(_ids)

    # -- sizes ----------------------------------------------------------------------------------
    @property
    def npoints(self):
        return len(self.attribs[POINT]["P"].values)

    @property
    def nprims(self):
        return len(self.prim_start) - 1

    @property
    def nvertices(self):
        return len(self.vertex_point)

    def count(self, cls):
        return {POINT: self.npoints, PRIM: self.nprims, VERTEX: self.nvertices, DETAIL: 1}[cls]

    # -- editing --------------------------------------------------------------------------------
    def copy(self):
        out = Geo()
        out.attribs = {c: dict(a) for c, a in self.attribs.items()}
        out.groups = {c: dict(g) for c, g in self.groups.items()}
        out.vertex_point, out.prim_start = self.vertex_point, self.prim_start
        out.topology_id = self.topology_id
        return out

    def set(self, cls, name, values, kind=None):
        """Put an attribute on. ``values`` is one per element, or one value for all of them."""
        count = self.count(cls)
        if kind is None:
            sample = np.asarray(values)
            kind = "string" if sample.dtype.kind in "US" else \
                "int" if sample.dtype.kind in "iub" else "float"
        if kind == "string":
            if isinstance(values, str):
                values = [values] * count
        else:
            array = np.asarray(values)
            old = self.attribs[cls].get(name)
            size = old.size if old is not None and old.kind == kind else None
            if array.ndim == 0:
                array = np.full((count, size or 1), array)
            elif array.ndim == 1 and (len(array) != count or (size or 1) == len(array) > 1):
                array = np.tile(array, (count, 1))
            elif array.ndim == 1:
                array = array.reshape(count, 1)
            values = array
        if len(values) != count:
            raise ValueError(f"{cls} {name}: {len(values)} values for {count} elements")
        self.attribs[cls][name] = Data(kind, values)

    def get(self, cls, name):
        """The values as a writable copy."""
        data = self.attribs[cls][name]
        return list(data.values) if data.kind in ("string", "dict") else data.values.copy()

    def has(self, cls, name):
        return name in self.attribs[cls]

    def remove(self, cls, name):
        self.attribs[cls].pop(name, None)

    def set_group(self, cls, name, members):
        mask = np.zeros(self.count(cls), dtype=bool)
        members = np.asarray(members)
        if members.dtype == bool:
            mask = members.copy()
        else:
            mask[members.astype(int)] = True
        self.groups[cls][name] = (mask, next(_ids))

    def set_topology(self, points, prims):
        """New points (N,3) and prims (lists of point numbers). Drops every other attribute."""
        self.attribs = {c: ({} if c != DETAIL else self.attribs[c]) for c in CLASSES}
        self.attribs[POINT]["P"] = Data("float", np.asarray(points, np.float32).reshape(-1, 3))
        sizes = [len(p) for p in prims]
        self.vertex_point = np.concatenate([np.asarray(p, int) for p in prims]) if prims \
            else np.zeros(0, int)
        self.prim_start = np.concatenate([[0], np.cumsum(sizes)]).astype(int)
        self.groups = {POINT: {}, PRIM: {}}
        self.topology_id = next(_ids)

    def prim_points(self, i):
        return self.vertex_point[self.prim_start[i]:self.prim_start[i + 1]]

    def rebuild(self, point_index, prim_index=None):
        """Keep or reorder elements (blast, sort). Attributes go with them, with new data ids."""
        point_index = np.asarray(point_index, int)
        lookup = {int(old): new for new, old in enumerate(point_index)}
        if prim_index is None:
            prim_index = [i for i in range(self.nprims)
                          if all(int(p) in lookup for p in self.prim_points(i))]
        verts, sizes, points_of = [], [], []
        for i in prim_index:
            span = range(self.prim_start[i], self.prim_start[i + 1])
            verts += list(span)
            sizes.append(len(span))
            points_of += [lookup[int(self.vertex_point[v])] for v in span]
        out = Geo()
        for cls, index in ((POINT, point_index), (PRIM, prim_index), (VERTEX, verts)):
            out.attribs[cls] = {n: d.take(index) for n, d in self.attribs[cls].items()}
        out.attribs[DETAIL] = dict(self.attribs[DETAIL])
        out.groups = {cls: {n: (m[np.asarray(index, int)], next(_ids))
                            for n, (m, _) in self.groups[cls].items()}
                      for cls, index in ((POINT, point_index), (PRIM, prim_index))}
        out.vertex_point = np.asarray(points_of, int)
        out.prim_start = np.concatenate([[0], np.cumsum(sizes)]).astype(int)
        return out

    @staticmethod
    def merge(geos):
        if not geos:
            return Geo()
        if len(geos) == 1:
            return geos[0].copy()
        out, shift = Geo(), 0
        for cls in CLASSES:
            names = {}
            for geo in geos:
                for name, data in geo.attribs[cls].items():
                    names.setdefault(name, data)
            merged = {}
            for name, like in names.items():
                if cls == DETAIL:
                    merged[name] = next(g.attribs[cls][name] for g in geos if name in g.attribs[cls])
                    continue
                parts = [g.attribs[cls][name].values if name in g.attribs[cls]
                         else like.blank(g.count(cls)) for g in geos]
                joined = sum((list(p) for p in parts), []) if like.kind in ("string", "dict") \
                    else np.concatenate(parts)
                merged[name] = Data(like.kind, joined)
            out.attribs[cls] = merged
        for cls in (POINT, PRIM):
            for name in {n for g in geos for n in g.groups[cls]}:
                mask = np.concatenate([g.groups[cls][name][0] if name in g.groups[cls]
                                       else np.zeros(g.count(cls), bool) for g in geos])
                out.groups[cls][name] = (mask, next(_ids))
        verts, starts = [], [0]
        for geo in geos:
            verts.append(geo.vertex_point + shift)
            starts += list(geo.prim_start[1:] + starts[-1])
            shift += geo.npoints
        out.vertex_point = np.concatenate(verts)
        out.prim_start = np.asarray(starts, int)
        return out

    def renumber(self):
        """New ids for everything, as a node that does not keep them would."""
        for cls in CLASSES:
            self.attribs[cls] = {n: Data(d.kind, d.values) for n, d in self.attribs[cls].items()}
        self.groups = {c: {n: (m, next(_ids)) for n, (m, _) in g.items()}
                       for c, g in self.groups.items()}
        self.topology_id = next(_ids)

    def keep_ids_of(self, other):
        """The hostile world: same id even where the values moved."""
        for cls in CLASSES:
            for name, data in list(self.attribs[cls].items()):
                if name in other.attribs[cls]:
                    self.attribs[cls][name] = Data(data.kind, data.values,
                                                   other.attribs[cls][name].id)


@S.hou_class("hou.AttribDataId")
class AttribDataId(S.Strict):
    """What dataId() hands out. Equal when it is the same data."""

    def __init__(self, number):
        self._number = number

    def isValid(self):
        return True

    def vexAttribDataId(self):
        return self._number

    def __eq__(self, other):
        return isinstance(other, AttribDataId) and other._number == self._number

    def __hash__(self):
        return hash(self._number)

    def __repr__(self):
        return f"<hou.AttribDataId {self._number}>"


# == what the code under test sees ================================================================
@S.hou_class("hou.Attrib")
class Attrib(S.Strict):
    def __init__(self, geometry, cls, name):
        self._g, self._cls, self._name = geometry, cls, name

    @property
    def _data(self):
        return self._g._geo.attribs[self._cls][self._name]

    def name(self):
        return self._name

    def size(self):
        return self._data.size

    def dataType(self):
        return _KIND_TYPE[self._data.kind]

    def type(self):
        return _CLASS_TYPE[self._cls]

    def dataId(self):
        return AttribDataId(self._data.id)

    def geometry(self):
        return self._g

    def isArrayType(self):
        return False

    def strings(self):
        return tuple(sorted(set(self._data.values))) if self._data.kind == "string" else ()


class _Element(S.Strict):
    def __init__(self, geometry, number):
        self._g, self._n = geometry, int(number)

    def number(self):
        return self._n

    def geometry(self):
        return self._g

    def attribValue(self, attrib):
        return self._g._value(self._cls, attrib, self._n)

    floatAttribValue = intAttribValue = stringAttribValue = attribValue

    def floatListAttribValue(self, attrib):
        value = self.attribValue(attrib)
        return value if isinstance(value, tuple) else (value,)

    intListAttribValue = floatListAttribValue

    def __eq__(self, other):
        return type(other) is type(self) and other._n == self._n and other._g is self._g

    def __hash__(self):
        return hash((self._cls, self._n))


@S.hou_class("hou.Point")
class Point(_Element):
    _cls = POINT
    number = _Element.number
    geometry = _Element.geometry
    attribValue = _Element.attribValue

    def position(self):
        return tuple(float(x) for x in self._g._geo.attribs[POINT]["P"].values[self._n])


@S.hou_class("hou.Prim")
class Prim(_Element):
    _cls = PRIM
    number = _Element.number
    geometry = _Element.geometry
    attribValue = _Element.attribValue

    def points(self):
        return tuple(Point(self._g, p) for p in self._g._geo.prim_points(self._n))

    def vertices(self):
        geo = self._g._geo
        return tuple(Vertex(self._g, v)
                     for v in range(geo.prim_start[self._n], geo.prim_start[self._n + 1]))

    def numVertices(self):
        return len(self._g._geo.prim_points(self._n))


@S.hou_class("hou.Vertex")
class Vertex(_Element):
    _cls = VERTEX
    geometry = _Element.geometry
    attribValue = _Element.attribValue

    def point(self):
        return Point(self._g, self._g._geo.vertex_point[self._n])

    def linearNumber(self):
        return self._n


class _Group(S.Strict):
    def __init__(self, geometry, name):
        self._g, self._name = geometry, name

    def name(self):
        return self._name

    def dataId(self):
        return AttribDataId(self._g._geo.groups[self._cls][self._name][1])

    def geometry(self):
        return self._g

    def _members(self):
        return np.flatnonzero(self._g._geo.groups[self._cls][self._name][0])


@S.hou_class("hou.PointGroup")
class PointGroup(_Group):
    _cls = POINT
    name, dataId, geometry = _Group.name, _Group.dataId, _Group.geometry

    def points(self):
        return tuple(Point(self._g, i) for i in self._members())

    def pointCount(self):
        return len(self._members())


@S.hou_class("hou.PrimGroup")
class PrimGroup(_Group):
    _cls = PRIM
    name, dataId, geometry = _Group.name, _Group.dataId, _Group.geometry

    def prims(self):
        return tuple(Prim(self._g, i) for i in self._members())

    def primCount(self):
        return len(self._members())


_INTRINSICS = ("pointcount", "primitivecount", "vertexcount")


@S.hou_class("hou.Geometry")
class Geometry(S.Strict):
    """A read-only look at cooked geometry, like the one node.geometry() hands out."""

    def __init__(self, geo, node=None):
        self._geo, self._node = geo, node

    # -- attributes -----------------------------------------------------------------------------
    def _find(self, cls, name):
        return Attrib(self, cls, name) if name in self._geo.attribs[cls] else None

    def findPointAttrib(self, name):
        return self._find(POINT, name)

    def findPrimAttrib(self, name):
        return self._find(PRIM, name)

    def findVertexAttrib(self, name):
        return self._find(VERTEX, name)

    def findGlobalAttrib(self, name):
        return self._find(DETAIL, name)

    def _all(self, cls):
        return tuple(Attrib(self, cls, n) for n in self._geo.attribs[cls])

    def pointAttribs(self):
        return self._all(POINT)

    def primAttribs(self):
        return self._all(PRIM)

    def vertexAttribs(self):
        return self._all(VERTEX)

    def globalAttribs(self):
        return self._all(DETAIL)

    # -- bulk values ----------------------------------------------------------------------------
    def _bulk(self, cls, name, kind):
        data = self._geo.attribs[cls].get(name)
        if data is None:
            raise S.OperationFailed(f"no {cls} attribute '{name}'")
        if data.kind != kind:
            raise S.OperationFailed(f"attribute '{name}' is not {kind}")
        return data.values

    def pointFloatAttribValues(self, name):
        return tuple(float(x) for x in self._bulk(POINT, name, "float").ravel())

    def primFloatAttribValues(self, name):
        return tuple(float(x) for x in self._bulk(PRIM, name, "float").ravel())

    def vertexFloatAttribValues(self, name):
        return tuple(float(x) for x in self._bulk(VERTEX, name, "float").ravel())

    def pointIntAttribValues(self, name):
        return tuple(int(x) for x in self._bulk(POINT, name, "int").ravel())

    def primIntAttribValues(self, name):
        return tuple(int(x) for x in self._bulk(PRIM, name, "int").ravel())

    def vertexIntAttribValues(self, name):
        return tuple(int(x) for x in self._bulk(VERTEX, name, "int").ravel())

    def _bytes(self, cls, name, kind, wanted):
        dtype = {S.numericData.Float32: np.float32, S.numericData.Float64: np.float64,
                 S.numericData.Int32: np.int32, S.numericData.Int64: np.int64}[wanted]
        return self._bulk(cls, name, kind).astype(dtype).tobytes()

    def pointFloatAttribValuesAsString(self, name, float_type=S.numericData.Float32):
        return self._bytes(POINT, name, "float", float_type)

    def primFloatAttribValuesAsString(self, name, float_type=S.numericData.Float32):
        return self._bytes(PRIM, name, "float", float_type)

    def vertexFloatAttribValuesAsString(self, name, float_type=S.numericData.Float32):
        return self._bytes(VERTEX, name, "float", float_type)

    def pointIntAttribValuesAsString(self, name, int_type=S.numericData.Int32):
        return self._bytes(POINT, name, "int", int_type)

    def primIntAttribValuesAsString(self, name, int_type=S.numericData.Int32):
        return self._bytes(PRIM, name, "int", int_type)

    def vertexIntAttribValuesAsString(self, name, int_type=S.numericData.Int32):
        return self._bytes(VERTEX, name, "int", int_type)

    def pointStringAttribValues(self, name):
        return tuple(self._bulk(POINT, name, "string"))

    def primStringAttribValues(self, name):
        return tuple(self._bulk(PRIM, name, "string"))

    def vertexStringAttribValues(self, name):
        return tuple(self._bulk(VERTEX, name, "string"))

    # -- single values --------------------------------------------------------------------------
    def _value(self, cls, attrib, number):
        name = attrib if isinstance(attrib, str) else attrib.name()
        data = self._geo.attribs[cls].get(name)
        if data is None:
            raise S.OperationFailed(f"no {cls} attribute '{name}'")
        value = data.values[number]
        if data.kind in ("string", "dict"):
            return value
        cast = float if data.kind == "float" else int
        return cast(value[0]) if data.size == 1 else tuple(cast(x) for x in value)

    def attribValue(self, attrib):
        return self._value(DETAIL, attrib, 0)

    floatAttribValue = intAttribValue = stringAttribValue = attribValue

    def floatListAttribValue(self, attrib):
        value = self.attribValue(attrib)
        return value if isinstance(value, tuple) else (value,)

    intListAttribValue = floatListAttribValue

    # -- elements, groups, intrinsics -----------------------------------------------------------
    def points(self):
        return tuple(Point(self, i) for i in range(self._geo.npoints))

    def prims(self):
        return tuple(Prim(self, i) for i in range(self._geo.nprims))

    def iterPoints(self):
        return (Point(self, i) for i in range(self._geo.npoints))

    def iterPrims(self):
        return (Prim(self, i) for i in range(self._geo.nprims))

    def point(self, number):
        return Point(self, number) if 0 <= number < self._geo.npoints else None

    def prim(self, number):
        return Prim(self, number) if 0 <= number < self._geo.nprims else None

    def pointGroups(self):
        return tuple(PointGroup(self, n) for n in self._geo.groups[POINT])

    def primGroups(self):
        return tuple(PrimGroup(self, n) for n in self._geo.groups[PRIM])

    def findPointGroup(self, name):
        return PointGroup(self, name) if name in self._geo.groups[POINT] else None

    def findPrimGroup(self, name):
        return PrimGroup(self, name) if name in self._geo.groups[PRIM] else None

    def intrinsicNames(self):
        return _INTRINSICS

    def intrinsicValue(self, name):
        if name not in _INTRINSICS:
            raise S.OperationFailed(f"no intrinsic '{name}'")
        return {"pointcount": self._geo.npoints, "primitivecount": self._geo.nprims,
                "vertexcount": self._geo.nvertices}[name]

    def topologyDataId(self):
        return AttribDataId(self._geo.topology_id)

    def countPrimType(self, prim_type):
        return self._geo.nprims if prim_type == "Poly" else 0

    def containsPrimType(self, prim_type):
        return False                       # the stand-in makes no packed or volume primitives

    def boundingBox(self):
        raise S.missing("hou.Geometry", "boundingBox")

    def sopNode(self):
        return self._node
