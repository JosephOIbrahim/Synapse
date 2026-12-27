"""Which entries of a Material Library put no material on the stage.

Measured in 22.0.508: the first entry makes nothing when its shader sits inside a subnet and that shader's Material
flag is off, as it is on a new one. With the flag on it does, and so does a second entry with the flag off.
The library showed no error. Only a node further down that assigned the material warned. So a shader that
exists, and an entry that names it, are no proof of a material: the stage is. It is read as Houdini holds
it, without a cook, and a library that has not cooked is told as not known.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

logger = logging.getLogger(__name__)

LOST, UNKNOWN, THERE = "lost", "unknown", "there"
_NOT_COOKED = "has not cooked"
LIKELY = ". That is the likely reason, not a confirmed one: "
_ENTRIES, _PRIMS = 50, 20_000


@dataclass(frozen=True)
class Entry:
    number: int
    shader: str                     # the shader node's path
    material: str                   # where its material should be on the stage
    state: str
    nested: bool = False            # the shader sits in a subnet of the library
    flagged: Optional[bool] = None  # its Material flag
    why: str = ""                   # why it isn't known

    @property
    def likely(self) -> bool:
        """The stage can't be read yet, and the settings are the ones that gave no material in 22.0.508."""
        return self.state == UNKNOWN and self.why.endswith(_NOT_COOKED) and self.number == 1 and self.nested and self.flagged is False


def is_library(node: Any) -> bool:
    from synapse.dive import walk
    return walk.type_name(node) == "materiallibrary"


def library_of(node: Any) -> Any:
    """The Material Library a shader sits in, however deep in subnets, or the network right above it."""
    from synapse.dive import walk
    above = here = walk.ask(node, "parent")
    while here is not None and walk.category(here) == "Vop":
        here = walk.ask(here, "parent")
    return here if here is not None and is_library(here) else above


def _text(node: Any, name: str) -> str:
    from synapse.dive import walk
    return str(walk.ask(node.parm(name), "evalAsString", "") or "").strip()


def _held(node: Any, deep: int = 6) -> bool:
    """Whether the node's stage is there to read. A library says that it needs to cook also when it doesn't, so what
    is below it decides, past other libraries too."""
    from synapse.dive import walk
    return walk.cooked(node) or walk.held_below(node) or deep > 0 and is_library(node) and any(
        is_library(f.node) and _held(f.node, deep - 1) for f in walk.readers(node))


def on_stage(node: Any) -> Tuple[Optional[set], str]:
    """The paths of the materials on the stage that a node gives, or None and why that isn't known. Never cooks."""
    if not _held(node):
        return None, "%s %s" % (node.path(), _NOT_COOKED)
    try:
        from pxr import Usd, UsdShade
        stage = node.stage()
        if stage is None:
            return None, "%s gave no stage" % node.path()
        found = set()
        for count, prim in enumerate(Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies())):
            if count > _PRIMS:
                return None, "the stage of %s is too big to look through" % node.path()
            if prim.IsA(UsdShade.Material):
                found.add(str(prim.GetPath()))
        return found, ""
    except Exception:  # noqa: BLE001 -- not known is an answer here
        logger.debug("the stage of %s was not read", node.path(), exc_info=True)
        return None, "the stage of %s could not be read" % node.path()


def _named(library: Any) -> List[Tuple[int, Any, str, bool]]:
    """(number, shader, the material's path, whether the shader sits in a subnet) for each entry that names one."""
    from synapse.dive import walk
    prefix = _text(library, "matpathprefix") or "/materials/"
    network = _text(library, "matnet")
    home = (walk.ask(library, "node", None, network) if network not in ("", ".") else None) or library
    out = []
    for n in range(1, 1 + min(_ENTRIES, int(walk.ask(library.parm("materials"), "eval", 0) or 0))):
        name = _text(library, "matnode%d" % n)
        if not name or any(c in name for c in "*?[ @") or walk.ask(library.parm("enable%d" % n), "eval", 1) == 0:
            continue
        shader = walk.ask(home, "node", None, name) or walk.ask(library, "node", None, name)
        if shader is not None:
            path = _text(library, "matpath%d" % n) or shader.name()
            out.append((n, shader, path if path.startswith("/") else prefix.rstrip("/") + "/" + path, shader.parent().path() != home.path()))
    return out


def patterns(library: Any) -> List[Tuple[int, str]]:
    """The entries that pick shaders by a pattern. What those make is not worked out here."""
    from synapse.dive import walk
    if walk.bypassed(library):
        return []
    count = min(_ENTRIES, int(walk.ask(library.parm("materials"), "eval", 0) or 0))
    held = [(n, _text(library, "matnode%d" % n)) for n in range(1, count + 1) if walk.ask(library.parm("enable%d" % n), "eval", 1) != 0]
    return [(n, name) for n, name in held if any(c in name for c in "*?[ @")]


def shaders(library: Any) -> List[str]:
    """The shaders that the library's entries name."""
    try:
        return [shader.path() for _n, shader, _path, _nested in _named(library)] if is_library(library) else []
    except Exception:  # noqa: BLE001 -- a library that can't be read names none
        logger.debug("material entries were not read", exc_info=True)
        return []


def entries(library: Any) -> List[Entry]:
    """The entries that name one shader each. A pattern, an empty entry and one that is off are left out, and
    so is a library that is bypassed."""
    from synapse.dive import walk
    if walk.bypassed(library):
        return []
    named, out = _named(library), []
    there, why = on_stage(library) if named else (None, "")
    above = set()
    for source in walk.ask(library, "inputs", ()) or () if there is not None else ():
        held = on_stage(source)[0] if source is not None else set()
        above = None if held is None or above is None else above | held
    for n, shader, path, nested in named:
        state, at, unsure = LOST, path, why
        alike = sorted(m for m in there or () if m.rpartition("/")[2] == path.rpartition("/")[2] and m not in [p for _n, _s, p, _i in named])
        if there is None:
            state = UNKNOWN
        elif sum(p == path for _n, _s, p, _i in named) > 1:
            state, unsure = UNKNOWN, "more than one entry of %s writes that path" % library.path()
        elif path in there and (above is None or path in above):
            state, unsure = UNKNOWN, "it is there, but it may come from above the library"
        elif path in there:
            state = THERE
        elif alike and above is not None and set(alike) - above:
            state, at = THERE, sorted(set(alike) - above)[0]
        elif alike and above is None:
            state, unsure = UNKNOWN, "a material of that name is at %s, and what came in above was not read" % alike[0]
        out.append(Entry(n, shader.path(), at, state, nested, walk.ask(shader, "isMaterialFlagSet"), unsure if state == UNKNOWN else ""))
    return out


def says(library: Any, entry: Entry) -> str:
    """One entry in the artist's words."""
    if entry.likely:
        return ("the Material flag of %s is off. It is the shader of entry 1 of %s, inside a subnet, and in Houdini 22.0.508 such an entry put no "
                "material on the stage%s%s" % (entry.shader, library.path(), LIKELY, entry.why))
    if entry.state == UNKNOWN:
        return "whether entry %d of %s (%s) puts %s on the stage is not known: %s" % (entry.number, library.path(), entry.shader, entry.material, entry.why)
    if entry.state == THERE:
        return "entry %d of %s puts %s on the stage" % (entry.number, library.path(), entry.material)
    return "entry %d of %s names the shader %s, but puts no material on the stage" % (entry.number, library.path(), entry.shader)


def helps(entry: Entry) -> str:
    """The next step. The one with a reason was seen in 22.0.508: a first entry, its shader in a subnet, the flag off."""
    if entry.likely:
        return "Turn on the Material flag of %s." % entry.shader
    if entry.number == 1 and entry.nested and entry.flagged is False:
        return "The Material flag of %s is off. Turning it on brings the material back." % entry.shader
    return "Look at entry %d of the library." % entry.number


@dataclass(frozen=True)
class Given:
    """One line of an Assign Material."""
    node: str
    prims: str
    material: str
    there: Optional[bool]           # whether that material is on the stage there; None: not known
    why: str = ""
    hits: Optional[bool] = None     # whether the prims it names are on the stage there; None: not known


def is_assign(node: Any) -> bool:
    from synapse.dive import walk
    return walk.type_name(node) == "assignmaterial"


def hits_any(node: Any, prims: str) -> Optional[bool]:
    """Whether one of these typed paths is a prim on the stage that the node holds. A pattern isn't worked out, and
    below a payload that isn't loaded nothing is known."""
    paths = prims.split()
    if any(not re.fullmatch(r"(?:/\w+)+", p) for p in paths) or not _held(node):
        return None
    try:
        stage = node.stage()
        for path in paths:
            prim = stage.GetPrimAtPath(path)
            if prim and prim.IsDefined():
                return True
            parts = path.split("/")
            above = [stage.GetPrimAtPath("/".join(parts[:n])) for n in range(2, len(parts))]
            if any(p and p.HasAuthoredPayloads() and not p.IsLoaded() for p in above):
                return None
        return False
    except Exception:  # noqa: BLE001 -- not known is an answer here
        logger.debug("the prims of %s were not read", node.path(), exc_info=True)
        return None


def given(node: Any) -> List[Given]:
    """What an Assign Material puts where. A line that is off, or whose material isn't typed as a path, is left out."""
    from synapse.dive import walk
    if walk.bypassed(node):
        return []
    out, there, why, read = [], None, "", False
    for n in range(1, 1 + min(_ENTRIES, int(walk.ask(node.parm("nummaterials"), "eval", 0) or 0))):
        off = walk.ask(node.parm("enable%d" % n), "eval", 1) == 0
        how = str(walk.ask(node.parm("matspecmethod%d" % n), "evalAsString", "path") or "path")
        material, prims = _text(node, "matspecpath%d" % n), _text(node, "primpattern%d" % n)
        if off or how not in ("path", "0") or not material.startswith("/") or not prims:
            continue
        if not read:
            (there, why), read = on_stage(node), True
        out.append(Given(node.path(), prims, material, None if there is None else material in there, why, hits_any(node, prims)))
    return out


def tells(line: Given) -> str:
    more = {True: "", False: ", and that material is not on the stage there", None: ", and whether that material is on the stage is not known: %s" % line.why}
    missed = ", but nothing is on the stage at %s, so it reaches nothing" % " or ".join(line.prims.split()) if line.hits is False else ""
    return "%s assigns %s to %s%s%s" % (line.node, line.material, line.prims, missed, more[line.there])


def before(node: Any, most: int = 200) -> List[Any]:
    """The node and what is wired in above it, nearest first."""
    from synapse.dive import walk
    seen, todo = {}, [node]
    while todo and len(seen) < most:
        here = todo.pop(0)
        if here is None or here.path() in seen:
            continue
        seen[here.path()] = here
        todo += list(walk.ask(here, "inputs", ()) or ())
    return list(seen.values())


def lost_above(node: Any, material: str = "") -> List[Any]:
    """(library, entry) for every entry above ``node`` that puts nothing on the stage."""
    return [(lib, e) for lib in before(node) if is_library(lib) for e in entries(lib)
            if e.state == LOST and material in ("", e.material)]


def likely_above(node: Any, material: str = "") -> List[Tuple[Any, Entry]]:
    """(library, entry) for every entry above ``node`` whose settings say that it will put nothing on the stage."""
    return [(lib, e) for lib in before(node) if is_library(lib) for e in entries(lib) if e.likely and material in ("", e.material)]


def missing(node: Any) -> Tuple[str, Optional[Entry]]:
    """For an Assign Material: the line that gives a material which isn't there, with the entry behind it. Where the
    stage has not cooked, the entry whose settings say so, as likely. "" for none."""
    lines = given(node)
    line = next((g for g in lines if g.there is False), None)
    if line is None:
        for line in (g for g in lines if g.there is None):
            library, entry = next(iter(likely_above(node, line.material)), (None, None))
            if entry is not None:
                return "%s assigns %s to %s. %s" % (line.node, line.material, line.prims, cap(says(library, entry))), entry
        return "", None
    library, entry = next(iter(lost_above(node, line.material)), (None, None))
    return tells(line) + (". " + cap(says(library, entry)) if entry is not None else ""), entry


def cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def fact(node: Any) -> Optional[str]:
    """What is wrong with this library, or None: what was seen on the stage, or before it has cooked what its
    settings make likely, and then it says so."""
    try:
        if is_assign(node):
            return missing(node)[0] or None
        if not is_library(node):
            return None
        held = entries(node)
        lost = [e for e in held if e.state == LOST] or [e for e in held if e.likely]
    except Exception:  # noqa: BLE001 -- one node's check never stops a look
        logger.debug("material entries were not read", exc_info=True)
        return None
    if not lost:
        return None
    more = " (and %d more entries)" % (len(lost) - 1) if len(lost) > 1 else ""
    return says(node, lost[0]) + more + ". " + helps(lost[0]).rstrip(".")


def on_the_way(node: Any) -> Optional[str]:
    """For a question that found no material: the assignment above ``node`` that has none to give, or else a library
    entry that gives nothing. None when neither was seen."""
    try:
        above = before(node)
        assigned = next((said for n in above if is_assign(n) for said in [missing(n)[0]] if said), None)
        if assigned:
            return cap(assigned) + "."
        for library in filter(is_library, above):
            for entry in entries(library):
                if entry.state != THERE:
                    return cap(says(library, entry)) + "."
    except Exception:  # noqa: BLE001 -- this only adds to an answer
        logger.debug("material entries were not read", exc_info=True)
    return None
