"""Numbered parameters that don't exist yet: "primpattern4" on a node with one material.

Houdini makes ``primpattern2`` only once ``nummaterials`` is 2 or more. A model that
sent all four materials in one call was told that three of the names don't exist, then
told the artist the node can't hold them (sand scene, 2026-12-24). So one ``parms`` call
may name the new entries: the count is raised first, in the same undo step, when

- the call gives the count itself, or
- the call names every new entry, with no gap ("primpattern2" and "primpattern4" alone
  could be a slip, so nothing is written).

If anything after that fails, the count goes back, so a refused call still changes nothing.
The count is never lowered here. Lists inside lists ("values1_2") are left alone.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_log = logging.getLogger(__name__)

#: A call can't add more entries than this; past it the number is more likely a slip.
MOST_NEW = 64
_ERRORS = (RuntimeError, AttributeError, TypeError, ValueError, LookupError)


def _blocks(node) -> List[Tuple[Any, List[str]]]:
    """``[(count parm, ["primpattern#", ...])]`` for each list on the node."""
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
                out.append((count, [n for n in names(template.parmTemplates()) if n.count("#") == 1]))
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


def put_back(raised: List[Tuple[Any, int]]) -> None:
    """Undo a raised count: ``[(count parm, count before)]``."""
    for count, before in reversed(raised):
        try:
            count.set(before)
        except _ERRORS:
            _log.warning("%s could not be put back to %d", count.path(), before, exc_info=True)
