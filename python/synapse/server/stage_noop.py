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
   and after the write. Same hash => the stage did not change. Reading the
   layer cooks that LOP if it is dirty (the cook the viewport makes for a
   displayed node); a layer larger than ``MAX_LAYER_CHARS`` skips the check.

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
    "the write landed but the stage did not change; this parm may be inactive "
    "in the node's current mode -- check the controlling menu/toggle")
INACTIVE_NOTE = (
    "the write landed, but %s is %s in the node's current mode, so it has no "
    "effect until the controlling menu/toggle enables it")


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


def capture(node) -> Optional[str]:
    """A hash of the owning LOP's active layer, or None (not a LOP, too big,
    switched off, or anything fails)."""
    if node is None or not enabled():
        return None
    lop = owning_lop(node)
    if lop is None:
        return None
    try:
        return _layer_hash(lop)
    except Exception as exc:  # noqa: BLE001 -- observation only
        _log.debug("stage_noop: capture skipped: %s", exc)
        return None


def _layer_hash(lop) -> Optional[str]:
    layer = lop.activeLayer()
    if layer is None:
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
        try:
            parm = node.parm(name)
            if parm is None:
                tup = node.parmTuple(name)
                parm = tup[0] if tup is not None and len(tup) else None
            if parm is None:
                continue
            if parm.isDisabled() is True:
                out.append({"parm": name, "state": "disabled"})
            elif parm.isHidden() is True:
                out.append({"parm": name, "state": "hidden"})
        except Exception as exc:  # noqa: BLE001 -- observation only
            _log.debug("stage_noop: %s", exc)
    return out


def warning(before: Optional[str], after: Optional[str],
            inactive: List[Dict[str, str]]) -> Optional[Dict[str, Any]]:
    """The model-visible ``noop_warning`` block, or None when nothing to say."""
    notes: List[str] = []
    if inactive:
        for entry in inactive:
            notes.append(INACTIVE_NOTE % (entry["parm"], entry["state"]))
    stage_unchanged = bool(before) and bool(after) and before == after
    if stage_unchanged:
        notes.append(STAGE_UNCHANGED_NOTE)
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
