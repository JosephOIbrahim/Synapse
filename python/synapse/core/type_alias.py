"""Deterministic repair of near-miss node type names (latency pass, 2026-12-06).

Local models guess node types with a context prefix or a split word:
``lop_camera``, ``usd_cam``, ``lop_distant_light``, ``light_dome``. Each guess
used to cost a full model round: the create failed, the model read the hint,
and it tried again. On a CPU-served model a round was 45 to 170 seconds.

``resolve`` maps such a name to a real type with a few fixed rewrites, and only
when two things hold:

- the name as given does NOT exist (callers only ask after Houdini or the
  registry rejected it), so a valid type is never changed, and
- the rewritten name DOES exist in the target category.

There is no fuzzy matching here. The ranked "closest real types" hint in
``type_suggest`` still answers anything these rewrites do not cover. Callers
report the rewrite in their result, so it is never silent.

Pure: the caller passes an ``exists(name) -> bool`` predicate, so this module
needs no Houdini and is tested directly.
"""
from __future__ import annotations

import re
from typing import Callable, List, Optional

# Context prefixes a model adds to a type name that Houdini spells bare.
_PREFIXES = ("lop_", "usd_", "sop_", "obj_", "cop_", "top_", "solaris_", "houdini_")

# Whole-word abbreviations. Each value is checked against the live registry
# before use, like every other candidate.
_ABBREVIATIONS = {"cam": "camera"}

_SEPARATORS = re.compile(r"[_\-\s]+")
_LIGHT_FIRST = re.compile(r"light[_\-\s]*([a-z]+)")


def candidates(name: str) -> List[str]:
    """The rewrites to try, in order. Never includes ``name`` itself."""
    given = (name or "").strip().lower()
    if not given or "::" in given or "/" in given:
        # Versioned or namespaced names are deliberate; leave them alone.
        return []
    out: List[str] = []

    def add(candidate: str) -> None:
        if candidate and candidate != given and candidate not in out:
            out.append(candidate)

    stems = [given] + [given[len(p):] for p in _PREFIXES if given.startswith(p)]
    for stem in stems:
        flat = _SEPARATORS.sub("", stem)
        for form in (stem, flat):
            add(form)
            add(_ABBREVIATIONS.get(form, ""))
        light_first = _LIGHT_FIRST.fullmatch(stem)
        if light_first:
            add(light_first.group(1) + "light")
    return out


def resolve(name: str, exists: Callable[[str], bool]) -> Optional[str]:
    """The first rewrite of ``name`` that ``exists``, or None.

    Call this only after ``name`` itself was rejected. A predicate that raises
    counts as "does not exist" for that candidate.
    """
    for candidate in candidates(name):
        try:
            if exists(candidate):
                return candidate
        except (RuntimeError, TypeError, ValueError, AttributeError, LookupError):
            continue  # a broken lookup never invents a type
    return None


def resolution_note(given: str, resolved: str) -> str:
    """The sentence a result carries when a rewrite was used."""
    return "node type '%s' does not exist; used '%s'" % (given, resolved)
