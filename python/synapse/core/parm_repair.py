"""Deterministic repair of near-miss parm names (seat accuracy, 2026-12-08).

The seat model guesses parm names with a doubled or glued prefix, a space for an
underscore, or the OBJ spelling of a LOP parm: ``lightlight_type``,
``lightintensity``, ``light intensity``, ``focal``. In the 2026-12-08 base runs
36 of 131 values set named a parm the node does not have.

``resolve`` maps such a name to a real parm, and only when all of these hold:

- the name as given does NOT exist on the node (callers only ask after
  ``node.parm(name)`` and the USD alias lookup both came back empty), so a real
  parm is never renamed;
- the rewrite DOES exist on the node (the caller's ``exists`` predicate);
- when the rewrite is a menu parm, the value is one of its tokens or a valid
  index (the caller's ``menu_tokens`` lookup). A guessed name carrying a
  guessed value would otherwise turn a harmless error into a wrong write.

There is no fuzzy matching. Callers report the rewrite in their result
(``parm_requested`` plus a note), so it is never silent.

Pure: no Houdini import; the caller passes the predicates.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence

# Spellings a model writes for a parm under another name. Each target is still
# checked on the node before use.
_RENAMES: Dict[str, str] = {
    "focal": "focalLength",          # OBJ camera spelling of the LOP camera parm
}

_SEPARATORS = re.compile(r"[_\-\s]+")
_DOUBLED = re.compile(r"^(light)(?:[_\-\s]*light)+(?=[_\-\s]*[a-z])", re.IGNORECASE)


def _forms(name: str, aliases: Dict[str, str]) -> List[str]:
    """Every rewrite to try for ``name``, in order, without ``name`` itself."""
    given = (name or "").strip()
    if not given:
        return []
    out: List[str] = []

    def add(candidate: Optional[str]) -> None:
        if candidate and candidate != given and candidate not in out:
            out.append(candidate)

    undoubled = _DOUBLED.sub(r"\1", given)  # lightlight_type -> light_type
    stems = [given, undoubled]
    flat_aliases = {_SEPARATORS.sub("", k.lower()): v for k, v in aliases.items()}
    for stem in stems:
        low = stem.lower()
        snake = _SEPARATORS.sub("_", low)
        flat = _SEPARATORS.sub("", low)
        for form in (stem, snake, flat):
            add(form)
            add(_RENAMES.get(form))
            add(aliases.get(form))
        add(flat_aliases.get(flat))
        # 'light_type' / 'lighttype' -> the parm after a leading 'light'
        if flat.startswith("light") and len(flat) > len("light"):
            rest = flat[len("light"):]
            add(rest)
            add(aliases.get(rest))
            add("light" + rest)
    return out


def _value_ok(value: Any, tokens: Sequence[str]) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return 0 <= value < len(tokens)
    return str(value) in tokens


def resolve(name: str, exists: Callable[[str], bool],
            aliases: Optional[Dict[str, str]] = None,
            menu_tokens: Optional[Callable[[str], Optional[Sequence[str]]]] = None,
            value: Any = None, check_value: bool = False) -> Optional[str]:
    """The first rewrite of ``name`` that ``exists`` on the node, or None.

    Call only after ``name`` itself (and its USD alias) was not found. With
    ``check_value`` (a write), a rewrite that lands on a menu parm is refused
    unless ``value`` is one of its tokens or an index. A predicate that raises
    counts as "does not exist" for that candidate.
    """
    for candidate in _forms(name, aliases or {}):
        try:
            if not exists(candidate):
                continue
        except (RuntimeError, TypeError, ValueError, AttributeError, LookupError):
            continue
        if check_value and menu_tokens is not None:
            try:
                tokens = menu_tokens(candidate)
            except (RuntimeError, TypeError, ValueError, AttributeError, LookupError):
                return None  # cannot read the menu: do not write a guess
            if tokens and not _value_ok(value, tokens):
                return None
        return candidate
    return None


def resolution_note(given: str, resolved: str) -> str:
    """The sentence a result carries when a rewrite was used."""
    return "parm '%s' does not exist on this node; used '%s'" % (given, resolved)
