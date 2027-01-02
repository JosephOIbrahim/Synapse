"""Take back what SYNAPSE set, and leave everything the artist did since alone.

``plan(hou, node, window, now)`` only reads and says what would change. ``do(plan, hou)`` does that, as one
undo step, and changes nothing when the scene has moved on in between.

A setting is unwound from its newest record: only while what is typed now is what that record says SYNAPSE
typed, and only records this computer's log vouches for. So a value typed since is never replaced. A node SYNAPSE
made stays, with the settings it was made with: other work may hang on it.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from ..core import undo_record
from ..core.errors import SynapseUserError
from . import capture, ledger, read, record

_log = logging.getLogger(__name__)

REQUEST, TODAY, ALL, OPENED = "request", "today", "all", "opened"      # OPENED: since this scene was opened
WINDOWS = (REQUEST, TODAY, OPENED, ALL)
UNDO_LABEL = "SYNAPSE: take back changes"


@dataclass
class Item:
    """One setting to put back."""
    path: str
    setting: str
    label: str
    now: Dict[str, Any]             # what is typed, as record.typed gives it
    then: Dict[str, Any]            # what goes back
    ids: Tuple[str, ...]            # the records this unwinds
    ours: Optional[Dict[str, Any]] = None       # what SYNAPSE set, when somebody typed ``now`` after it


@dataclass
class Plan:
    window: str
    node: str = ""
    items: List[Item] = field(default_factory=list)
    left: List[Tuple[str, str]] = field(default_factory=list)      # (node/setting, why it stays)
    steps: int = 0                  # what SYNAPSE ran and didn't itemise
    mine: List[Item] = field(default_factory=list)      # OPENED: changed after SYNAPSE, so each needs a yes of its own


# -- what would change -----------------------------------------------------------------------------

def plan(hou: Any, node: Any = None, window: str = ALL, now: Optional[datetime] = None) -> Plan:
    """``node`` None: the whole scene. Reads only."""
    if window not in WINDOWS:
        raise ValueError("window must be one of %s" % ", ".join(WINDOWS))
    ctx = read._Scene(hou, now)
    steps = ctx.steps if window != OPENED else ctx.waiting + sum(
        line.get("kind") == "step" and bool(line.get("run")) and line.get("run") == capture.run() for line in ctx.lines)
    out = Plan(window, node.path() if node is not None else "", steps=steps)
    lines = [ln for ln in ctx.lines if ln.get("kind") == "change"]
    wanted = _wanted(ctx, lines, window)
    for home in [node] if node is not None else _homes(ctx, [ln for ln in lines if ln["id"] in wanted], out):
        _plan_node(ctx, home, wanted, out)
    made = {path for path, why in out.left if why == _MADE}
    out.left[:] = [(path, why) for path, why in out.left        # a setup is one line, not one a node
                   if why != _MADE or not any(path.startswith(above + "/") for above in made)]
    return out


_MADE = "SYNAPSE made it, and other work may use it. Delete it by hand if you don't want it"


def _wanted(ctx: Any, lines: list, window: str) -> set:
    """The ids of the records in the window."""
    if window == REQUEST and lines:
        last = lines[-1]
        lines = [ln for ln in lines if ln is last or last.get("request") and ln.get("request") == last["request"]]
    elif window == OPENED:
        lines = [ln for ln in lines if ln.get("run") and ln.get("run") == capture.run()]
    elif window == TODAY:
        today = (ctx.now or datetime.now()).date()
        at = {ln["id"]: read._moment((ln.get("when") or ""), ctx.now) for ln in lines}
        lines = [ln for ln in lines if at[ln["id"]] is not None and at[ln["id"]].date() == today]
    return {ln["id"] for ln in lines}


def _homes(ctx: Any, lines: list, out: Plan) -> list:
    """The nodes these lines of the log are about."""
    found = {}
    for line in lines:
        session = capture.home(line)
        node = ctx.hou.nodeBySessionId(session) if session is not None else ctx.hou.node(line.get("path") or "")
        if node is not None:
            found.setdefault(node.path(), node)
        elif line["id"] not in ctx.back:
            out.left.append((line.get("path") or "", "it was deleted or renamed"))
    out.left[:] = dict.fromkeys(out.left)
    if out.window == ALL:           # and the ones with records from elsewhere, to name them
        for node in ctx.hou.node("/").allSubChildren(True, False):
            if node.userData(record.KEY):
                found.setdefault(node.path(), node)
    return list(found.values())


def _plan_node(ctx: Any, node: Any, wanted: set, out: Plan) -> None:
    held = ctx.held(node)
    if out.window == ALL:
        wanted = wanted | {change["id"] for change in held["changes"] if change["id"] not in ctx.place}
    names = {name for change in held["changes"] if change["id"] in wanted and not change.get("made") for name in change["set"]}
    fell = _fell_off(ctx, node, held)
    names |= {name for line in fell if line["id"] in wanted for name in line["states"]}
    shut = _shut(node)
    made = next((change for change in held["changes"] if change["id"] in wanted and change.get("made")), None)
    if made is not None:
        sure = read._line(ctx, made, node)[0] is not None
        out.left.append((node.path(), _MADE if sure
                         else "a record says SYNAPSE made it, and I can't check that here"))
    for name in sorted(names):
        parm = node.parm(name)
        where = "%s/%s" % (node.path(), name)
        why = "that setting is gone" if parm is None else shut
        if not why:
            item, why = _unwind(ctx, node, parm, held["changes"], wanted, fell)
            if out.window == OPENED and why == _SINCE:
                mine, why = _unwind(ctx, node, parm, held["changes"], wanted, fell, past=True)     # "": the artist put it back
                if mine is not None:
                    out.mine.append(mine)
            if item is not None:
                out.items.append(item)
        if why:
            out.left.append((where, why))
    for change in held["changes"]:      # written with the value they had, so there is nothing to put back
        same = (ledger.check(change) or {}).get("same") if change["id"] in wanted else None
        for name, then in (same or {}).items():
            parm = node.parm(name)
            if name not in names and parm is not None and record.fingerprint(record.typed(parm, ctx.hou)) != record.fingerprint(then):
                out.left.append(("%s/%s" % (node.path(), name), "it was changed since"))


def _shut(node: Any) -> str:
    """The same check a deep edit makes before it writes."""
    from ..server import deep_hands
    return "it is inside a locked asset" if deep_hands.is_shut(node) else ""


_SINCE = "it was changed since"
_LOST = "SYNAPSE changed this node more often than the node keeps records for, and the log doesn't show the value before"


def _fell_off(ctx: Any, node: Any, held: dict) -> list:
    """The log's lines about this node whose records it no longer holds (record.MOST_CHANGES), the oldest first. Edits the
    artist undid in Houdini are among them: undoing takes the record away, and leaves the log's line."""
    if not held["dropped"]:
        return []
    there = {change["id"] for change in held["changes"]}
    first = min((ctx.place[id_] for id_ in there if id_ in ctx.place), default=len(ctx.lines))
    return [ln for ln in ctx.lines[:first] if ln.get("kind") == "change" and not ln.get("made") and ln["id"] not in ctx.back
            and isinstance(ln.get("states"), dict) and ctx.about(ln, node)]


def _further(ctx: Any, node: Any, name: str, at: dict, fell: list, wanted: set) -> Tuple[Optional[dict], list]:
    """Unwind on past the node's oldest record, by the log: ``(the value before, the lines' ids)``, or None for the value
    when the lines can be read in more than one way."""
    ids: list = []
    lines = [ln for ln in fell if name in ln["states"]]
    if lines and (ctx.doubtful or not ctx.whole or not all(ctx.same(ln, node) for ln in lines)):
        return None, []
    odd = False                                     # a line that doesn't lead here: undone since, or somebody typed in between
    for line in reversed(lines):
        state = line["states"][name]
        old, new, here = (record.fingerprint(s) for s in (state["old"], state["new"], at))
        if new == here:
            if odd:
                return None, []
            if line["id"] not in wanted:
                break
            at = state["old"]
            ids.append(line["id"])
        else:
            odd = old != here                       # from here on and back: the lines in between were undone
    return at, ids


def _unwind(ctx: Any, node: Any, parm: Any, changes: list, wanted: set, fell: list = (), past: bool = False) -> Tuple[Optional[Item], str]:
    """``past``: go on from what SYNAPSE set last, although something else is typed now."""
    name = parm.name()
    if not read.walk.readable(parm):
        return None, "it can't be read without a cook"
    now = at = record.typed(parm, ctx.hou)
    born = {line.get("request") for line in (ledger.check(c) for c in changes if c.get("made")) if line} - {""}
    ids, why, ours = [], "", None
    for i, change in reversed(list(enumerate(changes))):
        if name not in change["set"]:
            continue
        if change["id"] not in wanted or change.get("made"):
            break
        line, seen = read._line(ctx, change, node)
        if line is None:
            why = seen.why % "set it"
            break
        if line.get("request") in born and not any(name in c["set"] for c in changes[:i]):
            why = "SYNAPSE set it while making the node" if not ids else ""
            break
        state = line["states"][name]
        if state["new"].get("take", "") != at.get("take", ""):
            why = "it was set on another take" if not ids else ""
            break
        if past and ours is None:
            ours = at = state["new"]
        if record.fingerprint(state["new"]) != record.fingerprint(at):
            why = _SINCE if not ids else ""     # further down, somebody typed in between
            break
        at = state["old"]
        ids.append(change["id"])
    else:
        if fell and not (past and ours is None):
            at, more = _further(ctx, node, name, at, fell, wanted)
            if at is None or not ids and not more:
                return None, _LOST
            ids += more
    if not ids:
        return None, why or _SINCE
    if record.fingerprint(at) == record.fingerprint(now):
        return None, ""             # SYNAPSE's edits cancel out
    refused = _cannot(parm, now) or _cannot(parm, at)
    return (None, refused) if refused else (Item(node.path(), name, read.label(parm), now, at, tuple(ids), ours), "")


def _cannot(parm: Any, state: Dict[str, Any]) -> str:
    keys = state.get("keys") or []
    if state.get("opaque"):
        return "it is a ramp or a block of data"
    if keys and not _one_expression(keys, state.get("code")):
        return "it is animated"     # the log holds the keys' values, not their slopes
    if parm.isLocked():
        return "it is locked"
    return ""


def _one_expression(keys: list, code: Any) -> bool:
    """A typed expression is one key without a value. "bezier()" and its like shape a key's own value."""
    return bool(code) and len(keys) == 1 and (len(keys[0]) == 3 or keys[0][1] is None) and not re.fullmatch(r"\s*\w+\(\)\s*", code[0])


# -- doing it ----------------------------------------------------------------------------------------

def do(wanted: Plan, hou: Any) -> Tuple[List[Item], List[Tuple[str, str]]]:
    """``(what was put back, [(setting, why it wasn't)])``. Raises SynapseUserError, with nothing changed,
    when the scene isn't what the plan was made on."""
    capture.watch(hou)
    parms = []
    for item in wanted.items:
        node = hou.node(item.path)
        parm = node.parm(item.setting) if node is not None else None
        if parm is None or _shut(node) or record.fingerprint(record.typed(parm, hou)) != record.fingerprint(item.now):
            raise SynapseUserError("%s on %s changed after the list was made. Nothing was taken back. Ask again for a new list."
                                   % (item.label, item.path))
        parms.append((node, parm, item))
    done, left = [], []
    with undo_record.build(UNDO_LABEL, hou.undos):
        for node, parm, item in parms:
            try:
                _put(parm, item.then, hou)
                done.append(item)
            except Exception:  # noqa: BLE001 -- this one gets its value back, and is named
                _log.debug("take back: %s/%s", item.path, item.setting, exc_info=True)
                left.append(("%s/%s" % (item.path, item.setting), _undo_one(parm, item, hou)))
        for path in dict.fromkeys(item.path for item in done):
            _forget(hou.node(path), [i for i in done if i.path == path], hou)
    return done, left


def _undo_one(parm: Any, item: Item, hou: Any) -> str:
    try:
        _put(parm, item.now, hou)
        return "Houdini didn't take the old value, so it was left as it was"
    except Exception:  # noqa: BLE001
        _log.warning("take back: a setting was left in between", exc_info=True)
        return "Houdini didn't take the old value. Check it, or press Undo"


def _put(parm: Any, state: Dict[str, Any], hou: Any) -> None:
    """Type ``state`` again, and check that it is what the setting now holds."""
    if parm.keyframes():
        parm.deleteAllKeyframes()
    if state.get("keys"):
        code, language = state["code"]
        parm.setExpression(code, hou.exprLanguage.Python if "Python" in language else hou.exprLanguage.Hscript)
    else:
        parm.set(state["raw"])
        if record.fingerprint(record.typed(parm, hou)) != record.fingerprint(state) and isinstance(state["raw"], int):
            parm.set(parm.menuItems()[state["raw"]])        # a menu whose names are numbers takes the name
    if record.fingerprint(record.typed(parm, hou)) != record.fingerprint(state):
        raise ValueError("%s reads back as something else" % parm.path())


def _forget(node: Any, items: List[Item], hou: Any) -> None:
    """The records of what was taken back go. One that also holds other settings is written again without these."""
    gone = {(id_, item.setting) for item in items for id_ in item.ids}
    try:
        scene, changes = record.scene(hou)["id"], []
        for change in record.load(node)["changes"]:
            rest = {name: pair for name, pair in change["set"].items() if (change["id"], name) not in gone}
            if len(rest) == len(change["set"]):
                changes.append(change)
            elif rest or change.get("same"):
                changes.append(_again(change, rest))
        ledger.write(scene, "back", when=capture.now(), path=node.path(), session=node.sessionId(), run=capture.run(),
                     ids=sorted({id_ for id_, _ in gone}), settings=sorted({name for _, name in gone}))
        record.put(node, changes)
        capture.tally(hou, scene)
    except Exception:  # noqa: BLE001 -- the values are back; a record too many reads as "changed since"
        _log.warning("touched: the record of a change that was taken back stays", exc_info=True)


def _again(change: dict, rest: dict) -> dict:
    line = ledger.check(change)
    new = {**change, "id": record.new_id(), "set": rest}
    kept = {k: v for k, v in line.items() if k not in ("kind", "before", "hash", "log")}
    ledger.write(change["scene"], "change", **{**kept, "id": new["id"], "record": record.digest(new),
                                               "states": {name: line["states"][name] for name in rest}})
    return new
