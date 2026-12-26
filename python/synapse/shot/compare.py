"""What changed between two looks (``mark.Look``), as ``report.Change`` lines.

One act of an artist is one line where the data allows it: a moved, hidden or new group is told once
and not for each thing in it, and a material given to a group once at the group. No line is dropped
to keep the list short, and none says which change matters.
"""
from __future__ import annotations

import math
from typing import Dict, List, NamedTuple, Tuple

from . import mark as M
from .compare_shaders import Materials
from .report import ADDED, BOUND_TO, GONE, MOVED, VALUE, Change
from .same import Scene, apart, place, shown, words

COUNTS = (M.OBJECT, M.LIGHT, M.FILTER, M.CAMERA, M.MATERIAL, M.RENDER, M.PASS)        # a new empty group is no change
STILL = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0]
LENS = ("focalLength", "horizontalAperture", "verticalAperture", "horizontalApertureOffset", "verticalApertureOffset")
# Settings that every kind of light has. The others go with the kind: a sphere has no width.
ANY_LIGHT = ("inputs:color", "inputs:intensity", "inputs:exposure", "inputs:diffuse", "inputs:specular", "inputs:normalize",
             "inputs:enableColorTemperature", "inputs:shaping", "inputs:shadow", "karma:", "primvars:")
LISTS = ("orderedVars", "products")         # what they list is on the stage, and told there


class Result(NamedTuple):
    changes: Tuple[Change, ...]
    finished: bool
    unread: Tuple[Tuple[str, str], ...]
    stopped: bool = False


def compare(before: M.Look, now: M.Look, scenes=("", ""), defaults=None, stopped=None) -> Result:
    """``finished`` only when everything was held against everything. ``scenes``: the two scene
    files' names. ``defaults(shader id, input)`` answers for an input that was never set.
    When ``now`` was cut short, nothing is called gone: it may just not have been read."""
    work = _Compare(before, now, Scene(*scenes), defaults, M.Clock(stopped))
    ended = work.run()
    lines = sorted(work.lines.values(), key=lambda c: (c.path, c.kind, c.setting))
    unread = tuple(dict.fromkeys((*before.unread, *now.unread, *work.unread)))
    return Result(tuple(lines), ended and before.finished and now.finished and not unread, unread, now.stopped or not ended)


class _Compare:
    def __init__(self, before, now, same, defaults, clock):
        self.old, self.new, self.same, self.clock = before.prims, now.prims, same, clock
        self.whole = now.finished and before.finished
        self.lines: Dict[tuple, Change] = {}
        self.materials = Materials(before.shaders, now.shaders, same, defaults)
        self.unread: List[Tuple[str, str]] = []
        self.bound: Dict[str, List[tuple]] = {}         # {where it was given: [(shape, before, now)]}

    def say(self, kind, path, setting="", before=None, after=None):
        self.lines.setdefault((kind, path, setting), Change(kind, path, setting, before, after))

    def run(self) -> bool:
        self._there(self.new, self.old, ADDED)
        if self.whole:
            self._there(self.old, self.new, GONE)
        ended = True
        for path, now in self.new.items():
            if self.clock.stop():
                ended = False
                self.unread.append((path, "comparing stopped before it"))
                break
            if path in self.old:
                self._one(path, self.old[path], now)
        self._given()
        return ended

    # -- there or gone -----------------------------------------------------------------

    def _there(self, have, had, kind):
        """The top of every branch that only ``have`` has, if there is something in it."""
        tops: Dict[str, bool] = {}
        under: Dict[str, str] = {}
        for path, entry in have.items():                # parents come first
            if path in had:
                continue
            over = path.rpartition("/")[0]
            top = under[path] = under.get(over, path)
            if entry["kind"] in COUNTS:
                tops[top] = True
            elif entry["kind"] == M.PART and top == path:
                whole = had.get(over, {}).get("material", "")
                self._bind(path, entry, *((whole, entry.get("material", "")) if kind == ADDED else (entry.get("material", ""), whole)))
        for top in tops:
            if had.get(top.rpartition("/")[0], {}).get("off"):
                continue                                # the group was switched off or on, which is told there
            what = have[top]["kind"]
            what = what if what in COUNTS else M.GROUP
            self.say(kind, top, "", *((None, what) if kind == ADDED else (what, None)))

    # -- one prim that is in both ------------------------------------------------------

    def _one(self, path, old, now):
        over = path.rpartition("/")[0]
        self._shown(path, old, now, self.old.get(over, {}), self.new.get(over, {}))
        if not place(old.get("place", STILL), now.get("place", STILL)):
            self.say(MOVED, path, *_moved(old.get("place", STILL), now.get("place", STILL)))
        if old.get("alone") != now.get("alone"):
            self.say(MOVED, path, "follows its group", not old.get("alone"), not now.get("alone"))
        other = old["type"] != now["type"]
        if other and (old["kind"] in COUNTS or now["kind"] in COUNTS):
            self.say(VALUE, path, "type", old["type"] or None, now["type"] or None)
        elif old["kind"] != now["kind"]:                # a mesh that was made a light
            self.say(VALUE, path, "type", old["kind"], now["kind"])
        self._settings(path, old, now, other)
        for name, text in now.get("links", {}).items():
            if old.get("links") and old["links"].get(name) != text:
                self.say(VALUE, path, name, old["links"].get(name), text)
        self._files(path, old, now)
        a, b = old.get("copies"), now.get("copies")
        if a and b and a != b:                          # [how many, the fingerprint of which]
            if a[0] != b[0]:
                self.say(VALUE, path, "copies", a[0], b[0])
            else:
                self.say(VALUE, path, "which copies")
        if "material" in old and "material" in now:
            self._bind(path, now if now["material"] else old, old["material"], now["material"])
        if "out" in old and "out" in now and not (old.get("off") or now.get("off")):
            try:
                lines = self.materials.lines(path, old["out"], now["out"])
            except RecursionError:                      # some 300 shaders in a row
                self.materials.forget()
                self.unread.append((path, "its shaders are nested too deep"))
                return
            for line in lines:
                self.say(*line)

    def _shown(self, path, old, now, old_over, now_over):
        """Told where it was switched, not for what is below."""
        was, does = bool(old.get("hidden")), bool(now.get("hidden"))
        if was != does and (bool(old_over.get("hidden")), bool(now_over.get("hidden"))) != (was, does):
            self.say(VALUE, path, "shown", not was, not does)
        was, does = old.get("purpose", "default"), now.get("purpose", "default")
        if was != does and (old_over.get("purpose", "default"), now_over.get("purpose", "default")) != (was, does):
            self.say(VALUE, path, "purpose", was, does)

    @staticmethod
    def _from_above(prims, path, name):
        """What Karma takes from a group where the object says nothing itself."""
        while name.startswith("primvars:karma:") and path.count("/") > 1:
            path = path.rpartition("/")[0]
            if path in prims and name in prims[path].get("set", {}):
                return prims[path]["set"][name]
        return None

    def _settings(self, path, old, now, other):
        a, b = old.get("set", {}), now.get("set", {})
        changed = []
        for name in {**a, **b}:
            if other and not (name in a and name in b) and not name.startswith(ANY_LIGHT):
                continue
            one = a.get(name) or self._from_above(self.old, path, name)
            two = b.get(name) or self._from_above(self.new, path, name)
            # A setting at its default isn't kept, but the side that does differ knows the default.
            before = one[0] if one else two[1] if len(two) > 1 else None
            after = two[0] if two else one[1] if len(one) > 1 else None
            if not self.same.value(before, after):
                changed.append((name, before, after))
        a, b = old.get("targets", {}), now.get("targets", {})
        for name in {**a, **b}:
            one, two = a.get(name, []), b.get(name, [])
            differ = set(one) ^ set(two)
            if name in LISTS:
                differ = {p for p in differ if p in self.old and p in self.new}
            if differ:
                changed.append((name, {"wires": one} if one else None, {"wires": two} if two else None))
        names = [words(name) for name, _, _ in changed]
        for (name, before, after), say in zip(changed, names):
            if name in LENS:
                before, after = _lens(before, old), _lens(after, now)
            self.say(VALUE, path, say if names.count(say) == 1 else name, shown(before), shown(after))

    def _files(self, path, old, now):
        a, b = old.get("files"), now.get("files")
        # With no file on one side its content was written into the scene, or it came or went, and
        # then what was in it is told as new or gone.
        if a and b and not self.same.value(a, b):
            left = [f for f in a if not any(self.same.file(f, g) for g in b)]
            came = [g for g in b if not any(self.same.file(f, g) for f in a)]
            left, came = (left, came) if left or came else (a, b)       # the same files in another order
            self.say(VALUE, path, "asset file", *(", ".join(f["file"] for f in side) or None for side in (left, came)))
        a, b = old.get("variants", {}), now.get("variants", {})
        for name in a:
            if name in b and a[name] != b[name]:
                self.say(VALUE, path, "variant " + name, a[name] or None, b[name] or None)

    # -- materials ---------------------------------------------------------------------

    def _bind(self, path, entry, before, after):
        if before != after:
            self.bound.setdefault(entry.get("by", path), []).append((path, before, after))

    def _given(self):
        for site, shapes in self.bound.items():
            pairs = {(before, after) for _, before, after in shapes}
            if len(pairs) == 1 and (site in self.old or site in self.new):
                shapes = [(site, *next(iter(pairs)))]
            for path, before, after in shapes:
                self.say(BOUND_TO, path, "", before or None, after or None)


def _lens(value, entry):
    return value * entry.get("mm", 1.0) if isinstance(value, (int, float)) else value


def _moved(old, now):
    """(setting, before, after): only the parts that differ, as an artist types them."""
    a, b = _parts(old), _parts(now)
    if a is None or b is None:
        return "transform", tuple(shown(old)), tuple(shown(now))
    size = max(1e-6, *(abs(v) for v in (*a["position"], *b["position"])))
    far = {"position": apart(size), "rotation": 1e-3, "scale": 1e-5}
    parts = [p for p in a if any(abs(x - y) > far[p] for x, y in zip(a[p], b[p]))]
    if not parts:
        return "transform", tuple(shown(old)), tuple(shown(now))
    was, does = [shown(a[p]) for p in parts], [shown(b[p]) for p in parts]
    for n, part in enumerate(parts):
        if was[n] == does[n]:                           # a small move far out: six figures don't show it
            was[n], does[n] = (tuple(float("%.10g" % v) for v in side[part]) for side in (a, b))
    if len(parts) == 1:
        return parts[0], was[0], does[0]
    return ", ".join(parts), tuple(was), tuple(does)


def _parts(m):
    """Position, rotation in degrees (x first, as Houdini has it by default) and scale of a matrix
    whose rows are the axes. None when it is sheared, flat or mirrored: those have no such parts."""
    rows = [m[0:3], m[4:7], m[8:11]]
    scale = [math.sqrt(sum(v * v for v in row)) for row in rows]
    if min(scale) < 1e-9:
        return None
    x, y, z = ([v / s for v in row] for row, s in zip(rows, scale))
    if any(abs(sum(p * q for p, q in zip(u, v))) > 1e-4 for u, v in ((x, y), (y, z), (x, z))):
        return None
    if sum(c * w for c, w in zip((x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0]), z)) < 0:
        return None
    flat = math.hypot(x[0], x[1])
    if flat > 1e-6:
        turn = (math.atan2(y[2], z[2]), math.atan2(-x[2], flat), math.atan2(x[1], x[0]))
    else:
        turn = (math.atan2(-z[1], y[1]), math.atan2(-x[2], flat), 0.0)
    return {"position": tuple(m[12:15]), "rotation": tuple(round(math.degrees(t), 4) + 0.0 for t in turn), "scale": tuple(scale)}
