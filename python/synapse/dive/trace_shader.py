"""From a material on the stage to the shader node that holds the number, however deep it sits.

A Material Library writes every shader inside it onto the stage, so the stage alone only says "the
library". Here the prim is matched to the node it was made from, and that node counts only when its
own setting holds the very value (or the wire) that is on the stage. From there the wires are followed
through nulls, subnets and builders to what makes the value: a typed number, an image, or a node that
works it out.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from ..server import shader_read
from . import walk
from .facts import CANNOT_TELL, CREATED, INSIDE, PASSED, REBUILT, WIRE, Step

_CONSTANTS = {"mtlxconstant", "constant", "floatconst", "usdpreviewsurfaceconstant"}
_FILE = ("file", "filename", "map")
_MOST = 60                              # shader nodes followed for one question


@dataclass(frozen=True)
class Found:
    node: Any = None
    why: str = ""                       # why there is none


# ------------------------------------------------------------------ which node made this prim


def holds_shaders(node: Any) -> bool:
    """Whether a LOP makes materials from shader nodes."""
    if node.parm("matpathprefix") is not None or node.parm("matnet") is not None:
        return True
    kind = walk.ask(node, "childTypeCategory")
    return kind is not None and kind.name() == "Vop"


def _network(library: Any) -> Any:
    held = library.parm("matnet")
    if held is not None and not walk.readable(held):
        return None
    text = str(walk.ask(held, "evalAsString", "") or "").strip()
    return walk.ask(library, "node", None, text) if text else library


def _materials(library: Any, net: Any, meter: walk.Meter) -> List[Tuple[Any, str]]:
    """(shader node, the path its material gets on the stage)"""
    prefix = str(walk.ask(library.parm("matpathprefix"), "evalAsString", "") or "/materials/")
    named = {}
    for i in meter.each(range(1, 1 + int(walk.ask(library.parm("materials"), "eval", 0) or 0)), 20):
        node, path = (str(walk.ask(library.parm(f"{p}{i}"), "evalAsString", "") or "").strip() for p in ("matnode", "matpath"))
        if node and path:
            named[node.rsplit("/", 1)[-1]] = path
    out = []
    for child in meter.each(walk.children(net)):
        path = named.get(child.name(), child.name())
        out.append((child, path if path.startswith("/") else prefix.rstrip("/") + "/" + path))
    return out


def _below(node: Any, meter: walk.Meter) -> List[Any]:
    found, todo = [], [node]
    while todo:
        for kid in walk.children(todo.pop()):
            meter.look(kid)
            found.append(kid)
            todo.append(kid)
    return found


def _beside(top: Any, meter: walk.Meter) -> List[Any]:
    """The shader itself and the nodes next to it that are wired into it."""
    found: Dict[str, Any] = {top.path(): top}
    todo = [top]
    while todo:
        for _name, source, _out in shader_read.inputs(todo.pop()):
            if source.path() not in found:
                meter.look(source)
                found[source.path()] = source
                todo.append(source)
    return list(found.values())


def locate(library: Any, prim: str, name: str, key: Any, meter: walk.Meter) -> Found:
    """The shader node behind ``prim``, whose input ``name`` has the value ``key`` on the stage."""
    net = _network(library)
    if net is None:
        return Found(why="the network its materials are in wasn't found")
    rows = _materials(library, net, meter)
    tops = [(n, p) for n, p in rows if prim == p or prim.startswith(p + "/")]
    if len(tops) > 1:                   # /materials/a and /materials/a/b: the longer path is the closer one
        longest = max(len(p) for _, p in tops)
        tops = [(n, p) for n, p in tops if len(p) == longest]
    if len(tops) != 1:
        return Found(why=f"which node in it makes {prim} can't be told")
    top, home = tops[0]
    rest = prim[len(home):].strip("/")
    places = [(n, n.name()) for n in _beside(top, meter)]
    places += [(n, n.path()[len(m.path()) + 1:]) for m, _ in list(places) for n in _below(m, meter)]
    places = [(n, where) for n, where in places if _has(n, name)]
    last = rest.rsplit("/", 1)[-1]
    for fits in (lambda n, where: rest == where, lambda n, where: rest.replace("/", "_") == where.replace("/", "_"),
                 lambda n, where: last == n.name(), lambda n, where: True):
        hits = [n for n, where in places if fits(n, where)]
        if len(hits) == 1:
            return Found(hits[0]) if _agrees(hits[0], name, key) else \
                Found(why=f"{hits[0].path()} doesn't hold the value that is on the stage")
        if hits:
            break
    return Found(why=f"which shader node inside {top.path()} makes {prim} can't be told")


def _wire(node: Any, name: str) -> Optional[Tuple[Any, str]]:
    return next(((source, out) for into, source, out in shader_read.inputs(node) if into == name), None)


def _has(node: Any, name: str) -> bool:
    return bool(_wire(node, name) or settings(node, name)) and walk.type_name(node) != "subnetconnector"


def settings(node: Any, name: str) -> List[Any]:
    """The parts of the setting behind a shader input. One node has a setting per type of value:
    "value" is value_color3 while the signature says color3."""
    kind = str(walk.ask(node.parm("signature"), "evalAsString", "") or "")
    for spelled in ([f"{name}_{kind}"] if kind not in ("", "default") else []) + [name]:
        group = walk.ask(node, "parmTuple", None, spelled)
        if group is not None and len(list(group)):
            return list(group)
    return []


def _agrees(node: Any, name: str, key: Any) -> bool:
    from .trace_lop import _close  # noqa: PLC0415 -- trace_lop asks this module

    wired = _wire(node, name) is not None
    if isinstance(key, tuple) and key and key[0] == "fed":
        return wired
    if wired:
        return False
    typed = _values(settings(node, name))
    now = key if isinstance(key, tuple) else (key,)
    if len(now) == len(typed) and all(v is not None and _close(a, v) for a, v in zip(now, typed)):
        return True
    menu = [str(walk.ask(p, "evalAsString", "")) for p in settings(node, name)]
    return len(now) == 1 and menu == [str(now[0])]


def _values(parms: List[Any]) -> List[Any]:
    return [walk.ask(p, "eval") for p in parms]


# ------------------------------------------------------------------ what makes an input's value


class ShaderTrace:
    """``steps`` run from the origin on, as everywhere. ``through`` are the subnets passed."""

    def __init__(self, meter: walk.Meter, hou: Any):
        self.meter, self.hou = meter, hou
        self.whole, self.through = True, {}
        self._seen: set = set()

    def follow(self, node: Any, name: str, did: str = CREATED) -> List[Step]:
        """Where the value of one input comes from, the node itself last."""
        if (node.path(), name) in self._seen or len(self._seen) >= _MOST:
            return self._stop(node, "it was reached before" if len(self._seen) < _MOST else
                              f"only the first {_MOST} shader nodes are followed")
        self._seen.add((node.path(), name))
        self.meter.look(node)
        if walk.bypassed(node):
            return self._stop(node, "it is bypassed, and what it passes on then wasn't read")
        wire = _wire(node, name)
        if wire is None:
            return self._typed(node, name, did)
        source, output = wire
        return self._from(source, output) + [self._step(node, PASSED, f"Its {name} is wired from {source.path()}.")]

    def _typed(self, node: Any, name: str, did: str = CREATED) -> List[Step]:
        from .trace_sop import _held_by  # noqa: PLC0415

        parms = settings(node, name)
        if not parms:
            return self._stop(node, f"it has no setting called {name}")
        held = [walk.holder(p) for p in parms]
        driven = next((h.driven for h in held if h.driven), "")
        proof = "The value is typed here." if not driven else f"It is set here, driven by {driven}."
        if any(h.through for h in held):
            proof = f"Its {name} follows {_held_by(parms, parms)}, where the value is " + \
                ("typed." if not driven else f"driven by {driven}.")
        values = _values(parms)
        text = "" if None in values else ", ".join(_say(v) for v in values)
        return [self._step(node, did, proof, text, _held_by(parms, parms))]

    def _from(self, node: Any, output: str) -> List[Step]:
        """What makes one output of a shader node."""
        kind = walk.type_name(node)
        home = node.parent()
        if walk.bypassed(node):
            return self._stop(node, "it is bypassed, and what it passes on then wasn't read")
        if kind in ("subnetconnector", "subinput", "parameter"):
            self.through[home.path()] = home
            name = output if kind == "subinput" else str(walk.ask(node.parm("parmname"), "evalAsString", "") or "")
            if walk.category(home) == "Vop" and _has(home, name):
                wire = _wire(home, name)
                return self._from(*wire) if wire is not None else self.follow(home, name)
            return self._stop(node, f"what feeds {name or 'it'} from outside {home.path()} wasn't found")
        wired = shader_read.inputs(node)
        if kind in ("null", "dot"):
            if len(wired) == 1:
                return self._from(wired[0][1], wired[0][2])
            return self._stop(node, "which of its wires this comes from can't be told")
        if walk.children(node, self.hou) and not walk.ask(node, "isLockedHDA", False):
            return self._inside(node, output)
        if kind in _CONSTANTS:
            return self.follow(node, "value")
        self.meter.look(node)
        parm = next((p for p in map(node.parm, _FILE) if p is not None), None) \
            if shader_read._TEXTURE_TYPE.match(kind) else None
        if parm is not None and not any(into == parm.name() for into, _, _ in wired):
            text = str(walk.ask(parm, "evalAsString", "") or "")
            return [self._step(node, CREATED, f"It is read from the image {text}." if text else
                               "It reads an image, and none is named." if walk.readable(parm) else
                               "It reads an image that an expression names.", text, walk.holder(parm).parm.path())]
        if not wired:
            return [self._step(node, CREATED, "It is worked out in this node. Nothing is wired into it.")]
        return self._worked_out(node, wired)

    def _worked_out(self, node: Any, wired: list) -> List[Step]:
        above: List[Step] = []
        if (node.path(), "#out") in self._seen:             # two wires from one node: told once
            return []
        self._seen.add((node.path(), "#out"))
        for _into, source, output in wired:
            known = {s.path for s in above}
            above += [s for s in self._from(source, output) if s.path not in known]
        names = ", ".join(f"{into} ({source.name()})" for into, source, _ in wired[:4])
        return above + [self._step(node, REBUILT, f"It is worked out here from {names}"
                                   f"{' and more' if len(wired) > 4 else ''}.")]

    def _inside(self, node: Any, output: str) -> List[Step]:
        """The node inside a subnet that is wired to its output of this name."""
        self.through[node.path()] = node
        ends = []
        for kid in walk.children(node, self.hou):
            kind = walk.type_name(kid)
            if kind == "suboutput":
                ends += [(s, o) for into, s, o in shader_read.inputs(kid) if into == output or
                         str(walk.ask(kid.parm(into), "evalAsString", "") or "") == output]
            elif kind == "subnetconnector" and shader_read._connector_kind(kid) in ("output", "inputoutput") \
                    and str(walk.ask(kid.parm("parmname"), "evalAsString", "") or "") == output:
                ends += [(s, o) for _into, s, o in shader_read.inputs(kid)]
        if len(ends) != 1:
            return self._stop(node, f"what makes its output {output} inside it can't be told")
        return self._from(*ends[0])

    def _stop(self, node: Any, why: str) -> List[Step]:
        self.whole = False
        self.meter.skip(node.path(), why)
        return [self._step(node, CANNOT_TELL, why[0].upper() + why[1:] + ".")]

    def _step(self, node, did, proof, value="", setting="") -> Step:
        return Step(node.path(), walk.type_name(node), walk.label(node), did, proof, value=value, via=WIRE,
                    setting=setting, locked=walk.locked(node), placed=walk.placed(node))


def _say(value: Any) -> str:
    return f"{value:.4g}" if isinstance(value, float) else str(value)


def input_named(node: Any, text: str) -> str:
    """The input or setting an artist means by "base color" on a shader node, or ""."""
    def flat(word: str) -> str:
        return re.sub(r"[^a-z0-9]", "", word.lower())
    names = dict.fromkeys([into for into, _, _ in shader_read.inputs(node)] +
                          [walk.ask(g, "name", "") for g in walk.ask(node, "parmTuples", ()) or ()])
    hits = [n for n in names if n == text] or [n for n in names if flat(n) == flat(text)]
    return hits[0] if len(hits) == 1 else ""


def from_library(library: Any, prim: str, name: str, key: Any, did: str, meter: walk.Meter, hou: Any):
    """(steps inside the library, the subnets on the way, whether they reach the origin), or the reason
    there are none, as text."""
    found = locate(library, prim, name, key, meter)
    if found.node is None:
        return found.why
    engine = ShaderTrace(meter, hou)
    steps = engine.follow(found.node, name, did)
    if isinstance(key, tuple) and key and key[0] == "fed":
        # The stage names the shader that feeds this one. It has to be one that was passed.
        fed = str(key[1][0]) if key[1] else ""
        source, _ = _wire(found.node, name)
        names = {source.name(), *(s.path.rsplit("/", 1)[-1] for s in steps[:-1])}
        parts = re.split(r"[/.]", fed)
        if not any(n in parts or n in fed for n in names):
            engine.whole = False
            meter.skip(found.node.path(), f"on the stage it is fed by {fed}, which wasn't matched to a node")
    at, stop = found.node, library.path()
    while at is not None:               # every subnet between the shader and the library
        at = walk.ask(at, "parent")
        if at is None or at.path() == stop or walk.category(at) != "Vop":
            break
        engine.through[at.path()] = at
    if steps:
        steps = steps[:-1] + [Step(**{**steps[-1].__dict__, "via": INSIDE})]
    return steps, engine.through, engine.whole
