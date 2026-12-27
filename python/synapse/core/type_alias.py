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

12-07 additions (measured misses on a 40-task run):

- a version the type does not have (``camera::2.0``, ``lop_cam::2.0``) falls
  back to the bare stem, which Houdini resolves to its latest version;
- ``lop:`` is read like ``lop_``;
- in the Lop category only, two renames that need no parm to be right:
  ``box`` -> ``cube`` and ``grid`` -> ``plane``.

12-27: the lookup writes a node as ``lop/lightlinker``, and a model that
copies it into a create call is understood: ``lop/`` goes in a Lop network,
``vop/`` in a Vop one. In any other network it reads like ``lop_`` there.

``no_such_type_hint`` answers the Lop misses no rename can fix (``geo``,
``stagein``, rect/area light names, OBJ light names) with one fixed sentence
that names the real type to use.
"""

from __future__ import annotations

import re
from typing import Any, Callable, List, Optional

# Context prefixes a model adds to a type name that Houdini spells bare, and the
# network categories each one may be stripped in. A prefix that names another
# context is kept (12-08 crux review): in a SOP network 'obj_merge' must not
# become 'merge' (the model meant 'object_merge'), and 'usd_file' must not become
# 'file'. Those names fall through to the closest-types hint, which lists both.
# None means the prefix names no context and may be stripped anywhere.
_PREFIX_CATEGORIES = {
    "lop_": ("Lop",),
    "usd_": ("Lop",),
    "solaris_": ("Lop",),
    "sop_": ("Sop",),
    "obj_": ("Object",),
    "cop_": ("Cop", "Cop2"),
    "top_": ("Top",),
    "houdini_": None,
}
_PREFIXES = tuple(_PREFIX_CATEGORIES)


def _prefixes_for(category: str) -> List[str]:
    """The prefixes that may be stripped in ``category`` ('' when unknown:
    only the context-free ones)."""
    return [p for p, cats in _PREFIX_CATEGORIES.items()
            if cats is None or category in cats]

# 'lop/lightlinker', as the lookup writes a node: the context, then one name.
_CONTEXT_CATEGORIES = {
    "lop": ("Lop",), "sop": ("Sop",), "obj": ("Object",), "vop": ("Vop",),
    "cop": ("Cop", "Cop2"), "top": ("Top",), "dop": ("Dop",),
    "out": ("Driver",), "rop": ("Driver",), "chop": ("Chop",),
}
_CONTEXT_SLASH = re.compile("(%s)/([^/]+)" % "|".join(_CONTEXT_CATEGORIES))

# Whole-word abbreviations. Each value is checked against the live registry
# before use, like every other candidate.
_ABBREVIATIONS = {"cam": "camera"}

# Lop only: renames that are right without setting any parm. Each target is
# still checked against the live registry. Never add a name that needs a parm
# (rect -> light needs lighttype) or that could mean several types (geo).
_LOP_SYNONYMS = {"box": "cube", "grid": "plane"}

_SEPARATORS = re.compile(r"[_\-\s]+")
_BEHIND = re.compile(r"(?:[_\-\s]*[0-9]+|[_\-\s]*(?:create|lop|node))\Z")
_LIGHT_FIRST = re.compile(r"light[_\-\s]*([a-z]+)")
_VERSIONED = re.compile(r"(.+)::([0-9]+(?:\.[0-9]+)*)")

_LIGHT_TYPE = ("Create 'light' and set its lighttype parm to '%s'. It is light::2.0: "
               "intensity is xn__inputsintensity_i0a, exposure xn__inputsexposure_vya.")
_DOME = "Create 'domelight' for environment or fill light."
_SOPCREATE = ("Make geometry with a 'sopcreate' LOP: create the SOPs inside "
              "<that node>/sopnet/create, ending with an Output (or null) SOP "
              "set as display. Keep its default prim path; for a path the "
              "artist names, set pathprefix (not primpath). Or use a primitive "
              "LOP: 'sphere', 'cube', 'plane'.")

# Lop misses no rename can fix -> what to create instead. Keyed by the
# flattened name (no prefix, version or separators). Every type and lighttype
# token named here is in the 22.0.400 LOP catalogue (pinned by a test).
_LOP_NO_SUCH_TYPE = {
    "geo": _SOPCREATE,
    "geometry": _SOPCREATE,
    "stagein": "Bring USD in with 'reference', 'sublayer' or 'loadlayer'.",
    "ropterrain": "Build terrain with heightfield SOPs inside a 'sopcreate' LOP.",
    "rect": _LIGHT_TYPE % "UsdLuxRectLight",
    "rectlight": _LIGHT_TYPE % "UsdLuxRectLight",
    "arealight": _LIGHT_TYPE % "UsdLuxRectLight",
    "spherelight": _LIGHT_TYPE % "UsdLuxSphereLight",
    "disklight": _LIGHT_TYPE % "UsdLuxDiskLight",
    "cylinderlight": _LIGHT_TYPE % "UsdLuxCylinderLight",
    "tubelight": _LIGHT_TYPE % "UsdLuxCylinderLight",
    "pointlight": _LIGHT_TYPE % "point",
    "hlight": _LIGHT_TYPE % "point",
    "envlight": _DOME,
    "environmentlight": _DOME,
    "ambientlight": _DOME,
}


def category_name(category: Any) -> str:
    """'Lop', 'Sop', ... for a hou.NodeTypeCategory or a plain string; '' if
    unreadable."""
    if category is None:
        return ""
    if isinstance(category, str):
        return category
    try:
        return str(category.name())
    except (AttributeError, RuntimeError, TypeError):
        return ""


def _forms(name: str, category: str, every_prefix: bool = False) -> List[str]:
    """Every spelling to try for ``name`` in the network category
    ``category`` ('Lop', 'Sop', ...; '' when unknown), in order, starting with
    the normalized name itself. [] for names that are deliberate (namespaced,
    paths other than 'lop/camera') or empty. ``every_prefix`` strips every known prefix whatever the
    category: only for the hint path, which creates nothing."""
    lop = category == "Lop"
    given = (name or "").strip().lower()
    out: List[str] = []
    slashed = _CONTEXT_SLASH.fullmatch(given)
    if slashed:
        context, bare = slashed.groups()
        if category in _CONTEXT_CATEGORIES[context]:
            out.append(bare)  # version and namespace as written come first
            given = bare
        else:
            given = context + "_" + bare
    if not given or "/" in given:
        return []
    versioned = _VERSIONED.fullmatch(given)
    if versioned:
        # 'camera::2.0' where that version does not exist: try the bare stem,
        # which Houdini resolves to the latest version.
        given = versioned.group(1)
    context, _, bare_type = given.partition("::")
    if category and context == category.lower() and "::" not in bare_type:
        # 'lop::null': the network's own kind, not a namespace.
        given = bare_type
    if "::" in given:
        # Namespaced ('karma::light', 'labs::x::1.0') is deliberate.
        return out
    given = given.replace(":", "_")  # 'lop:cam' reads like 'lop_cam'

    def add(candidate: str) -> None:
        if candidate and candidate not in out:
            out.append(candidate)

    add(given)
    prefixes = _PREFIXES if every_prefix else _prefixes_for(category)
    stems = [given] + [given[len(p):] for p in prefixes if given.startswith(p)]
    for stem in stems:
        flat = _SEPARATORS.sub("", stem)
        for form in (stem, flat):
            add(form)
            add(_ABBREVIATIONS.get(form, ""))
            if lop:
                add(_LOP_SYNONYMS.get(form, ""))
        # 'null_2', 'camcreate', 'cameralop': the type with something behind it.
        bare = _BEHIND.sub("", stem)
        if bare != stem:
            add(bare)
            add(_ABBREVIATIONS.get(bare, ""))
        light_first = _LIGHT_FIRST.fullmatch(stem)
        if light_first:
            add(light_first.group(1) + "light")
    return out


def candidates(name: str, category: Any = None) -> List[str]:
    """The rewrites to try, in order. Never includes ``name`` itself.

    ``category`` (a hou.NodeTypeCategory or its name) decides which context
    prefixes may be stripped and enables the Lop-only renames; without it only
    the context-free prefix is stripped and the Lop renames never fire."""
    given = (name or "").strip().lower()
    return [form for form in _forms(name, category_name(category)) if form != given]


def resolve(name: str, exists: Callable[[str], bool],
            category: Any = None) -> Optional[str]:
    """The first rewrite of ``name`` that ``exists``, or None.

    Call this only after ``name`` itself was rejected. A predicate that raises
    counts as "does not exist" for that candidate.
    """
    for candidate in candidates(name, category):
        try:
            if exists(candidate):
                return candidate
        except (RuntimeError, TypeError, ValueError, AttributeError, LookupError):
            continue  # a broken lookup never invents a type
    return None


def resolution_note(given: str, resolved: str) -> str:
    """The sentence a result carries when a rewrite was used."""
    return "node type '%s' does not exist; used '%s'" % (given, resolved)


def no_such_type_hint(name: str, category: Any) -> Optional[str]:
    """One fixed sentence for a Lop type that does not exist and that no
    rename fixes, naming what to create instead; None outside the Lop
    category or for a name the table does not know."""
    if category_name(category) != "Lop":
        return None
    # Strip every prefix here, as before the 12-08 fix: this path creates
    # nothing, and the table exists for OBJ and SOP names typed in /stage
    # ('obj_geo', 'obj_envlight', 'sop_stagein'). The Lop renames add
    # 'cube'/'plane', which the table does not key, so they change nothing.
    for form in _forms(name, "Lop", every_prefix=True):
        advice = _LOP_NO_SUCH_TYPE.get(_SEPARATORS.sub("", form))
        if advice:
            return "'%s' is not a LOP type. %s" % (name, advice)
    return None
