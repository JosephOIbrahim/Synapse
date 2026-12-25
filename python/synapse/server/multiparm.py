"""Numbered parameters that don't exist yet: "primpattern4" on a node with one material.

Houdini makes ``primpattern2`` only once ``nummaterials`` is 2 or more. A model that
sent all four materials in one call was told that three of the names don't exist, then
told the artist the node can't hold them (sand scene, 2026-12-24). So one ``parms`` call
may name the new entries: the count is raised first, in the same undo step, when

- the call gives the count itself, or
- the call names every new entry, with no gap ("primpattern2" and "primpattern4" alone
  could be a slip, so nothing is written).

If anything after that fails, the count goes back, so a refused call still changes nothing.
The count is never lowered here, and ``cut`` finds a call that would: Houdini drops the
entries past the new count without a word. Lists inside lists ("values1_2") are left alone.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_log = logging.getLogger(__name__)

#: A call can't add more entries than this; past it the number is more likely a slip.
MOST_NEW = 64
#: Values of removed entries a receipt names.
MOST_SAID = 12
_ERRORS = Exception         # Houdini's own errors (hou.Error) come from nothing narrower


def _blocks(node, inner=False) -> List[Tuple[Any, List[str]]]:
    """``[(count parm, ["primpattern#", ...])]`` for each list on the node. With *inner*,
    also the names in lists inside it ("value#_#")."""
    out: List[Tuple[Any, List[str]]] = []

    def names(templates) -> Iterable[str]:
        for template in templates:
            yield template.name()
            if hasattr(template, "parmTemplates"):
                yield from names(template.parmTemplates())

    def walk(templates) -> None:
        for template in templates:
            if not hasattr(template, "parmTemplates"):
                continue
            count = node.parm(template.name())
            if count is not None and count.isMultiParmParent() is True:
                out.append((count, [n for n in names(template.parmTemplates()) if n.count("#") == 1 or inner and "#" in n]))
            else:
                walk(template.parmTemplates())
    walk(node.parmTemplateGroup().entries())
    return out


def _entry(blocks, name: str) -> Optional[Tuple[Any, int]]:
    """The count parm and the number in ``name`` ("primpattern4" -> 4), or None."""
    for count, templates in blocks:
        for template in templates:
            before, after = template.split("#")
            # A component of a tuple ("color1r") ends in its own letter or digit.
            match = re.fullmatch(re.escape(before) + r"(\d+)" + re.escape(after) + r"(?:[xyzwrgba])?", name)
            if match:
                return count, int(match.group(1))
    return None


def held(count) -> int:
    """How many entries the list has now. Not ``multiParmInstancesCount()``: that counts
    the parameters of all entries together (24 for one material in 22.0.508)."""
    return int(count.eval())


def _exists(node, name: str) -> bool:
    return node.parm(name) is not None or node.parmTuple(name) is not None


def _whole(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    try:
        number = int(value)
        return number if float(value) == number and number >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _wanted(node, names: Iterable[str]) -> Dict[str, Tuple[Any, set]]:
    """``{count name: (count parm, {numbers that aren't there yet})}``."""
    missing = [n for n in names if re.search(r"\d", n) and not _exists(node, n)]
    if not missing:
        return {}
    found: Dict[str, Tuple[Any, set]] = {}
    blocks = _blocks(node)
    for name in missing:
        hit = _entry(blocks, name)
        if hit and not 0 <= hit[1] - hit[0].multiParmStartOffset() < held(hit[0]):
            # A number that is there already means the name is wrong, not the count.
            found.setdefault(hit[0].name(), (hit[0], set()))[1].add(hit[1])
    return found


def room(node, entries: List[Tuple[str, Any]]) -> List[Tuple[Any, int]]:
    """``[(count parm, new count)]`` this call needs before its names can be found.
    Empty when it needs none, or when the call does not say enough to be sure."""
    try:
        given = dict(entries)
        out = []
        for name, (count, numbers) in _wanted(node, given).items():
            first, now = count.multiParmStartOffset(), held(count)
            if name in given:
                new = _whole(given[name])
                if new is not None and max(numbers) >= first + new:
                    return []       # one would still be missing: refuse with the count as it is
            else:
                need = set(range(first + now, max(numbers) + 1))
                new = now + len(need) if need and need == numbers else None
            if new is not None and now < new <= now + MOST_NEW:
                out.append((count, new))
        return out
    except _ERRORS as exc:
        _log.debug("numbered parameters not read: %s", exc)
        return []


def hint(node, names: Iterable[str]) -> str:
    """What to send instead, for numbered names that aren't there yet, or ""."""
    try:
        said = []
        for name, (count, numbers) in _wanted(node, names).items():
            first, now = count.multiParmStartOffset(), held(count)
            if min(numbers) < first:
                said.append("the first entry is number %d" % first)
                continue
            said.append("%s is %d, so there is no number %d yet: send %s %d in the same `parms` as the new values"
                        % (name, now, max(numbers), name, max(numbers) - first + 1))
        return "; ".join(said)
    except _ERRORS as exc:
        _log.debug("numbered parameters not read: %s", exc)
        return ""


def _values(node, name) -> Dict[str, Any]:
    """What ``name`` holds, by component for a tuple. Blank ones, and ones Houdini can't
    work out (a broken expression), are left out."""
    out = {}
    for parm in [node.parm(name)] if node.parm(name) is not None else node.parmTuple(name) or ():
        try:
            value = parm.eval()
        except _ERRORS as exc:
            _log.debug("a removed value not read: %s", exc)
            continue
        if value not in ("", None):
            out[parm.name()] = value
    return out


def _length(parm) -> int:
    """How long a ramp or a list inside a list is; 0 when it is neither, or can't be read."""
    try:
        if parm.isMultiParmParent() is not True:
            return 0
        value = parm.eval()
        return len(value.keys()) if hasattr(value, "keys") else int(value)      # a ramp evaluates to its points
    except _ERRORS as exc:
        _log.debug("a list's length not read: %s", exc)
        return 0


def _shortened(node, parm, value, lists, parms) -> Optional[Dict[str, Any]]:
    """What ``cut`` tells of one parameter, or None when no list gets shorter."""
    try:
        new = max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        return None                 # not a number: the write itself refuses it
    count, names = lists.get(parm.name(), (None, ()))
    if count is None or hasattr(count.eval(), "keys"):      # a node's layout lists its ramps too
        had = _length(parm)
        return {"count": parm.name(), "had": had, "new": new, "gone": {}, "named": []} if new < had else None
    had = held(count)
    if new >= had:
        return None
    first = count.multiParmStartOffset()
    gone = {}
    for number in range(first + new, first + had):
        for name in names:
            if name.count("#") == 1:
                gone.update(_values(node, name.replace("#", str(number))))
    entry = re.compile("|".join(r"\d+".join(map(re.escape, n.split("#"))) + "[xyzwrgba]?" for n in names) or "(?!)")
    return {"count": parm.name(), "had": had, "new": new, "gone": gone,
            "named": [p.name() for p in parms if entry.fullmatch(p.name())]}


def cut(node, parms, values) -> List[Dict[str, Any]]:
    """The lists this write would shorten: ``{"count", "had", "new", "named", "gone"}``.
    ``named`` are the call's own parameters that belong to the list; ``gone`` is what the
    removed entries hold now, ``{name: value}``, blank ones left out. Of a ramp or a list
    inside a list only the numbers are told, so ``named`` and ``gone`` are empty."""
    out = []
    try:
        # Runs before every write, and reading a big asset's whole layout is slow.
        if not any(parm.isMultiParmParent() is True for parm in parms):
            return out
        lists = {count.name(): (count, names) for count, names in _blocks(node, inner=True)}
        for parm, value in zip(parms, values):
            try:
                lost = _shortened(node, parm, value, lists, parms)
            except _ERRORS as exc:      # one that can't be read doesn't end the guard of the others
                _log.debug("a shortened list not read: %s", exc)
                continue
            if lost:
                out.append(lost)
    except _ERRORS as exc:
        _log.debug("shortened lists not read: %s", exc)
    return out


def cut_refusal(lost) -> str:
    """Why a call that shortens a list and names entries in it is refused."""
    return ("%s is %d, and setting it to %d would remove %d of its entries. To change %s, leave %s out. "
            "To remove entries, send %s on its own." % (
                lost["count"], lost["had"], lost["new"], lost["had"] - lost["new"],
                ", ".join(lost["named"][:4]), lost["count"], lost["count"]))


def cut_note(lost) -> str:
    """What a shorter list no longer holds, for the receipt."""
    gone = ["%s was %s" % item for item in lost["gone"].items()]
    return "%s went from %d to %d, which removed %d of its entries%s." % (
        lost["count"], lost["had"], lost["new"], lost["had"] - lost["new"],
        ": " + ", ".join(gone[:MOST_SAID]) + (", and %d more" % (len(gone) - MOST_SAID) if len(gone) > MOST_SAID else "")
        if gone else "")


def put_back(raised: List[Tuple[Any, int]]) -> None:
    """Undo a raised count: ``[(count parm, count before)]``."""
    for count, before in reversed(raised):
        try:
            count.set(before)
        except _ERRORS:
            _log.warning("%s could not be put back to %d", count.path(), before, exc_info=True)
