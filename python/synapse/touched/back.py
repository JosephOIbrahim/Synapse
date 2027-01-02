"""Take back what SYNAPSE set, and leave everything the artist did since alone.

``plan(hou, node, window, now)`` only reads and says what would change. ``do(plan, hou)`` does that, as one
undo step, and changes nothing when the scene has moved on in between.

A setting is unwound from its newest record: only while what is typed now is what that record says SYNAPSE
typed, and only records this computer's log vouches for. So a value typed since is never replaced. A node SYNAPSE
made stays, with the settings it was made with: other work may hang on it. Only for everything since the scene was
opened (OPENED), the nodes, wires and flags that wiring.py vouches for go back too, in the same undo step.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from ..core import undo_record
from ..core.errors import SynapseUserError
from . import capture, ledger, read, record, wiring

_log = logging.getLogger(__name__)

REQUEST, TODAY, ALL, OPENED = "request", "today", "all", "opened"      # OPENED: since this scene was opened
WINDOWS = (REQUEST, TODAY, OPENED, ALL)
UNDO_LABEL = undo_record.PUT_BACK


@dataclass
class Item:
    """One setting to put back."""
    path: str
    setting: str
    label: str
    now: Dict[str, Any]             # what is typed, as record.typed gives it
    then: Dict[str, Any]            # what goes back
    ids: Tuple[str, ...]            # the records this unwinds
    ours: Optional[Dict[str, Any]] = None       # what SYNAPSE set, when ``now`` came after it
    sure: bool = True               # False: the log can be read in more than one way, so it is asked about by itself


@dataclass
class Plan:
    window: str
    node: str = ""
    items: List[Item] = field(default_factory=list)
    left: List[Tuple[str, str]] = field(default_factory=list)      # (node/setting, why it stays)
    steps: int = 0                  # what SYNAPSE ran and didn't itemise
    mine: List[Item] = field(default_factory=list)      # OPENED: changed after SYNAPSE, so each needs a yes of its own
    rest: wiring.Plan = field(default_factory=wiring.Plan)      # OPENED: nodes, wires and flags

    @property
    def any(self) -> bool:
        return bool(self.items or self.rest.backs or self.rest.nodes)


_WIRES_ONLY = ("connect_nodes",)        # the wires are followed (touched/wiring.py), and no setting changes


# -- what would change -----------------------------------------------------------------------------

def plan(hou: Any, node: Any = None, window: str = ALL, now: Optional[datetime] = None) -> Plan:
    """``node`` None: the whole scene. Reads only."""
    if window not in WINDOWS:
        raise ValueError("window must be one of %s" % ", ".join(WINDOWS))
    ctx = read._Scene(hou, now)
    steps = ctx.steps if window != OPENED else capture.unlogged(hou, _WIRES_ONLY) + sum(
        line.get("kind") == "step" and line.get("tool") not in _WIRES_ONLY and bool(line.get("run")) and line.get("run") == capture.run() for line in ctx.lines)
    out = Plan(window, node.path() if node is not None else "", steps=steps)
    lines = [ln for ln in ctx.lines if ln.get("kind") == "change"]
    wanted = _wanted(ctx, lines, window)
    for home in [node] if node is not None else _homes(ctx, [ln for ln in lines if ln["id"] in wanted], out):
        _plan_node(ctx, home, wanted, out)
    if window == OPENED and node is None:
        _join(out, hou)
    made = {path for path, why in out.left if why == _MADE}
    out.left[:] = [(path, why) for path, why in out.left        # a setup is one line, not one a node
                   if why != _MADE or not any(path.startswith(above + "/") for above in made)]
    return out


def _join(out: Plan, hou: Any) -> None:
    """What wiring.py can take back goes along. A node that goes takes its settings with it, and one that stays has
    wiring's reason."""
    out.rest = rest = wiring.plan(hou, out.items)
    goes = {path for path, _ in rest.nodes}

    def inside(path, among):
        return any(path == above or path.startswith(above + "/") for above in among)
    out.items[:] = [i for i in out.items if not inside(i.path, goes)]
    out.mine[:] = [i for i in out.mine if not inside(i.path, goes)]
    out.left[:] = [(path, why) for path, why in out.left
                   if not inside(path, goes) and not (why == _MADE and inside(path, rest.made))] + rest.left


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
        elif line["id"] not in ctx.back and out.window != OPENED:       # there it is gone for sure, so nothing of it stays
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
    fell = _fallen(ctx, node, held)
    names |= {name for line in fell.lines if line["id"] in wanted and not line.get("made") for name in line["states"]}
    shut = _shut(node)
    made = next((change for change in (*held["changes"], *fell.lines) if change["id"] in wanted and change.get("made")), None)
    if made is not None:
        sure = ctx.same(made, node) if "states" in made else read._line(ctx, made, node)[0] is not None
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
            if item is not None and item.sure:
                out.items.append(item)
            elif item is not None and out.window == OPENED:
                out.mine.append(item)
            elif item is not None:
                why = _LOST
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
_LOST = "SYNAPSE changed this node more often than the node keeps records for, and the log doesn't show for sure what was there before"


@dataclass
class _Fallen:
    """What the log still has of this node from before its oldest record (record.MOST_CHANGES), the oldest first."""
    lines: list
    whole: bool                     # no line is missing, by the node's own count
    sure: bool                      # and none is there too many: undoing in Houdini takes the record, and leaves the line
    hazy: set                       # settings taken back with nothing on the node to show whether that was undone


def _fallen(ctx: Any, node: Any, held: dict) -> _Fallen:
    if not held["dropped"]:
        return _Fallen([], True, True, set())
    there = {change["id"] for change in held["changes"]}
    first = min((ctx.place[id_] for id_ in there if id_ in ctx.place), default=len(ctx.lines))
    lines = [ln for ln in ctx.lines if ln.get("kind") == "change" and ctx.place[ln["id"]] < first and ctx.about(ln, node)
             and isinstance(ln.get("states"), dict)]
    taken, off, hazy, doubt = set(), set(), set(), False
    for line in ctx.lines:
        if line.get("kind") != "back" or line.get("path") != node.path() and line.get("session") != node.sessionId():
            continue
        if "gone" not in line or not line.get("held"):
            hazy |= set(line.get("settings") or ())
        elif line.get("dropped") != held["dropped"]:
            doubt = True                            # if it was undone, the records it took came back and may have dropped out since
        elif not there & set(line["held"]):         # else Houdini's undo brought the records back
            off |= set(line["held"])
            taken |= {(id_, name) for id_, name in line["gone"]}
    lines = [ln for ln in lines if ln["id"] not in off]
    count = len(lines)
    lines = [{**ln, "states": {n: s for n, s in ln["states"].items() if (ln["id"], n) not in taken}} for ln in lines]
    whole = ctx.whole and not ctx.doubtful and count >= held["dropped"]
    return _Fallen(lines, whole, whole and not doubt and count == held["dropped"], hazy)


def _unwind(ctx: Any, node: Any, parm: Any, changes: list, wanted: set, fell: _Fallen, past: bool = False) -> Tuple[Optional[Item], str]:
    """``past``: go on from what SYNAPSE set last, although something else is typed now."""
    name = parm.name()
    if not read.walk.readable(parm):
        return None, "it can't be read without a cook"
    now = at = record.typed(parm, ctx.hou)
    born = {line.get("request") for line in (*(ledger.check(c) for c in changes if c.get("made")), *(ln for ln in fell.lines if ln.get("made")))
            if line} - {""}
    old = [line for line in fell.lines if name in line["states"]]
    chain = [(line, True) for line in old] + [(change, False) for change in changes if name in change["set"]]
    sure = fell.sure or fell.whole and not old and name not in fell.hazy
    ids, why, ours = [], "", None
    for i, (change, fallen) in reversed(list(enumerate(chain))):
        if change["id"] not in wanted or change.get("made"):
            break
        line, seen = (change, None) if fallen else read._line(ctx, change, node)
        if line is None:
            why = seen.why % "set it"
            break
        if fallen and not ctx.same(line, node):
            sure = False
            break
        if line.get("request") in born and not i:
            why = "SYNAPSE set it while making the node" if not ids else ""
            break
        state = line["states"][name]
        if state["new"].get("take", "") != at.get("take", ""):
            why = "it was set on another take" if not ids else ""
            break
        if past and ours is None:
            ours = at = state["new"]
        if record.fingerprint(state["new"]) != record.fingerprint(at):
            if fallen and not sure:
                continue            # perhaps a line that was undone: what goes back then is asked about, never just done
            why = _SINCE if not ids else ""     # further down, somebody typed in between
            break
        at = state["old"]
        ids.append(change["id"])
    sure = sure and (fell.sure or name not in fell.hazy)
    if not ids:
        return None, why or _SINCE
    if record.fingerprint(at) == record.fingerprint(now):
        return None, ""             # SYNAPSE's edits cancel out
    refused = _cannot(parm, now) or _cannot(parm, at)
    return (None, refused) if refused else (Item(node.path(), name, read.label(parm), now, at, tuple(ids), ours, sure), "")


def unlike(hou: Any) -> Tuple[int, List[Item]]:
    """After SYNAPSE's steps were undone: ``(settings its records name since the opening, those that hold none of the values
    from before one of its edits)``. A node that edits itself while Houdini undoes leaves such a value, and no undo step."""
    first: Dict[Any, list] = {}
    here = record.scene(hou)
    for line in ledger.lines(here["id"]) if here else ():
        if line.get("kind") == "change" and not line.get("made") and line.get("run") and line.get("run") == capture.run():
            for name, state in (line.get("states") or {}).items():
                first.setdefault((line.get("session"), name), []).append(state["old"])
    count, out = 0, []
    for (session, name), olds in first.items():
        node = hou.nodeBySessionId(session)
        parm = node.parm(name) if node is not None else None
        if parm is None or not read.walk.readable(parm):
            continue
        now = record.typed(parm, hou)
        count += 1
        if record.fingerprint(now) not in [record.fingerprint(old) for old in olds]:
            out.append(Item(node.path(), name, read.label(parm), now, olds[0], ()))
    return count, out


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
    more = bool(wanted.rest.backs or wanted.rest.nodes)
    if more and not _same(wiring.plan(hou, wanted.items), wanted.rest):
        raise SynapseUserError("The nodes or wires changed after the list was made. Nothing was taken back. Ask again for a new list.")
    before = undo_record.labels(hou.undos)
    done, left = [], []
    try:
        with undo_record.build(UNDO_LABEL, hou.undos):
            for node, parm, item in parms:
                try:
                    _put(parm, item.then, hou)
                    done.append(item)
                except Exception:  # noqa: BLE001 -- this one gets its value back, and is named
                    _log.debug("take back: %s/%s", item.path, item.setting, exc_info=True)
                    left.append(("%s/%s" % (item.path, item.setting), _undo_one(parm, item, hou)))
            if more and left and not _same(wiring.plan(hou, done), wanted.rest):
                left.append(("The nodes, wires and flags", "one of them is used by a setting that didn't go back"))
                wanted.rest = wiring.Plan()
            elif more:
                _rest(wanted.rest, hou)
            for path in dict.fromkeys(item.path for item in done):
                _forget(hou.node(path), [i for i in done if i.path == path], hou)
    except _Unlike as exc:
        raise SynapseUserError(_all_back(hou, before)) from exc
    return done, left


class _Unlike(Exception):
    """The scene didn't become what the list says."""


def _same(a: wiring.Plan, b: wiring.Plan) -> bool:
    return a.backs == b.backs and a.nodes == b.nodes and a.along == b.along


def _rest(rest: wiring.Plan, hou: Any) -> None:
    try:
        wiring.do(rest, hou)
    except Exception as exc:  # noqa: BLE001 -- all of it is undone then
        _log.warning("take back: the nodes and wires didn't go back as planned", exc_info=True)
        raise _Unlike() from exc


def _all_back(hou: Any, before: Any) -> str:
    """Undo the step that went wrong, only if it is the newest one. Says what is so now."""
    try:
        now = undo_record.labels(hou.undos)
        if now is not None and now == before:
            return "Houdini didn't take it back the way the list said. Nothing was taken back."
        if now is not None and before is not None and now[1:] == before[:len(now) - 1] and undo_record.plain(now[0]) == UNDO_LABEL:
            hou.undos.performUndo()
            if undo_record.labels(hou.undos) == now[1:]:
                return "Houdini didn't take it back the way the list said, so SYNAPSE undid that step. Nothing was taken back."
    except Exception:  # noqa: BLE001 -- the artist is told to do it
        _log.warning("take back: the step could not be undone", exc_info=True)
    return "Houdini didn't take it back the way the list said. Press Edit > Undo once in Houdini to get the scene from before this."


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
        scene, changes, held = record.scene(hou)["id"], [], []
        for change in record.load(node)["changes"]:
            rest = {name: pair for name, pair in change["set"].items() if (change["id"], name) not in gone}
            if len(rest) == len(change["set"]):
                changes.append(change)
                continue
            held.append(change["id"])
            if rest or change.get("same"):
                changes.append(_again(change, rest))
        ledger.write(scene, "back", when=capture.now(), path=node.path(), session=node.sessionId(), run=capture.run(),
                     ids=sorted({id_ for id_, _ in gone}), held=held, gone=sorted(gone), dropped=record.load(node)["dropped"],
                     settings=sorted({name for _, name in gone}))
        record.put(node, changes)
        capture.tally(hou, scene)
    except Exception:  # noqa: BLE001 -- the values are back; a record too many reads as "changed since"
        _log.warning("touched: the record of a change that was taken back stays", exc_info=True)


def _again(change: dict, rest: dict) -> dict:
    line = ledger.check(change)
    new = {**change, "id": record.new_id(), "set": rest}
    kept = {k: v for k, v in line.items() if k not in ("kind", "before", "hash", "log")}
    ledger.write(change["scene"], "change", **{**kept, "id": new["id"], "of": change["id"], "record": record.digest(new),
                                               "states": {name: line["states"][name] for name in rest}})
    return new
