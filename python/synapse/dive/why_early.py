"""What a later node on the stage does to the same thing, told from settings alone.

Before a stage has cooked nobody can compare values, and "Houdini has to cook first" was all an artist got,
although the likely reason stood in plain sight: a node further down that writes the same setting on the same
primitive, or takes that primitive away. This reads typed settings only and never cooks. What it finds is a
place to look first, never a proof: the stage itself decides, once it has cooked.
"""
from __future__ import annotations

import fnmatch
import re
from typing import Any, List, Optional, Tuple

from . import walk
from .walk import ask
from .why_checks import lead
from .why_graph import _control
from .why_usd import _words, show

#: Moving something twice adds up, so a later one doesn't replace the first.
_ADDS_UP = re.compile(r"(?:t|r|s|p|pr|scale|xOrd|rOrd|uniformscale|lookat\w*|up\w*)$")
#: Settings every node has, which say how it works and not what it writes.
_HOW = re.compile(r"(?:sample|prim|create|parent|class|activation|soppath|lop|enable|num_|spec)")


def _typed_text(node: Any, name: str) -> str:
    parm = node.parm(name)
    return str(ask(parm, "evalAsString", "") or "").strip() if parm is not None and walk.works_alone(parm) else ""


def _names_prims(node: Any) -> Tuple[str, ...]:
    """The setting that says what the node writes on. A light or camera node has both and uses one of them: the path
    where it makes its own primitive, the pattern where it edits what comes in."""
    makes = node.parm("createprims")
    if makes is None:
        return "primpath", "primpattern"
    return ("primpath",) if ask(makes, "evalAsString") == "on" else ("primpattern",)


def _mine(node: Any) -> List[str]:
    """The primitives the node writes on, where they are typed as paths."""
    for name in _names_prims(node):
        words = _words(_typed_text(node, name))
        if words:
            return [w.rstrip("/") for w in words] if all(re.fullmatch(r"(?:/\w+)+/?", w) for w in words) else []
    return []


def _picks(node: Any, names: Tuple[str, ...], prim: str, below: bool = False) -> bool:
    """Whether a typed path or pattern on ``node`` names ``prim``, or with ``below`` something it sits in."""
    parts = prim.split("/")
    places = ["/".join(parts[:n]) for n in range(2, len(parts) + 1)] if below else [prim]
    for name in names:
        for word in _words(_typed_text(node, name)) or ():
            if any(fnmatch.fnmatchcase(p, word.rstrip("/")) for p in places):
                return True
    return False


def _name(parm: Any) -> str:
    return str(ask(ask(parm, "parmTemplate"), "name", "") or parm.name())


def _writes(node: Any, name: str) -> Any:
    """The settings of ``node`` called ``name`` when it writes them, else None."""
    group = ask(node, "parmTuple", None, name)
    if group is None or not all(walk.works_alone(p) for p in group):
        return None
    control = _control(node, group[0]) or node.parm(name + "_control")
    if control is not None and (not walk.works_alone(control) or ask(control, "evalAsString", "none") in ("none", "block")):
        return None
    return group


def _values(group: Any) -> tuple:
    return tuple(ask(p, "eval") for p in group)


def _takes_away(node: Any, prim: str) -> str:
    """How ``node`` switches the primitive off or hides it, or ""."""
    kind = walk.type_name(node)
    on = lambda name: ask(node.parm(name), "eval", 0)      # noqa: E731
    if kind == "prune" and not on("pruneunselected"):
        for n in range(1, 33):
            if node.parm("primpattern%d" % n) is None:
                break
            if ask(node.parm("enable%d" % n), "eval", 1) and _typed_text(node, "targetmethod%d" % n) in ("", "primpattern") \
                    and _picks(node, ("primpattern%d" % n,), prim, below=True):
                return "switches %s off" if _typed_text(node, "method") == "deactivate" else "hides %s"
    if kind == "configureprimitive" and _picks(node, ("primpattern",), prim, below=True):
        if on("setactivation") and not on("activation"):
            return "switches %s off"
        if on("setvisibility") and _typed_text(node, "visibility") == "invisible":
            return "hides %s"
    return ""


def _replaced_by(node: Any, prim: str, names: List[str], source: Any) -> Optional[Tuple[Any, Any]]:
    """(the setting of ``node`` that replaces one of ``names`` on the primitive, what it held in ``source``)"""
    if not _picks(node, _names_prims(node), prim):
        return None
    for name in names:
        later, own = _writes(node, name), ask(source, "parmTuple", None, name)
        if later is not None and own is not None and _values(later) != _values(own):
            return later, own
    return None


def dark(node: Any, parms: List[Any]) -> Any:
    """The Check for a light whose own intensity is 0, when another of its settings was changed. None otherwise."""
    prims, zero = _mine(node), next((p for p in ask(node, "parms", ()) or () if p.name().startswith("xn__inputsintensity_") and "_control" not in p.name()), None)
    if len(prims) != 1 or zero is None or any(p.name() == zero.name() for p in parms):
        return None
    held = _writes(node, _name(zero))
    if held is None or _values(held) != (0,):
        return None
    return lead("toggle", f"The intensity on {node.path()} is 0, so the light gives nothing whatever else it is set to.", zero.path(),
                f"Read from the settings of {node.path()}.", f"Raise {walk.titled(zero)} on {node.name()}.")


#: What these write, for a node that has not cooked.
_MOVES = {"mountain", "xform", "peak", "bend", "twist", "smooth", "softpeak"}


def _sets(node: Any, name: str) -> str:
    """"P.y" or "pscale" when a wrangle on everything sets it anew, in one statement that always runs, from
    something else. "" when it doesn't, or that isn't plain."""
    group = node.parm("group")
    if walk.token(node.parm("class")) in ("detail", "number") or group is not None and str(ask(group, "evalAsString", "x") or "").strip():
        return ""
    code = re.sub(r"//[^\n]*|/\*.*?\*/", " ", str(ask(node.parm("snippet"), "unexpandedString", "") or ""), flags=re.S)
    if len(re.findall(r"\b%s\b" % re.escape(name), code)) != 1:
        return ""
    hit = re.search(r"(?:^|[;}])\s*(?:\w(?:\[\])?)?@(%s(?:\.[a-z])?)\s*=(?!=)" % re.escape(name), code)
    return hit.group(1) if hit and code[:hit.start(1)].count("{") == code[:hit.start(1)].count("}") else ""


def later_code(node: Any, ways: Optional[List[Tuple[Any, ...]]], difference: Any):
    """The Check for a wrangle further down that sets anew what ``node`` writes, or removes points of what it makes.
    ``difference``: what the node changed, once that is known. A sign and no proof, since code can do more than that."""
    if not ways:
        return None
    kind = walk.type_name(node)
    if difference is not None:
        names, makes = [n for _c, n in difference.changed], bool(difference.shape)
    else:
        code = str(ask(node.parm("snippet"), "unexpandedString", "") or "") if kind == "attribwrangle" else ""
        names = list(dict.fromkeys(re.findall(r"@(\w+)(?:\.[a-z])?\s*[-+*/]?=(?!=)", code))) if code else ["P"] if kind in _MOVES else ["Cd"] if kind == "color" else []
        makes = False
    makes = makes or kind == "scatter"
    hits = []
    for way in ways:
        hit = None
        for after in way:
            if walk.type_name(after) != "attribwrangle" or walk.bypassed(after):
                continue
            what = next((w for w in (_sets(after, n) for n in names) if w), "")
            does = f"sets {what} anew on everything" if what else "removes points or primitives" if makes and re.search(
                r"\bremove(?:point|prim)\s*\(", str(ask(after.parm("snippet"), "unexpandedString", "") or "")) else ""
            hit = (after, does) if does else hit
        if hit is None:
            return None
        hits.append(hit)
    after, does = hits[0]
    return lead("overwritten", f"{after.path()} comes later and {does}, so it can undo what {node.path()} does.", after.path(),
                f"Read from the code of {after.path()}.", f"Look at the code of {after.name()}.")


def later(node: Any, parms: List[Any], ways: Optional[List[Tuple[Any, ...]]]):
    """The Check for the last node that replaces or hides what ``node`` writes, on every way to the output. None
    when no later node says so in typed settings."""
    prims = _mine(node)
    if len(prims) != 1 or not ways:
        return None
    prim = prims[0]
    names = list(dict.fromkeys(_name(p) for p in parms))
    if not names:
        names = list(dict.fromkeys(_name(p) for p in ask(node, "parms", ()) or () if "_control" not in p.name() and not _HOW.match(p.name())
                                   and (_control(node, p) or node.parm(_name(p) + "_control")) is not None))
        names = [n for n in names if _writes(node, n) is not None]
    names = [n for n in names if not _ADDS_UP.match(n)]
    hits = []
    for way in ways:
        hit = None
        for after in way:
            if walk.category(after) != "Lop" or walk.bypassed(after):
                continue
            gone = _takes_away(after, prim)
            if gone:
                hit = (after, gone % prim, None)
                break
            taken = _replaced_by(after, prim, names, node)
            hit = (after, None, taken) if taken else hit
        if hit is None:
            return None
        hits.append(hit)
    after, gone, taken = hits[0]
    if gone:
        return lead("prim", f"{after.path()} comes later and {gone}.", after.path(),
                    f"Read from the settings of {after.path()}.", f"Turn {after.name()} off, or take {prim} out of it.")
    theirs, own = taken
    label = walk.titled(theirs[0]) if len(theirs) == 1 else str(ask(ask(theirs[0], "parmTemplate"), "label", "") or _name(theirs[0]))
    now, was = (show(v[0] if len(v) == 1 else v) for v in (_values(theirs), _values(own)))
    at = theirs[0].path() if len(theirs) == 1 else after.path()
    return lead("opinion", f"{after.path()} comes later and sets {label} on {prim} to {now}, so the {was} on {node.path()} isn't what you see.",
                at, "Read from the settings of both nodes.", f"Change it on {after.name()}, or set the menu beside it there to Do Nothing.")
