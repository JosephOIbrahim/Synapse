"""What the USD stage says about a change: is the value the changed node wrote the one that is seen?

Everything is read from stages Houdini already has, and copied out before the next stage is asked
for, because asking one LOP for its stage can move another one's stage underneath.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core import lens
from . import walk
from .measured import READ
from .walk import ask
from .why_checks import Lead, Reasons, found, lead, not_checked, ruled_out
from .why_ways import BLOCKED, OPEN, UNSURE, Ways

_log = logging.getLogger(__name__)
_PRIMS = 40                         # primitives of one node looked at
_EVERY = 20_000                     # primitives of a stage looked through for a material or a pattern

# value: (the switch that must be on, what to call it, what it is when nobody sets it). UsdLux names.
_NEEDS = {
    "inputs:colorTemperature": ("inputs:enableColorTemperature", "Enable Color Temperature", False),
    "inputs:shadow:color": ("inputs:shadow:enable", "Enable Shadows", True),
    "inputs:shadow:distance": ("inputs:shadow:enable", "Enable Shadows", True),
    "inputs:shadow:falloff": ("inputs:shadow:enable", "Enable Shadows", True),
}
# a light's output is a product: one factor at zero hides the others
_FACTORS = ("inputs:intensity", "inputs:exposure", "inputs:color", "inputs:colorTemperature")


def _plain(value: Any) -> Any:
    """A copy that doesn't belong to the stage: numbers, text, tuples."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    try:
        return tuple(_plain(v) for v in value)
    except TypeError:
        return str(value)


class Millimetres(float):
    """A camera's lens value as its setting shows it. ``stored`` is USD's own number, 0.85 for 85 mm in a scene in metres."""
    stored: float = 0.0


def _in_mm(prim: Any, name: str, value: Any, time: Any) -> Any:
    found = lens.millimetres(prim, name, value, time)
    if found is None:
        return value
    out = Millimetres(found)
    out.stored = value
    return out


def show(value: Any) -> str:
    if isinstance(value, Millimetres):
        return f"{float(value):.4g} mm"
    if isinstance(value, float):
        return f"{value:.4g}"
    if isinstance(value, tuple):
        return "(" + ", ".join(show(v) for v in value[:4]) + (", ..." if len(value) > 4 else "") + ")"
    return str(value)


@dataclass
class Prim:
    """One primitive as one node leaves it."""
    exists: bool = False
    active: bool = True
    visible: bool = True
    defined: bool = True
    off_at: str = ""                                # the inactive primitive above it
    kind: str = ""
    values: Dict[str, Any] = field(default_factory=dict)
    files: Dict[str, str] = field(default_factory=dict)    # attribute -> file of its winning opinion


def _stage(node: Any) -> Any:
    return ask(node, "stage")


def read_prim(stage: Any, path: str, frame: Any, only: Optional[Sequence[str]] = None) -> Prim:
    from pxr import Usd, UsdGeom  # noqa: PLC0415 -- Houdini's own

    time = Usd.TimeCode(float(frame)) if frame is not None else Usd.TimeCode.Default()
    prim = stage.GetPrimAtPath(path)
    if not prim:
        above = path
        while above.count("/") > 1:
            above = above.rsplit("/", 1)[0]
            parent = stage.GetPrimAtPath(above)
            if parent:
                return Prim(active=bool(parent.IsActive()), off_at="" if parent.IsActive() else above)
        return Prim()
    out = Prim(True, bool(prim.IsActive()), defined=bool(prim.IsDefined()), kind=str(prim.GetTypeName()))
    if not out.active:
        out.off_at = path
    image = UsdGeom.Imageable(prim)
    out.visible = not image or image.ComputeVisibility(time) != UsdGeom.Tokens.invisible
    for attr in prim.GetAttributes():
        name = attr.GetName()
        if only is not None and name not in only:
            continue
        if not attr.HasAuthoredValue() and only is None:
            continue
        out.values[name] = _in_mm(prim, name, _plain(attr.Get(time)), time)
        stack = attr.GetPropertyStack(time)
        layer = stack[0].layer if stack else None
        out.files[name] = str(layer.realPath) if layer is not None and layer.realPath else ""
    return out


def attribute_of(parm: Any, names: Sequence[str]) -> str:
    """The USD attribute a Solaris parameter writes, among ``names``: xn__inputsexposure_vya is
    inputs:exposure, focalLength is itself. "" when it isn't clear."""
    template = str(ask(ask(parm, "parmTemplate"), "name", "") or parm.name())
    coded = re.match(r"xn__(\w+?)_[a-z0-9]+$", template)
    stem = coded.group(1) if coded else template
    hits = [n for n in names if (n.replace(":", "") if coded else n) == stem]
    return hits[0] if len(hits) == 1 else ""


# ------------------------------------------------------------------ patterns


def _words(text: str) -> Optional[List[str]]:
    """The pattern as plain paths and wildcards, or None when it uses more than that, as a collection."""
    words = text.replace(",", " ").split()
    return words if words and all(re.fullmatch(r"[\w/*?]+", w) for w in words) else None


def picks_nothing(stage: Any, text: str, meter: walk.Meter) -> Optional[bool]:
    """Whether a primitive pattern picks nothing. Wildcards are read as widely as possible, so
    True is certain and False means "something could match"."""
    from pxr import Usd  # noqa: PLC0415

    words = _words(text)
    if words is None:
        return None
    plain = [w for w in words if w.startswith("/") and not re.search(r"[*?]|//", w)]
    if any(stage.GetPrimAtPath(w.rstrip("/") or "/") for w in plain):
        return False
    rest = [w for w in words if w not in plain]
    if not rest:
        return True
    wide = [re.compile(("" if w.startswith("/") else r"(?:.*/)?") + re.escape(w).replace(r"\*", ".*")
                       .replace(r"\?", ".").replace("//", "/(?:.*/)?") + r"(?:/.*)?$") for w in rest]
    for i, prim in enumerate(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies(Usd.PrimAllPrimsPredicate))):
        if i > _EVERY:
            return None
        if not i % 200:
            meter.tick()
        path = str(prim.GetPath())
        if any(r.match(path) for r in wide):
            return False
    return True


def check_pattern(node: Any, meter: walk.Meter, reasons: Reasons) -> None:
    path = node.path()
    names = ["primpattern"] + [f"primpattern{i}" for i in range(1, 33)]
    parms = [p for p in (node.parm(n) for n in names) if p is not None and not walk.greyed(p, meter.refreshed)]
    creates = node.parm("createprims")
    if creates is not None and str(ask(creates, "evalAsString")) == "on":
        parms = []
    gates = [(p, node.parm(p.name().replace("primpattern", "enable")) if p.name() != "primpattern" else None) for p in parms]
    open_ = next((q for q in ([creates] if parms else []) + [q for pair in gates for q in pair]
                  if q is not None and not walk.readable(q)), None)
    if open_ is not None:
        reasons.add(not_checked("pattern", f"An expression gives {open_.path()}, and it was not worked out because that "
                                "could cook.", open_.path(), "Cook the node, then ask again."))
        return
    parms = [p for p, gate in gates if ask(gate, "eval", 1)]
    texts = [(p, str(ask(p, "evalAsString", "") or "").strip()) for p in parms]
    texts = [(p, t) for p, t in texts if t]
    if not texts:
        reasons.default("pattern", ruled_out("pattern", f"{path} doesn't pick primitives by a pattern."))
        return
    feeds = [f for f in walk.inputs(node) if f.index == 0 and f.node is not None]
    # Below a Material Library, which is never "ready", the node's own result shows what came in.
    ready = next((n for n in (feeds[0].node, node) if walk.cooked(n)), None) if feeds else None
    stage = _stage(ready) if ready is not None else None
    if stage is None:
        reasons.add(not_checked("pattern", f"What comes into {path} is not up to date.", path))
        return
    states = [picks_nothing(stage, t, meter) for _p, t in texts]
    first, text = texts[0]
    if all(states):
        reasons.add(found("pattern", f"The pattern \"{text}\" on {path} matches no primitive, so the node works on "
                          "nothing.", first.path(), "Tried against every primitive that comes in.",
                          f"Correct {first.path()}.", ground=READ))
    elif None in states and False not in states:
        reasons.add(not_checked("pattern", f"The pattern \"{text}\" on {path} is more than paths and wildcards.",
                                first.path()))
    else:
        reasons.add(ruled_out("pattern", f"The pattern on {path} can match something.", first.path(),
                              "Tried against the primitives that come in."))


# ------------------------------------------------------------------ who wrote the value that is seen


class Stages:
    """The LOPs between a change and the output, read one at a time."""

    def __init__(self, nodes: Dict[str, Any], ways: Ways, meter: walk.Meter, frame: Any):
        self.nodes, self.ways, self.meter, self.frame = nodes, ways, meter, frame
        self._read: Dict[Tuple[str, str, str], Any] = {}

    def at(self, path: str, prim: str, attr: str) -> Optional[Prim]:
        key = (path, prim, attr)
        if key not in self._read:
            stage = self.stage(path)
            self.meter.tick()
            self._read[key] = None if stage is None else read_prim(stage, prim, self.frame, (attr,) if attr else ())
        return self._read[key]

    def bound(self, path: str, prim: str) -> Optional[str]:
        """The material a primitive wears as one node leaves it, "" for none. None when it can't be read."""
        key = (path, prim, "#material")
        if key not in self._read:
            stage = self.stage(path)
            self.meter.tick()
            self._read[key] = None if stage is None else _worn(stage.GetPrimAtPath(prim))
        return self._read[key]

    def stage(self, path: str) -> Any:
        node = self.nodes.get(path)
        return _stage(node) if node is not None and walk.category(node) == "Lop" and walk.cooked(node) else None

    def between(self, start: str, output: str) -> List[str]:
        """The LOPs from ``start`` down to ``output``, both included."""
        on = self.ways.down_from([start], (OPEN, UNSURE)) & self.ways.up_from(output, (OPEN, UNSURE))
        return sorted(p for p in on if p in self.nodes and walk.category(self.nodes[p]) == "Lop")

    def author(self, output: str, prim: str, attr: str, test) -> Tuple[Any, bool]:
        return self.trace(output, lambda up: self.at(up, prim, attr), test)

    def trace(self, output: str, read, test) -> Tuple[Any, bool]:
        """(the node where what ``test`` says of what ``read`` gives first came to be, True), going up
        from the output. (the last one reached, False) when the way up could not be read further."""
        here = output
        for _ in range(500):
            above, unread, todo, seen = [], False, list(self._above(here)), set()
            while todo:
                up = todo.pop(0)
                if up in seen:
                    continue
                seen.add(up)
                state = read(up)
                if state is not None:
                    above.append((up, state))
                elif walk.category(self.nodes[up]) == "Lop":
                    unread = True               # a Material Library is never "ready": look past it
                    todo += self._above(up)
            keep = next((up for up, state in above if test(state)), None)
            if keep is None:
                return self.nodes.get(here), not unread
            here = keep
        return self.nodes.get(here), False

    def _above(self, path: str) -> list:
        return [h.up for h in self.ways.into.get(path, ()) if h.state != BLOCKED and h.up in self.nodes]


def _typed(node: Any, attr: str, value: Any) -> Any:
    """The setting on ``node`` that holds ``value`` for ``attr`` and owes it to nothing upstream: a typed
    number, keys, or an expression of the frame alone. Else None."""
    group = [p for p in ask(node, "parms", ()) or () if "_control_" not in p.name() and attribute_of(p, (attr,))]
    if not group or not all(walk.works_alone(p, follow=False) for p in group):
        return None
    held = tuple(ask(p, "eval") for p in group)
    # A camera node holds millimetres, a node that edits any USD value holds USD's own number.
    either = (value, value.stored) if isinstance(value, Millimetres) else (value,)
    return group[0] if any(_holds(held, one) for one in either) else None


def _holds(held: tuple, value: Any) -> bool:
    wanted = value if isinstance(value, tuple) else (value,)
    try:
        return len(held) == len(wanted) and all(abs(float(a) - float(b)) < 1e-5 * max(1.0, abs(float(b)))
                                                for a, b in zip(held, wanted))
    except (TypeError, ValueError):
        return held == wanted


@dataclass
class Wrote:
    """What the changed node left on one primitive: only what differs from its input."""
    prim: str
    values: Dict[str, Any]


def written(node: Any, parm: Any, frame: Any, meter: walk.Meter) -> Tuple[List[Wrote], str]:
    """(what the node wrote, "") or ([], why it can't be told). With a setting, only its attribute."""
    if not walk.cooked(node):
        return [], f"{node.path()} is not up to date, so Houdini would have to cook."
    prims = [str(p) for p in ask(node, "lastModifiedPrims", ()) or ()]
    if not prims:
        prims = [p for p in [str(ask(node.parm("primpath"), "evalAsString", "") or "")] if p.startswith("/")]
    stage = _stage(node)
    if stage is None or not prims:
        return [], f"which primitives {node.path()} writes could not be read."
    mine = {}
    for prim in prims[:_PRIMS]:
        meter.tick()
        mine[prim] = read_prim(stage, prim, frame)
    feeds = [f for f in walk.inputs(node) if f.index == 0 and f.node is not None]
    before: Dict[str, Prim] = {}
    if feeds and walk.cooked(feeds[0].node):
        above = _stage(feeds[0].node)
        if above is not None:
            before = {p: read_prim(above, p, frame) for p in mine}
    if feeds and not before and parm is None:
        return [], f"what comes into {node.path()} is not up to date, so what it adds can't be told."
    out = []
    for path, state in mine.items():
        values = state.values
        if parm is not None:
            attr = attribute_of(parm, list(values))
            same = attr and before.get(path, Prim()).values.get(attr, _NOTHING) == values[attr]
            if same and _typed(node, attr, values[attr]) is None:
                attr = ""                           # it was there before, and isn't this setting's value
            values = {attr: values[attr]} if attr else {}
        else:
            old = before.get(path, Prim()).values
            values = {k: v for k, v in values.items() if old.get(k, _NOTHING) != v}
        if values or (parm is None and not before.get(path, Prim()).exists and state.kind):
            out.append(Wrote(path, values))
    if not out:
        return [], (f"which USD value {parm.path()} writes could not be told." if parm is not None
                    else f"what {node.path()} writes could not be told apart from its input.")
    return out, ""


_NOTHING = object()


def check_values(node: Any, parm: Any, output: Any, stages: Stages, reasons: Reasons) -> None:
    """Follow what the node wrote to the output: is the primitive there, seen, and is the value the
    one that wins?"""
    if not walk.cooked(output):
        why = f"{output.path()} is not up to date, so Houdini would have to cook."
        for name in ("prim", "opinion", "toggle", "light"):
            reasons.default(name, not_checked(name, why, output.path(), "Cook the output, then ask again."))
        return
    wrote, why = written(node, parm, stages.frame, stages.meter)
    if not wrote:
        for name in ("prim", "opinion", "toggle", "light"):
            reasons.default(name, not_checked(name, why[:1].upper() + why[1:], node.path()))
        return
    stage = _stage(output)
    if stage is None:
        return
    final = {w.prim: read_prim(stage, w.prim, stages.frame) for w in wrote}
    leaves = _leaves(stage, wrote, stages.meter)
    lights = {w.prim: _light(stage, w.prim) for w in wrote}
    gone, checks = [], []
    for w in wrote:
        check = _prim(w, final[w.prim], leaves, node, output, stages)
        checks.append(check)
        if check is not None:           # not there, or perhaps somewhere else: nothing to read on it
            gone.append(w.prim)
    _settle("prim", checks, reasons, f"{wrote[0].prim} is on the final stage, active and visible.")
    left = [w for w in wrote if w.prim not in gone]
    if gone and not left:
        for name in ("opinion", "toggle", "light"):
            reasons.default(name, not_checked(name, f"{gone[0]} isn't there to read it from.", output.path()))
        return
    _settle("opinion", [_opinion(w, k, final[w.prim], node, output, stages)
                        for w in left for k in w.values], reasons, "No later USD edit replaces the value.")
    known = [(w, k) for w in left for k in w.values if k in _NEEDS or k in _FACTORS]
    if known:
        _settle("toggle", [_toggle(w, k, final[w.prim]) for w, k in known], reasons,
                "No switch on the primitive turns the value off.")
    else:
        reasons.default("toggle", not_checked("toggle", "Only the switches of lights are known, and it writes none "
                                              "of the values they turn off.", node.path()))
    _settle("light", [lights[w.prim] for w in left], reasons,
            "The light isn't limited by linking." if any(_is_light(stage, w.prim) for w in left) else
            "What it writes is not a light.")


def _settle(name: str, checks: list, reasons: Reasons, clear: str) -> None:
    """One statement for many primitives: found only when it holds for every one of them."""
    if not checks:
        reasons.default(name, not_checked(name, "The node writes no value of its own to follow."))
        return
    if all(c is not None and c.state == "found" for c in checks):
        reasons.add(checks[0])
        return
    some = next((c for c in checks if c is not None and c.state == "found"), None)
    unsure = [c for c in checks if c is not None and c.state == "not_checked"]
    unread = next((c for c in unsure if isinstance(c, Lead)), unsure[0] if unsure else None)
    if some is not None:
        reasons.add(lead(name, f"{some.says} That isn't true of everything the node writes, so it is not "
                         "the whole reason.", some.path, some.proof, state="ruled_out"))
    elif unread is not None:
        reasons.add(unread)
    else:
        reasons.add(next((c for c in checks if c is not None), ruled_out(name, clear)))


def _leaves(stage, wrote, meter) -> set:
    """Names of every primitive on the final stage, only read when one of ours is missing."""
    from pxr import Usd  # noqa: PLC0415

    if all(stage.GetPrimAtPath(w.prim) and stage.GetPrimAtPath(w.prim).IsActive() for w in wrote):
        return set()
    names, mine = set(), {w.prim for w in wrote}
    for prim in meter.each(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies(Usd.PrimAllPrimsPredicate))):
        if prim.IsActive() and str(prim.GetPath()) not in mine:
            names.add(prim.GetName())
    return names


def _prim(w: Wrote, state: Prim, leaves: set, node, output, stages: Stages):
    leaf = w.prim.rsplit("/", 1)[-1]
    if not state.exists or not state.active:
        if leaf in leaves:
            why = f"{w.prim} is not on the final stage, but another primitive named {leaf} is. It may have moved there."
            return lead("prim", why, w.prim, f"Read from the stage of {output.path()}.")
        if state.off_at:
            who, sure = stages.author(output.path(), w.prim, "", lambda s: bool(s.off_at))
            at = f", turned off at {who.path()}" if sure and who is not None else ""
            return found("prim", f"{state.off_at} is inactive on the final stage{at}, so {w.prim} isn't there.",
                         who.path() if at else output.path(), f"Read from the stage of {output.path()}.",
                         f"Turn {state.off_at} back on" + (f" at {who.path()}." if at else "."), ground=READ)
        who, sure = stages.author(output.path(), w.prim, "", lambda s: not s.exists)
        at = f". It is gone from {who.path()} on" if sure and who is not None else ""
        return found("prim", f"{w.prim} is not on the final stage{at}.", who.path() if at else output.path(),
                     f"Read from the stage of {output.path()}, and nothing else there has its name.",
                     f"Look at what {who.path()} removes." if at else "", ground=READ)
    if not state.defined:
        return found("prim", f"{w.prim} is only an edit of a primitive that doesn't exist, so there is nothing to "
                     "see.", node.path(), "The final stage holds overrides for it and no definition.",
                     f"Point {node.path()} at a primitive that is on the stage.", ground=READ)
    if not state.visible and "visibility" not in w.values:
        who, sure = stages.author(output.path(), w.prim, "", lambda s: s.exists and not s.visible)
        at = f", hidden at {who.path()}" if sure and who is not None else ""
        return found("prim", f"{w.prim} is invisible on the final stage{at}.", who.path() if at else output.path(),
                     f"Visibility was worked out on the stage of {output.path()}.",
                     f"Make {w.prim} visible" + (f" at {who.path()}." if at else "."), ground=READ)
    return None


def _opinion(w: Wrote, attr: str, final: Prim, node, output, stages: Stages):
    mine, seen = w.values[attr], final.values.get(attr, _NOTHING)
    if seen is _NOTHING:
        return lead("opinion", f"{attr} on {w.prim} has no value at the output.", output.path())
    who, sure = stages.author(output.path(), w.prim, attr, lambda s: s.values.get(attr, _NOTHING) == seen)
    if seen == mine:
        later = _also_sets(w.prim, attr, seen, node, stages)
        if later is not None:
            return ruled_out("opinion", f"{later.path()} also sets {attr} on {w.prim}, to the same {show(seen)}. "
                             "It isn't what stops this value, but it will hide the next one.", later.path(),
                             "The value was read at both nodes.")
        return None
    says = f"{node.path()} sets {attr} on {w.prim} to {show(mine)}, but {show(seen)} is what counts"
    proof = f"The value was read at {node.path()} and at {output.path()}."
    if who is None or not sure:
        return lead("opinion", f"{says}. Where it is set could not be followed.", output.path(), proof)
    reach = stages.ways.down_from([node.path()], (OPEN, UNSURE))
    typed = _typed(who, attr, seen)
    side = who.path() not in reach
    if typed is not None:
        driven = walk.holder(typed).driven
        by = f" by {driven}, on frame {stages.frame:g}" if driven and stages.frame is not None else ""
        return found("opinion", f"{says}, set " + (f"at {who.path()}{by}, on another branch that wins." if side else
                     f"later at {who.path()}{by}."), typed.path(), proof, f"Change {typed.path()}, or " +
                     ("swap which branch is stronger." if side else "remove that edit."), ground=READ)
    if final.files.get(attr):
        return found("opinion", f"{says}, from the file {final.files[attr]}, brought in at {who.path()}.", who.path(),
                     proof, f"Change it after {who.path()}, or put that file below this edit.", ground=READ)
    if side:
        return found("opinion", f"{says}, set at {who.path()} on another branch that wins.", who.path(), proof,
                     f"Change it at {who.path()}, or swap which branch is stronger.", ground=READ)
    return lead("opinion", f"{says}. {who.path()} makes that value, and it may be worked out from yours.",
                who.path(), proof)


def _also_sets(prim: str, attr: str, value: Any, node, stages: Stages) -> Any:
    """A node after this one that types the same value into the same attribute, or None."""
    for path in sorted(stages.ways.down_from([node.path()], (OPEN, UNSURE)) - {node.path()}):
        later = stages.nodes.get(path)
        if later is not None and walk.category(later) == "Lop" and walk.cooked(later) \
                and _typed(later, attr, value) is not None \
                and prim in [str(p) for p in ask(later, "lastModifiedPrims", ()) or ()]:
            return later
    return None


def _black(attr: str, value: Any) -> bool:
    if attr == "inputs:intensity":
        return value == 0
    return attr == "inputs:color" and isinstance(value, tuple) and not any(value)


def _toggle(w: Wrote, attr: str, final: Prim):
    needs = _NEEDS.get(attr)
    if needs is not None:
        on = final.values.get(needs[0])
        if not (needs[2] if on is None else on):
            return found("toggle", f"{attr} on {w.prim} isn't used while {needs[1]} is off.", w.prim,
                         f"{needs[0]} is {'not set' if on is None else 'off'} on the final stage.",
                         f"Turn on {needs[1]} on {w.prim}.", ground="W20" if on is None else READ)
    if attr in _FACTORS:
        for other in ("inputs:intensity", "inputs:color"):
            if other != attr and _black(other, final.values.get(other)):
                name = "intensity is 0" if other == "inputs:intensity" else "color is black"
                return found("toggle", f"The {name} on {w.prim}, so the light gives nothing whatever else it is "
                             "set to.", w.prim, f"{other} was read on the final stage.", f"Raise {other} on {w.prim}.",
                             ground=READ)
    return None


def _is_light(stage: Any, path: str) -> bool:
    from pxr import UsdLux  # noqa: PLC0415

    prim = stage.GetPrimAtPath(path)
    return bool(prim) and prim.HasAPI(UsdLux.LightAPI)


def _light(stage: Any, path: str):
    from pxr import UsdLux  # noqa: PLC0415

    if not _is_light(stage, path):
        return None
    prim = stage.GetPrimAtPath(path)
    try:
        link = UsdLux.LightAPI(prim).GetLightLinkCollectionAPI()
        root = link.GetIncludeRootAttr().Get()
        picked, left_out = link.GetIncludesRel().GetTargets(), link.GetExcludesRel().GetTargets()
        expression = prim.GetAttribute("collection:lightLink:membershipExpression")
        if expression and str(expression.Get() or "").strip():
            return not_checked("light", f"{path} is linked by an expression.", path)
    except Exception:  # noqa: BLE001 -- another USD version: said, not guessed
        _log.debug("why: the light linking of %s is unread", path, exc_info=True)
        return not_checked("light", f"The light linking of {path} could not be read.", path)
    if root or root is None:
        return None if not left_out else ruled_out(
            "light", f"{path} lights everything but {', '.join(str(t) for t in left_out[:3])}.", path,
            "Read from its light linking on the final stage.")
    alive = [t for t in picked if stage.GetObjectAtPath(t)]
    if not alive:
        return found("light", f"{path} is linked to nothing on the final stage, so it lights nothing.", path,
                     "Its light linking leaves out everything" + (", and what it names isn't there." if picked else "."),
                     f"Link {path} to the objects it should light.", ground="W14")
    return ruled_out("light", f"{path} only lights {', '.join(str(t) for t in alive[:3])}.", path,
                     "Read from its light linking on the final stage.")


# ------------------------------------------------------------------ materials


def _worn(prim: Any) -> str:
    """The material a render puts on ``prim``, or ""."""
    from pxr import UsdShade  # noqa: PLC0415

    if not prim:
        return ""
    bound, _rel = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(UsdShade.Tokens.full)
    return str(bound.GetPath()) if bound else ""


def _wearers(stage: Any, mine: str, meter: walk.Meter) -> List[str]:
    """The objects of one stage that wear ``mine``, and those an assignment of it is written on or above."""
    from pxr import Usd, UsdGeom, UsdShade  # noqa: PLC0415

    objects, meant, under = [], set(), ""
    for i, prim in enumerate(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies())):
        if i > _EVERY:
            break
        if not i % 200:
            meter.tick()
        path = str(prim.GetPath())
        for rel in ("material:binding", "material:binding:full"):
            named = prim.GetRelationship(rel)
            if named and mine in [str(t) for t in named.GetTargets()]:
                under = path
        if prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.Subset):
            objects.append(prim)
            if under and (path + "/").startswith(under + "/"):
                meant.add(path)
    if not objects:
        return []
    # all at once: Houdini's USD remembers what it worked out for the primitives above
    worn, _rels = UsdShade.MaterialBindingAPI.ComputeBoundMaterials(objects, UsdShade.Tokens.full)
    paths = [str(p.GetPath()) for p in objects]
    return [p for p, m in zip(paths, worn) if p in meant or m and str(m.GetPath()) == mine]


def _assigned_by(node: Any, prim: str) -> bool:
    """Whether ``node`` is an Assign Material that wrote on ``prim`` or above it. It settles who made a
    binding when what comes in can't be read, as right below a Material Library."""
    return walk.type_name(node) == "assignmaterial" and any(
        (prim + "/").startswith(str(p) + "/") for p in ask(node, "lastModifiedPrims", ()) or ())


def _lost(mine: str, output: Any, stages: Stages, library: Any) -> Optional[Lead]:
    """An object that was given ``mine`` on the way and wears another material at the output, with the
    node that gives it the other one."""
    from pxr import Usd, UsdGeom  # noqa: PLC0415

    wore: Dict[str, None] = {}
    for path in stages.between(library.path(), output.path()):
        stage = stages.stage(path)
        if stage is not None:
            wore.update(dict.fromkeys(_wearers(stage, mine, stages.meter)))
    final = _stage(output)
    time = Usd.TimeCode(float(stages.frame)) if stages.frame is not None else Usd.TimeCode.Default()
    changed = []
    for path in wore:
        prim = final.GetPrimAtPath(path)
        seen = prim if not prim or prim.IsA(UsdGeom.Imageable) else prim.GetParent()
        if prim and prim.IsActive() and _worn(prim) != mine and \
                UsdGeom.Imageable(seen).ComputeVisibility(time) != UsdGeom.Tokens.invisible:
            changed.append((path, _worn(prim)))
    if not changed:
        return None
    prim, other = changed[0]
    more = " Other objects that were given it wear another material too." if len(changed) > 1 else ""
    who, sure = stages.trace(output.path(), lambda up: stages.bound(up, prim), lambda worn: worn == other)
    proof = f"The material of {prim} was worked out at each node down to {output.path()}."
    if who is None or not (sure or _assigned_by(who, prim)):
        return lead("material", f"{prim} was given {mine}, but wears {other or 'no material'} at the output. "
                    f"Where that comes in could not be followed.{more}", output.path(), proof)
    at = who.path()
    if not other:
        return lead("material", f"{at} takes the material off {prim}, which was given {mine}.{more}", at, proof,
                    f"Assign {mine} to {prim} after {at}.")
    return lead("material", f"{at} assigns {other} to {prim}, so {mine} isn't used there.{more}", at, proof,
                f"Change {at} so it leaves {prim} out, or assign {mine} to {prim} itself after it.")


def check_material(name: str, output: Any, stages: Stages, library: Any, reasons: Reasons) -> None:
    """Whether anything visible on the final stage uses the material called ``name``, and what took it off
    an object that was given it."""
    frame, meter = stages.frame, stages.meter
    from pxr import Usd, UsdGeom, UsdShade  # noqa: PLC0415

    stage = _stage(output) if walk.cooked(output) else None
    if stage is None:
        reasons.add(not_checked("material", f"{output.path()} is not up to date.", output.path()))
        return
    time = Usd.TimeCode(float(frame)) if frame is not None else Usd.TimeCode.Default()
    mine, users, named, count = [], [], False, 0
    for prim in Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies()):
        count += 1
        if count > _EVERY:
            reasons.add(not_checked("material", "The stage is too big to look through."))
            return
        if not count % 200:
            meter.tick()
        if prim.IsA(UsdShade.Material) and prim.GetName() == name:
            mine.append(prim.GetPath())
    if len(mine) != 1:
        why = f"No material named {name} is on the final stage." if not mine else \
            f"{len(mine)} materials on the final stage are named {name}."
        reasons.add(not_checked("material", why, output.path()))
        return
    for prim in meter.each(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies())):
        for rel in prim.GetRelationships():
            if any(t.GetPrimPath() == mine[0] for t in rel.GetTargets()):
                named = named or not rel.GetName().startswith("material:binding")
        if not (prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.Subset)):
            continue
        for purpose in (UsdShade.Tokens.allPurpose, UsdShade.Tokens.full, UsdShade.Tokens.preview):
            bound, _rel = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(purpose)
            if bound and bound.GetPath() == mine[0]:
                seen = prim if prim.IsA(UsdGeom.Imageable) else prim.GetParent()
                users.append((str(prim.GetPath()), UsdGeom.Imageable(seen).ComputeVisibility(time)
                              != UsdGeom.Tokens.invisible))
                break
    material = str(mine[0])                 # copied out: the next stage read may move this one
    try:
        lost = _lost(material, output, stages, library)
    except walk.OverBudget as limit:
        lost = None
        meter.skip(output.path(), f"whether another material was assigned later was not read to the end: {limit}")
    if any(shown for _p, shown in users):
        first = next(p for p, shown in users if shown)
        reasons.add(ruled_out("material", f"{first} uses {material}.", first, "Bindings worked out on the final stage."))
        if lost is not None:
            reasons.add(lost)
        return
    if lost is not None:
        reasons.add(lost if named else found("material", lost.says, lost.path, lost.proof, lost.fix,
                                              ground=READ))
        return
    if users:
        reasons.add(found("material", f"Only hidden objects use {material}, as {users[0][0]}.", users[0][0],
                          "Bindings and visibility were worked out on the final stage.", "Make one of them visible.", ground=READ))
    elif named:
        reasons.add(not_checked("material", f"No object is bound to {material}, but something else on the stage "
                                "names it.", material))
    else:
        reasons.add(found("material", f"Nothing on the final stage uses {material}.", material,
                          "The material of every object was worked out on the final stage.",
                          f"Assign {material} to the object you are looking at.", ground=READ))
