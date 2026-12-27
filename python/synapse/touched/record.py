"""The change record: what goes on a node, and what never does.

A record is JSON in one user-data entry (:data:`KEY`) on the node that was changed. It leaves the
building with the .hip, so it holds only what a stranger may read: when, which SYNAPSE tool, a local
or a cloud model, the setting's own name, and numbers. Text values, paths, the artist's words, the
model's name, node paths, user and computer names stay in this computer's log (:mod:`.ledger`).

    {"v": 1, "dropped": 0, "changes": [{"id", "scene", "when", "tool", "by": "local"|"cloud"|"",
                                        "made": bool, "set": {setting: [old, new]}}]}

A value that isn't a plain number is :data:`HELD_BACK`. The newest change is last. A change can also
have ``"same": [settings]``: written, but with the value they already had.

A record alone proves nothing, because anyone can type user data. ``ledger.check`` says whether this
computer wrote it.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from typing import Any, Dict, List, Optional

KEY = "synapse_touched"             # on a changed node
SCENE_KEY = "synapse_scene"         # on the root: {"id", "since", "logs": {a log's random id: its lines}, "merged"}
HELD_BACK = "not copied"
MOST_CHANGES = 60
MOST_CHARS = 400_000                # a longer entry isn't ours to parse
READ_ERRORS = (RuntimeError, AttributeError, TypeError, ValueError, LookupError)
_ID = re.compile(r"[0-9a-f]{32}")


def new_id() -> str:
    return uuid.uuid4().hex


def digest(thing: Any) -> str:
    return hashlib.sha256(json.dumps(thing, sort_keys=True, ensure_ascii=True, default=str).encode()).hexdigest()


# -- what is typed in a setting ------------------------------------------------------------------

def typed(parm: Any, hou: Any = None) -> Dict[str, Any]:
    """What the artist would find typed in the setting, not what it works out to. For this computer
    only: it can hold paths. Raises when the setting can't be read."""
    # Houdini's own errors aren't RuntimeErrors: a plain number key raises one for its expression.
    own = getattr(hou, "Error", None)
    errors = READ_ERRORS + ((own,) if isinstance(own, type) else ())
    keys = []
    for key in parm.keyframes():
        try:
            keys.append([key.frame(), key.expression(), str(key.expressionLanguage())])
        except errors:
            keys.append([key.frame(), _number(key.value())])
    out: Dict[str, Any] = {"keys": keys}
    if keys:
        try:
            out["code"] = [parm.expression(), str(parm.expressionLanguage())]
        except errors:
            out["code"] = None
    try:
        # What was typed is the keys, and working them out could cook. A string is read before eval,
        # which would run what is in its backticks.
        value = None if keys else parm.unexpandedString()
    except errors:
        value = parm.eval()  # noqa: S307 -- hou.Parm.eval, not the builtin
    if keys:
        out["raw"] = None
    elif isinstance(value, (str, bool, int, float)):
        out["raw"] = _number(value)
    else:                           # a ramp or a data block
        out["raw"] = digest(_ramp(value))
        out["opaque"] = True
    take = _take(hou)
    if take:
        out["take"] = take
    return out


def _number(value: Any) -> Any:
    return repr(value) if isinstance(value, float) and not math.isfinite(value) else value


def _ramp(value: Any) -> Any:
    try:
        return [str(value.basis()), list(value.keys()), list(value.values())]
    except READ_ERRORS:
        return str(value)


def _take(hou: Any) -> str:
    """The take the scene is on, or "" for the main one or when it can't be read."""
    try:
        here = hou.takes.currentTake()
        return "" if here.path() == hou.takes.rootTake().path() else here.path()
    except READ_ERRORS:
        return ""


def fingerprint(state: Dict[str, Any]) -> str:
    return digest(state)


def shown(state: Dict[str, Any]) -> Any:
    """The part of a typed state that may go on the node: a plain number, or :data:`HELD_BACK`."""
    raw = state.get("raw")
    plain = isinstance(raw, (bool, int, float)) and not state.get("keys") and not state.get("opaque")
    return raw if plain else HELD_BACK


# -- on the node ----------------------------------------------------------------------------------

def load(node: Any) -> Dict[str, Any]:
    """The node's records, newest last. ``{"changes": [], ...}`` when there are none, and
    ``"unreadable": True`` when something is there that isn't a record of ours."""
    empty = {"v": 1, "dropped": 0, "changes": []}
    text = node.userData(KEY)
    if not text:
        return empty
    try:
        held = json.loads(text) if len(text) <= MOST_CHARS else None
        good = isinstance(held, dict) and held.get("v") == 1 and isinstance(held.get("changes"), list) \
            and all(_well_formed(c) for c in held["changes"])
        dropped = int(held.get("dropped") or 0) if good else 0
    except (ValueError, TypeError, OverflowError, RecursionError):
        good = False
    return {"v": 1, "dropped": max(dropped, 0), "changes": held["changes"]} if good else {**empty, "unreadable": True}


def _well_formed(change: Any) -> bool:
    return (isinstance(change, dict) and all(isinstance(change.get(k), str) for k in ("id", "scene", "when", "tool", "by"))
            and _ID.fullmatch(change["id"]) is not None and isinstance(change.get("set"), dict)
            and all(isinstance(v, list) and len(v) == 2 for v in change["set"].values())
            and isinstance(change.get("same", []), list))


def add(node: Any, change: Dict[str, Any]) -> None:
    """Put ``change`` last. Older ones go first when there are too many; how many went is kept."""
    held = load(node)
    changes: List[Dict[str, Any]] = [*held["changes"], change]
    gone = max(len(changes) - MOST_CHANGES, 0)
    _write(node, held["dropped"] + gone, changes[gone:])


def put(node: Any, changes: List[Dict[str, Any]]) -> None:
    """These records in place of the ones the node has; none at all takes the entry away."""
    dropped = load(node)["dropped"]
    if changes or dropped:
        _write(node, dropped, changes)
    else:
        node.destroyUserData(KEY)


def renamed_scene(node: Any, scene: str, other: str) -> None:
    """The node's records of ``scene`` are about ``other`` from now on."""
    held = load(node)
    if any(change["scene"] == scene for change in held["changes"]):
        _write(node, held["dropped"], [{**c, "scene": other} if c["scene"] == scene else c for c in held["changes"]])


def _write(node: Any, dropped: int, changes: List[Dict[str, Any]]) -> None:
    node.setUserData(KEY, json.dumps({"v": 1, "dropped": dropped, "changes": changes}, sort_keys=True))


# -- the scene ------------------------------------------------------------------------------------

def scene(hou: Any) -> Optional[Dict[str, Any]]:
    """``{"id", "since", "logs"}`` of the open scene, or None when SYNAPSE hasn't recorded in it."""
    try:
        held = json.loads(hou.node("/").userData(SCENE_KEY) or "null")
    except READ_ERRORS:
        return None
    if isinstance(held, dict) and isinstance(held.get("id"), str) and _ID.fullmatch(held["id"]):
        logs = held.get("logs") if isinstance(held.get("logs"), dict) else {}
        return {"id": held["id"], "since": str(held.get("since") or "")[:20],
                "logs": {k: n for k, n in logs.items() if _ID.fullmatch(k) and type(n) is int},
                **({"merged": True} if held.get("merged") else {})}
    return None


def stamp(hou: Any, when: str) -> Dict[str, Any]:
    """The scene's id, made on the first record. It is kept out of Undo, so undoing the first edit
    doesn't make a new scene of it."""
    here = scene(hou)
    if here is None:
        here = {"id": new_id(), "since": when, "logs": {}}
        _put_scene(hou, here)
    return here


def merged(hou: Any, was: Optional[Dict[str, Any]], when: str) -> Dict[str, Any]:
    """Another scene's nodes came in, and with them, perhaps, that scene's stamp in place of this one's.
    ``was``: this scene's own stamp, or None when it had none or isn't known: then it gets a new one. So a
    record that came along names another scene, and this scene's edits never go in the other one's log."""
    here = {**(was or {"id": new_id(), "since": when, "logs": {}}), "merged": True}
    _put_scene(hou, here)
    return here


def tally(hou: Any, log: str, lines: int) -> None:
    """Note on the scene that ``log`` had this many lines when it was last written for it."""
    here = scene(hou)
    if here is not None and log:
        if lines <= here["logs"].get(log, 0):       # it went further once, and what it lost stays lost
            here["logs"][new_id()] = 0
        here["logs"][log] = lines
        _put_scene(hou, here)


def _put_scene(hou: Any, here: Dict[str, Any]) -> None:
    with hou.undos.disabler():
        hou.node("/").setUserData(SCENE_KEY, json.dumps(here, sort_keys=True))
