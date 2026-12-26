"""The numbers behind a SOP trace: one attribute or group on one node's output, copied out.

A value is read here, compared here and put into words here. Nothing is decided here about which
node did what; ``trace_sop`` does that.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .walk import Meter, ask, cooked

_log = logging.getLogger(__name__)
CLASSES = ("vertex", "point", "prim", "detail")     # the order Houdini lets one win over another
WORD = {"vertex": "vertices", "point": "points", "prim": "primitives", "detail": "the detail",
        "edge": "edges"}
_FIND = {"point": "findPointAttrib", "prim": "findPrimAttrib", "vertex": "findVertexAttrib",
         "detail": "findGlobalAttrib"}
_GROUPS = {"point": ("findPointGroup", "points", "pointCount"),
           "prim": ("findPrimGroup", "prims", "primCount"),
           "edge": ("findEdgeGroup", "edges", "edgeCount"),
           "vertex": ("findVertexGroup", "vertices", "vertexCount")}
# Names Houdini gives primitives that hold other geometry (groupcreate's own type menu).
_PACKED = ("PackedGeometry", "PackedFragment", "PackedDisk", "PackedDiskSequence", "PackedAgent",
           "PackedUSD", "AlembicRef")


@dataclass(frozen=True)
class Want:
    """What is being followed. ``cls`` is "" until it is known which kind of element holds it."""
    name: str
    cls: str = ""
    group: bool = False

    def __str__(self) -> str:
        if self.group:
            kind = {"prim": "primitive "}.get(self.cls, self.cls + " " if self.cls else "")
            return f"the {kind}group {self.name}"
        return f"{self.name} on {WORD[self.cls]}" if self.cls else self.name


@dataclass
class Values:
    """One attribute's values, a row for each element, or a group's members as true and false."""
    rows: Any                           # numpy (elements, size), or a list for text
    data_id: Any = None

    @property
    def text(self) -> bool:
        return isinstance(self.rows, list)

    def __len__(self) -> int:
        return len(self.rows)


@dataclass
class Out:
    """What one node gives, as far as it was read."""
    node: Any
    output: int
    state: str = "read"                 # "read", "uncooked" or "failed"
    why: str = ""
    totals: Tuple[int, int, int] = (0, 0, 0)            # points, primitives, vertices
    has: Dict[str, Any] = field(default_factory=dict)   # class -> hou attribute or group
    values: Optional[Values] = None     # for the class that was asked for, None when it lacks it
    packed: Optional[bool] = False
    geo: Any = None

    @property
    def read(self) -> bool:
        return self.state == "read"

    @property
    def carries(self) -> bool:
        return self.values is not None and len(self.values) > 0

    def elements(self, cls: str) -> int:
        return {"point": self.totals[0], "prim": self.totals[1], "vertex": self.totals[2]}.get(cls, 1)


# From this many numbers on, an attribute with the same data id as one already read is compared with it on
# SAMPLE elements spread over it, not on every one, and the answer says so. An equal id alone shows nothing:
# a node may change values in place. Off for a question as soon as one id is seen on two values.
SAMPLE_FROM = 2_000_000
SAMPLE = 2_000


# A group's members come from Houdini one object each and in one go, with no look at the clock between.
MOST_MEMBERS = 1_000_000


class Unreadable(Exception):
    """The values are there but of a kind that isn't compared, as a dictionary attribute."""


class Reader:
    """Reads nodes for one question, each once."""

    def __init__(self, meter: Meter, hou: Any, cook: bool = False):
        self.meter, self.hou, self.cook = meter, hou, cook
        self._outs: Dict[tuple, Out] = {}
        self._counts: Dict[str, Tuple[Any, int]] = {}
        self._by_id: Dict[tuple, Values] = {}
        self.ids_hold = True            # no data id has been seen on two different values
        self.sampled: Dict[str, Tuple[str, int, int]] = {}  # node -> (attribute, elements compared, elements there)

    # -- getting at it -----------------------------------------------------------------------
    def out(self, node: Any, output: int, want: Want) -> Out:
        key = (node.path(), output, want)
        if key not in self._outs:
            self.meter.look(node)
            self._outs[key] = self._read(node, output, want)
        return self._outs[key]

    def _read(self, node: Any, output: int, want: Want) -> Out:
        out = Out(node, output)
        if not self.cook and not cooked(node):
            out.state, out.why = "uncooked", "Houdini would have to cook it first"
            return out
        self._counts.setdefault(node.path(), (node, ask(node, "cookCount", 0) or 0))
        try:
            geo = node.geometry(output) if output else node.geometry()
        except Exception as error:  # noqa: BLE001 -- hou.OperationFailed and its kin
            _log.debug("trace: %s gave no geometry", node.path(), exc_info=True)
            out.state, out.why = "failed", f"it has an error: {_first_line(error)}"
            return out
        if geo is None:
            out.state, out.why = "failed", "it gives no geometry, which is what a node with an error does"
            return out
        out.geo = geo
        out.totals = tuple(int(ask(geo, "intrinsicValue", 0, n) or 0)
                           for n in ("pointcount", "primitivecount", "vertexcount"))
        out.packed = _holds_packed(geo) if out.totals[1] else False
        out.has = _classes(geo, want)
        if want.cls in out.has:
            try:
                out.values = self.load(out, want)
            except Unreadable as why:
                out.state, out.why = "failed", str(why)
        return out

    def recooked(self) -> List[str]:
        """Nodes Houdini worked out again while they were read, though it had called them current."""
        return sorted(path for path, (node, before) in self._counts.items()
                      if (ask(node, "cookCount", 0) or 0) > before)

    # -- values ------------------------------------------------------------------------------
    def load(self, out: Out, want: Want) -> Values:
        found, count = out.has[want.cls], out.elements(want.cls)
        data_id = _id(ask(found, "dataId"))
        if want.group:
            return self._members(out, want, found, data_id)
        size = int(ask(found, "size", 1) or 1)
        known = self._by_id.get((want, count, size, data_id)) if data_id is not None else None
        if known is not None and self.ids_hold and count * size >= SAMPLE_FROM and self._sample(out, want, known):
            return known
        self.meter.values(count * size)
        kind = _enum(ask(found, "dataType"))
        if ask(found, "isArrayType", False):
            raise Unreadable(f"{want.name} holds a list on every element, which is not compared yet")
        if kind not in ("Float", "Int", "String"):
            raise Unreadable(f"{want.name} holds dictionaries, which are not compared yet")
        if want.cls == "detail":
            value = out.geo.attribValue(want.name)
            row = value if isinstance(value, (tuple, list)) else (value,)
            return Values([tuple(row)] if kind == "String" else np.asarray([row]), data_id)
        got = Values(self._bulk(out.geo, want, kind, count, size), data_id)
        if known is not None and not same(got, known):
            self.ids_hold = False
        elif data_id is not None:
            self._by_id[(want, count, size, data_id)] = got
        return got

    def _sample(self, out: Out, want: Want, known: Values) -> bool:
        """Whether elements spread over the whole attribute have the values already read. False also when they
        can't be had one by one, and then every value is read."""
        one, count = {"point": "point", "prim": "prim"}.get(want.cls), len(known)
        if one is None or known.text:
            return False
        picked = np.unique(np.linspace(0, count - 1, min(SAMPLE, count)).astype(np.int64))
        self.meter.values(len(picked) * known.rows.shape[1])
        rows = []
        for i in self.meter.each(picked.tolist()):
            value = ask(ask(out.geo, one, None, i), "attribValue", None, want.name)
            if value is None:
                return False
            rows.append(value if isinstance(value, (tuple, list)) else (value,))
        if not equal_rows(np.asarray(rows).astype(known.rows.dtype), known.rows[picked]).all():
            return False
        self.sampled[out.node.path()] = (want.name, len(picked), count)
        return True

    def _bulk(self, geo: Any, want: Want, kind: str, count: int, size: int) -> Any:
        stem = f"{want.cls}{kind}AttribValues"
        if kind == "String":
            flat = list(getattr(geo, stem)(want.name))
            return flat if size == 1 else [tuple(flat[i * size:(i + 1) * size]) for i in range(count)]
        if kind == "Float":
            raw = ask(geo, stem + "AsString", None, want.name)
            if raw is not None and len(raw) == count * size * 4:
                return np.frombuffer(raw, np.float32).reshape(count, size)
        flat = getattr(geo, stem)(want.name)
        return np.asarray(flat, np.float64 if kind == "Float" else np.int64).reshape(count, size)

    def _members(self, out: Out, want: Want, group: Any, data_id: Any) -> Values:
        _find, listing, count_name = _GROUPS[want.cls]
        total, held = out.elements(want.cls), int(ask(group, count_name, 0) or 0)
        if held > MOST_MEMBERS:
            raise Unreadable(f"the group {want.name} has {held:,} members, too many to compare")
        each = self.meter.each
        if want.cls == "edge":
            self.meter.values(2 * held)
            edges = sorted(tuple(sorted(p.number() for p in e.points())) for e in each(group.edges(), 5000))
            return Values([" ".join(map(str, e)) for e in edges] or ["none"], data_id)
        self.meter.values(total)
        rows = np.zeros((total, 1), bool)
        if want.cls == "vertex":
            index = [v.linearNumber() for v in each(group.vertices(), 5000)]
        else:
            index = [e.number() for e in each(getattr(group, listing)(), 5000)]
        rows[index] = True
        return Values(rows, data_id)

    def positions(self, out: Out) -> Optional[np.ndarray]:
        """Where the points are, to see whether two nodes number the same points the same way."""
        points = Want("P", "point")
        got = self.out(out.node, out.output, points)
        return got.values.rows if got.carries and not got.values.text else None


def _first_line(error: Any) -> str:
    text = ask(error, "instanceMessage") or str(error) or type(error).__name__
    return str(text).strip().splitlines()[0][:160]


def _enum(value: Any) -> str:
    """"Float" for hou.attribData.Float."""
    name = getattr(value, "name", None)
    return str(name() if callable(name) else value).rsplit(".", 1)[-1]


def _id(data_id: Any) -> Any:
    """A data id in a form that can be compared, None when Houdini has none for it."""
    if data_id is None or ask(data_id, "isValid", True) is False:
        return None
    number = ask(data_id, "vexAttribDataId")
    return data_id if number is None else number


def _classes(geo: Any, want: Want) -> Dict[str, Any]:
    """The kinds of element that have it, all of them, whatever kind was asked for."""
    if want.group:
        pairs = [(cls, ask(geo, names[0], None, want.name)) for cls, names in _GROUPS.items()]
    else:
        pairs = [(cls, ask(geo, _FIND[cls], None, want.name)) for cls in CLASSES]
    return {cls: found for cls, found in pairs if found is not None}


def _holds_packed(geo: Any) -> Optional[bool]:
    """Whether some primitives hold other geometry, whose attributes don't show from outside.
    None when Houdini wouldn't say."""
    if not callable(getattr(geo, "containsPrimType", None)):
        return False
    answers = [ask(geo, "containsPrimType", None, name) for name in _PACKED]
    if any(answers):
        return True
    return None if all(a is None for a in answers) else False


# ------------------------------------------------------------------ comparing


def equal_rows(a: Any, b: Any) -> np.ndarray:
    """For each element, whether it has the same value on both sides."""
    if isinstance(a, list) or isinstance(b, list):
        return np.fromiter((x == y for x, y in zip(a, b)), bool, min(len(a), len(b)))
    hits = a == b
    if a.dtype.kind == "f" and b.dtype.kind == "f":
        hits = hits | (np.isnan(a) & np.isnan(b))
    return hits.all(axis=1)


def same(a: Values, b: Values) -> bool:
    if a.rows is b.rows:
        return True
    if a.text != b.text or len(a) != len(b):
        return False
    if not a.text and a.rows.shape != b.rows.shape:
        return False
    return bool(equal_rows(a.rows, b.rows).all())


def same_kind(a: Values, b: Values) -> bool:
    """Whether equal numbers are also stored alike: 3 and 3.0 are not."""
    return a.text or a.rows.dtype.kind == b.rows.dtype.kind


def constant(values: Values) -> bool:
    if values.text:
        return len(set(values.rows)) <= 1
    return bool(len(values)) and bool(equal_rows(values.rows, values.rows[:1]).all())


def _sorted(rows: Any) -> Any:
    if isinstance(rows, list):
        return sorted(rows, key=str)
    return rows[np.lexsort(rows.T[::-1])]


def reordered(a: Values, b: Values) -> bool:
    """The very same values, handed out in another order."""
    if a.text != b.text or len(a) != len(b) or same(a, b):
        return False
    if a.text:
        return _sorted(a.rows) == _sorted(b.rows)
    return a.rows.shape == b.rows.shape and \
        bool(equal_rows(_sorted(a.rows), _sorted(b.rows)).all())


def distinct(values: Values) -> set:
    if values.text:
        return set(values.rows)
    rows = np.unique(np.ascontiguousarray(values.rows), axis=0)
    return {row.tobytes() for row in rows}


# ------------------------------------------------------------------ in words


def number(x: Any) -> str:
    x = float(x)
    if x != x:
        return "not a number"
    text = f"{x:.4g}"
    return "0" if text == "-0" else text


def _axis_names(want: Want, size: int) -> str:
    if want.name.lower() in ("cd", "color", "displaycolor", "diffuse", "tint") and size in (3, 4):
        return "rgba"
    return "xyzw" if size <= 4 else ""


def show(values: Optional[Values], want: Want) -> str:
    """A value in a few words: the constant, the range, or the few names there are."""
    if values is None or not len(values):
        return ""
    rows = values.rows
    if want.group:
        if values.text:
            count = 0 if rows == ["none"] else len(rows)
            return f"{count:,} edges"
        return f"{int(rows.sum()):,} of {len(rows):,} {WORD[want.cls]}"
    if values.text:
        names = sorted({str(r) if isinstance(r, str) else ", ".join(map(str, r)) for r in rows})
        shown = ", ".join(f'"{n}"' for n in names[:3])
        return shown + (f" and {len(names) - 3:,} more" if len(names) > 3 else "")
    if rows.dtype.kind == "f" and np.isnan(rows).any():
        return "some values are not numbers"
    low, high = rows.min(axis=0), rows.max(axis=0)
    if rows.shape[1] == 1:
        return number(low[0]) if low[0] == high[0] else f"{number(low[0])} to {number(high[0])}"
    if (low == high).all():
        return ", ".join(number(x) for x in low[:4]) + (" ..." if len(low) > 4 else "")
    axes = _axis_names(want, rows.shape[1])
    if not axes:
        return f"{number(low.min())} to {number(high.max())}"
    return ", ".join(f"{axes[i]} {number(a)}" + ("" if a == b else f" to {number(b)}")
                     for i, (a, b) in enumerate(zip(low, high)))
