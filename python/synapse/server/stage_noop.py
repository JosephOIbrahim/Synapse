"""Warn when a parameter write landed but changed nothing.

Baseline (2026-12-09): four parm writes reported success and changed nothing
on the stage -- a SOP Create ``primpath`` outside reference mode, a Material
Library ``containerpath`` (the live prefix parm is ``matpathprefix``), an
Assign Material ``bindpath1``, and ``matspecmethod=1`` (VEXpression, which
binds nothing on its own). The write receipt was honest (the parm holds the
value); what the model could not see is that the scene did not move.

Two checks, both observe-only, neither ever fails the call:

1. **Inactive parm** -- after the write, the parm reports ``isDisabled()`` or
   ``isHidden()``: its disable-when / hide-when conditional says the node's
   current mode ignores it. Cheap, no cook, any node type.
2. **Stage unchanged** -- the node is a LOP (or sits inside one, like a SOP
   in a SOP Create): the LOP's active layer is exported and hashed before
   and after the write. Same hash => the write may not have changed the
   stage. The note says "may": the active layer is not the whole stage.
   Skipped where that hash cannot see the change (:func:`layer_hash_blind`):
   a SOP Create / SOP Import in reference mode (``asreference``; its SOPs
   reach the stage through a reference, not the active layer) and a
   sublayer / loadlayer LOP (it changes the layer stack). Also skipped for
   a write with a ``frame`` or a non-default ``mode`` (handlers.py): a key
   at another frame or a write to the source leaves the current frame
   alone by design.

   A LOP that is dirty before the write is not compared: it has no cooked
   state to compare against, and the before-read would cook it on the main
   thread only for the write to dirty it again. The after-read runs only
   when a before-hash exists. A layer longer than ``MAX_LAYER_CHARS`` skips
   the check. :func:`_too_long` finds most of those without the export: it
   adds up the least each spec and array can take as text and stops at the
   limit (22.0.508: a scene with 211 MB of points held Houdini for 2.7 s
   per write before that).

``SYNAPSE_STAGE_NOOP_CHECK=0`` switches both off. hou-free: every Houdini call
goes through the node object passed in.

Why not the live integrity envelope's ``delta_hash == "no_change"``: that hash
covers shallow /obj and /stage topology plus cook counts, not stage content.
A write the node ignores still bumps the cook count, so it reads as a change.
"""

from __future__ import annotations

import hashlib
import logging
import os
from typing import Any, Dict, Iterable, List, Optional

_log = logging.getLogger(__name__)

CHECK_ENV_VAR = "SYNAPSE_STAGE_NOOP_CHECK"
MAX_LAYER_CHARS = 2_000_000

STAGE_UNCHANGED_NOTE = (
    "the write landed but may not have changed the stage (the node's layer "
    "is the same); this parm may be inactive in the node's current mode -- "
    "check the controlling menu/toggle")

# LOPs whose edit is not in their active layer's text (probed on hython
# 22.0.400, 2026-12-09: both types exist in the Lop category).
LAYER_STACK_TYPES = frozenset({"sublayer", "loadlayer"})
# LOPs that bring SOPs in, and the toggle that loads them as a reference
# (``asreference``, the same name on both; same probe).
SOP_BRIDGE_TYPES = frozenset({"sopcreate", "sopimport"})
REFERENCE_TOGGLE = "asreference"
INACTIVE_NOTE = (
    "the write landed, but %s is %s in the node's current mode, so it has no "
    "effect until the controlling menu/toggle enables it")


# Prim-path convention (NODE_ACCESS_PRACTICE.md section H, decided
# 2026-12-09): SYNAPSE keeps Houdini's node defaults (/materials, /lights,
# /cameras, the SOP Create default) and changes a path only when the artist
# names one, through the parm that controls it. These are the parms a model
# reaches for that do not.
PATH_PARM_ROUTES = {
    ("sopcreate", "primpath"): (
        "to place the SOP Create's prims under a path the artist named, set "
        "pathprefix; primpath only applies in Load As Reference mode"),
    ("materiallibrary", "containerpath"): (
        "to place materials under a path the artist named, set matpathprefix "
        "(default /materials)"),
}


def _core_type(node) -> str:
    from .locked_hda import type_base
    return type_base(node)


def path_route(node, name: str) -> Optional[str]:
    """The sentence naming the parm that really sets the prim path, when
    ``name`` is a path parm a model often writes by mistake."""
    if node is None:
        return None
    return PATH_PARM_ROUTES.get((_core_type(node), name))


def enabled() -> bool:
    return os.environ.get(CHECK_ENV_VAR, "").strip().lower() not in ("0", "false", "off", "no")


def _category(node) -> str:
    try:
        name = node.type().category().name()
    except Exception as exc:  # noqa: BLE001
        _log.debug("stage_noop: %s", exc)
        return ""
    return name if isinstance(name, str) else ""


def owning_lop(node):
    """``node`` when it is a LOP, else the nearest LOP ancestor (a SOP inside a
    SOP Create), else None."""
    current = node
    for _ in range(32):
        if current is None:
            return None
        if _category(current) == "Lop":
            return current
        try:
            current = current.parent()
        except Exception as exc:  # noqa: BLE001
            _log.debug("stage_noop: %s", exc)
            return None
    return None


def layer_hash_blind(lop) -> bool:
    """True when the active layer's text cannot show this LOP's change: a
    sublayer / loadlayer LOP, or a SOP Create / SOP Import loading its SOPs
    as a reference. Never raises."""
    try:
        base = _core_type(lop)
        if base in LAYER_STACK_TYPES:
            return True
        if base in SOP_BRIDGE_TYPES:
            toggle = lop.parm(REFERENCE_TOGGLE)
            return toggle is not None and bool(toggle.eval())
    except Exception as exc:  # noqa: BLE001 -- unsure: do not claim a no-op
        _log.debug("stage_noop: %s", exc)
        return True
    return False


def _needs_cook(lop) -> bool:
    """True when the LOP is dirty. Its layer then holds no state the artist
    has seen, so there is nothing to compare, and reading it would cook the
    LOP on the main thread once before the write and again after it.
    ``needsToCook()`` does not cook (hython 22.0.400, 2026-12-09: cookCount
    unchanged by the call). Strict bool, as for isLockedHDA."""
    try:
        return lop.needsToCook() is True
    except Exception as exc:  # noqa: BLE001 -- unknown: compare as before
        _log.debug("stage_noop: %s", exc)
        return False


def capture(node) -> Optional[str]:
    """A hash of the owning LOP's active layer, or None (not a LOP, too big,
    switched off, blind to this change, or anything fails)."""
    if node is None or not enabled():
        return None
    lop = owning_lop(node)
    if lop is None or layer_hash_blind(lop) or _needs_cook(lop):
        return None
    try:
        return _layer_hash(lop)
    except Exception as exc:  # noqa: BLE001 -- observation only
        _log.debug("stage_noop: capture skipped: %s", exc)
        return None


def _least_chars(value) -> int:
    """The fewest characters ``value`` can take in a layer's text. Asking an array for its
    length copies nothing."""
    try:
        count = len(value)
    except TypeError:
        return 1
    if isinstance(value, str) or not count:
        return count
    first = value[0] if hasattr(value, "__getitem__") and not isinstance(value, dict) else ""
    parts = len(first) if hasattr(first, "__len__") and not isinstance(first, str) else 1
    return count * (3 * parts + 2 if parts > 1 else 3)          # "(0, 0, 0), " and "0, "


def _too_long(layer) -> bool:
    """True when the layer's text is sure to be over ``MAX_LAYER_CHARS``. A layer that
    can't be measured is not, and the export decides."""
    least = 0

    def add(path):
        nonlocal least
        if least > MAX_LAYER_CHARS:
            return              # an exception to stop here is slower than going on
        least += 10
        attribute = layer.GetAttributeAtPath(path) if path.IsPropertyPath() else None
        if attribute:
            least += _least_chars(attribute.default)
            for time in layer.ListTimeSamplesForPath(path):
                least += _least_chars(layer.QueryTimeSample(path, time))
                if least > MAX_LAYER_CHARS:
                    return
    try:
        layer.Traverse(layer.pseudoRoot.path, add)
    except Exception as exc:  # noqa: BLE001
        _log.debug("stage_noop: layer not measured: %s", exc)
        return False
    return least > MAX_LAYER_CHARS


def _layer_hash(lop) -> Optional[str]:
    layer = lop.activeLayer()
    if layer is None or _too_long(layer):
        return None
    text = layer.ExportToString()
    if not isinstance(text, str) or len(text) > MAX_LAYER_CHARS:
        return None
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def capture_after(node) -> Optional[str]:
    """The same hash after the write. Cooks the LOP if the write dirtied it
    (the viewport would cook it anyway); only called when a before-hash
    exists."""
    if node is None:
        return None
    lop = owning_lop(node)
    if lop is None:
        return None
    try:
        return _layer_hash(lop)
    except Exception as exc:  # noqa: BLE001 -- observation only
        _log.debug("stage_noop: after-capture skipped: %s", exc)
        return None


def inactive_parms(node, names: Iterable[str]) -> List[Dict[str, str]]:
    """The written parms whose conditionals say the current mode ignores them."""
    out: List[Dict[str, str]] = []
    if node is None or not enabled():
        return out
    for name in names:
        if not isinstance(name, str) or not name:
            continue
        route = path_route(node, name)
        try:
            parm = node.parm(name)
            if parm is None:
                tup = node.parmTuple(name)
                parm = tup[0] if tup is not None and len(tup) else None
            if parm is None:
                continue
            if parm.isDisabled() is True:
                out.append(dict({"parm": name, "state": "disabled"},
                                **({"use_instead": route} if route else {})))
            elif parm.isHidden() is True:
                out.append(dict({"parm": name, "state": "hidden"},
                                **({"use_instead": route} if route else {})))
        except Exception as exc:  # noqa: BLE001 -- observation only
            _log.debug("stage_noop: %s", exc)
    return out


def warning(before: Optional[str], after: Optional[str],
            inactive: List[Dict[str, str]],
            routes: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """The model-visible ``noop_warning`` block, or None when nothing to say.

    ``routes`` are path_route sentences for the written parms; they are added
    when the stage did not change (hython 22.0.400, 2026-12-09: a SOP Create's
    primpath is neither disabled nor hidden outside reference mode, so only
    the unchanged stage shows the write did nothing)."""
    notes: List[str] = []
    if inactive:
        for entry in inactive:
            notes.append(INACTIVE_NOTE % (entry["parm"], entry["state"]))
            if entry.get("use_instead"):
                notes.append(entry["use_instead"])
    stage_unchanged = bool(before) and bool(after) and before == after
    if stage_unchanged:
        notes.append(STAGE_UNCHANGED_NOTE)
        for route in routes or ():
            if route and route not in notes:
                notes.append(route)
    if not notes:
        return None
    return {"stage_unchanged": stage_unchanged, "inactive_parms": inactive,
            "note": "; ".join(notes)}


def written_names(payload: Dict, result: Any) -> List[str]:
    """The parm names a set_parm call wrote: the payload's, plus a resolved
    name from the reply when it differs."""
    names: List[str] = []
    if isinstance(payload.get("parm"), str):
        names.append(payload["parm"])
    if isinstance(payload.get("parms"), dict):
        names.extend(k for k in payload["parms"] if isinstance(k, str))
    if isinstance(result, dict):
        for key in ("parm", "resolved_parm"):
            value = result.get(key)
            if isinstance(value, str) and value not in names:
                names.append(value)
    return names


def tuple_context(node, names: Iterable[str]) -> List[Dict[str, Any]]:
    """For each written name that is ONE component of a multi-component parm
    (a camera's ``aspectratiox`` of the ``aspectratio`` pair), the whole
    tuple's value after the write.

    Live baseline 2026-12-09: a model set aspectratiox=2.39, left
    aspectratioy at 9 and reported "aspect ratio 2.39"; the frame was 0.27:1.
    The stage changed, so the no-op check cannot catch it; showing the whole
    tuple lets the model see the pair it actually made."""
    out: List[Dict[str, Any]] = []
    if node is None or not enabled():
        return out
    seen = set()
    for name in names:
        if not isinstance(name, str) or not name:
            continue
        try:
            parm = node.parm(name)
            if parm is None:
                continue
            tup = parm.tuple()
            if tup is None or len(tup) < 2:
                continue
            tname = tup.name()
            if not isinstance(tname, str) or tname == name or tname in seen:
                continue
            seen.add(tname)
            value = [v for v in tup.eval()]
            out.append({"parm": name, "tuple": tname, "value": value,
                        "note": "%s is now (%s)" % (
                            tname, ", ".join(_fmt(v) for v in value))})
        except Exception as exc:  # noqa: BLE001 -- observation only
            _log.debug("stage_noop: %s", exc)
    return out


def _fmt(value) -> str:
    if isinstance(value, float):
        return ("%.6g" % value)
    return str(value)
