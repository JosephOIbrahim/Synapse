"""A careful answer to "who touched this?", from the record on the node and this computer's log.

``who(node, setting, hou, now)`` -> :class:`Touched`. It reads only: no cook, no undo step.

The worst mistake here is a wrong author, so "SYNAPSE set" is said only when the record on the node, this
scene's id, this computer's log and the node itself all agree. Whatever else is found gets the careful
sentence. Nothing typed into a record is ever said back: only numbers, and the names the scene gives.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple

from ..dive import walk
from ..dive.facts import Budget
from . import capture, ledger, record

_log = logging.getLogger(__name__)

SYNAPSE_HOLDS = "synapse_holds"
CHANGED_SINCE = "changed_since"
UNCHECKED_RECORD = "unchecked_record"
CANNOT_TELL = "cannot_tell"
NOT_RECORDED_WITH_CAVEAT = "not_recorded_with_caveat"
NOT_RECORDED = "not_recorded"

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MOST_ROWS, _NAMED = 40, 3
_UPSTREAM_NODES, _UPSTREAM_SECONDS = 300, 2.0


@dataclass(frozen=True)
class Row:
    path: str                       # the node that holds the setting
    setting: str
    label: str                      # what the parameter pane calls it
    verdict: str
    old: str = ""
    new: str = ""
    when: str = ""


@dataclass(frozen=True)
class Touched:
    verdict: str
    says: str
    rows: Tuple[Row, ...] = ()
    steps: int = 0                  # steps of this scene that weren't itemised
    path: str = ""
    unknown: Tuple[str, ...] = ()
    upstream: str = ""

    @property
    def state(self) -> str:         # what a dive reply calls it
        return self.verdict


# -- words ----------------------------------------------------------------------------------------

def safe(text: Any, most: int = 80) -> str:
    """A name fit to print: one line, and nothing a card or a chat would read as markup."""
    text = "".join(c if c.isprintable() else " " for c in str(text)[:most * 4])
    return " ".join(re.sub(r"[<>`\[\]|*\\]", "", text).split())[:most] or "?"


def _value(value: Any) -> str:
    """A number from a record, short. Anything else was never copied, and is not echoed."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError:
            return record.HELD_BACK
        if math.isfinite(number):
            return str(int(number)) if number == int(number) and abs(number) < 1e15 else "%.6g" % number
    return record.HELD_BACK


def _moment(when: Any, now: Optional[datetime]) -> Optional[datetime]:
    try:
        at = datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return at.astimezone(now.tzinfo if now is not None else None)      # None: this computer's own time
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _day(at: datetime, today: datetime) -> str:
    return "%d %s%s" % (at.day, _MONTHS[at.month - 1], "" if at.year == today.year else " %d" % at.year)


def when_words(when: Any, now: Optional[datetime] = None) -> str:
    at, today = _moment(when, now), now or datetime.now()
    if at is None:
        return "at a time that can't be read"
    days = (today.date() - at.date()).days
    day = "today" if days == 0 else "yesterday" if days == 1 else "on %s" % _day(at, today)
    return "%s at %02d:%02d" % (day, at.hour, at.minute)


def label(parm: Any) -> str:
    """The setting as the parameter pane calls it, with the part of a vector."""
    name = walk.ask(parm, "name", "") or ""
    said = str(walk.ask(walk.ask(parm, "parmTemplate"), "label", "") or "")
    spelled = re.fullmatch(r"xn__(?:inputs)?(\w+?)(?:_control)?_[a-z0-9]{2,8}", name)
    if spelled and (not said or said.startswith("xn__")):
        return safe(spelled.group(1))
    if not said:
        return safe(name)
    parts = walk.ask(walk.ask(parm, "tuple"), "__len__", 1)
    return safe("%s %s" % (said, name[-1:].upper()) if parts > 1 else said)


def _by(change: dict) -> str:
    return {"local": ", with a local model", "cloud": ", with a cloud model"}.get(change.get("by"), "")


#: What SYNAPSE builds as a whole, by the tool in its record.
_SETUPS = {"smoke_make": "smoke setup", "fire_make": "fire setup", "cloth_make": "cloth setup", "fur_setup": "fur setup",
           "sand_pile": "sand pile setup", "jello_drop": "jello drop setup", "vessel": "vessel model",
           "cut_and_bevel": "cut and bevel model"}


def _part(change: dict) -> str:
    setup = _SETUPS.get(change.get("tool"))
    return " as part of its %s" % setup if setup else ""


def _count(n: int, thing: str) -> str:
    return "%d %s%s" % (n, thing, "" if n == 1 else "s")


# -- one record -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Seen:
    """What can be said of one record of one setting."""
    verdict: str
    why: str = ""                   # CANNOT_TELL and UNCHECKED_RECORD: the whole sentence
    now: str = ""                   # CHANGED_SINCE: what it holds
    since: int = 0                  # unitemised steps after it
    later: bool = False             # the log has a later change to it that the node doesn't carry


class _Scene:
    def __init__(self, hou: Any, now: Optional[datetime]):
        self.hou, self.now = hou, now
        self.here = record.scene(hou)
        self.doubtful = capture.doubtful(hou)       # another scene's stamp may be on this one
        self.lines = ledger.lines(self.here["id"]) if self.here else []
        self.whole = bool(self.here) and ledger.whole(self.here["id"])
        self.waiting = capture.unlogged(hou)        # steps still only in memory
        self.steps = sum(line.get("kind") == "step" for line in self.lines) + self.waiting
        self.place = {}
        for i, line in enumerate(self.lines):       # one written again without what was taken back keeps its place
            if line.get("kind") == "change":
                self.place[line.get("id")] = self.place.get(line.get("of"), i)
        self.back = {id_: line for line in self.lines if line.get("kind") == "back" for id_ in line.get("ids") or ()}
        self.gaps = self._gaps()

    def _gaps(self) -> List[str]:
        """What this computer's log can't know of the scene."""
        if not self.here or not self.lines:
            return []
        mine, count = ledger.extent(self.here["id"])
        logs, out = self.here["logs"], []
        if set(logs) - {mine}:
            out.append("SYNAPSE also worked on this scene on another computer, or its earlier log is gone")
        if logs.get(mine, 0) > count or ledger.lost(self.here["id"]):
            out.append("some of this computer's log for the scene is missing")
        return out

    def held(self, node: Any) -> dict:
        """The node's records in the order this computer's log has them. Anybody can put them in another."""
        held, at, order = _held(node), -1, []
        for i, change in enumerate(held["changes"]):
            at = self.place.get(change["id"], at)
            order.append((at, i, change))
        return {**held, "changes": [change for *_, change in sorted(order, key=lambda o: o[:2])]}

    def steps_after(self, line: dict) -> int:
        at = next(i for i, other in enumerate(self.lines) if other is line)
        return sum(other.get("kind") == "step" for other in self.lines[at + 1:]) + self.waiting

    def same(self, line: dict, node: Any) -> bool:
        return capture.is_home(line, node)

    def about(self, line: dict, node: Any) -> bool:
        """Loose, for a caveat: a line that may be about this node."""
        return line.get("kind") == "change" and (line.get("path") == node.path() or self.same(line, node))


def _line(ctx: _Scene, change: dict, node: Any) -> Tuple[Optional[dict], _Seen]:
    """This computer's line for a record on ``node``, or why there is none to go by."""
    if ctx.doubtful and change.get("scene") == ctx.here["id"]:
        return None, _Seen(CANNOT_TELL, "A record says SYNAPSE %s, but another scene seems to have been merged into this one. "
                                        "I can't tell which of the two it is about.")
    line = ledger.check(change) if ctx.here and change.get("scene") == ctx.here["id"] else None
    if line is None:
        elsewhere = not ctx.here or change.get("scene") != ctx.here["id"] or not ctx.lines
        return None, _Seen(UNCHECKED_RECORD, "A record says SYNAPSE %%s%s. I can't check it here." % (
            " on another computer or in another scene" if elsewhere else ", but this computer's log doesn't match it"))
    if not ctx.whole:
        return None, _Seen(UNCHECKED_RECORD, "A record says SYNAPSE %s, but this computer's log for the scene is damaged or was "
                                             "altered. I can't check it here.")
    if not ctx.same(line, node):
        return None, _Seen(CANNOT_TELL, "A record says SYNAPSE %%s, but %s." % capture.not_home(line))
    return line, _Seen(SYNAPSE_HOLDS)


def _judge(ctx: _Scene, node: Any, parm: Any, change: dict, name: str, named: str) -> _Seen:
    """``named``: the setting in words."""
    line, seen = _line(ctx, change, node)
    did = "set %s" % named
    if line is None:
        return _Seen(seen.verdict, seen.why % did)
    if parm is None:
        return _Seen(CANNOT_TELL, "A record says SYNAPSE %s." % did)
    unread = _Seen(CANNOT_TELL, "%s can't be read without a cook, so I can't compare it with SYNAPSE's record." % named)
    if not walk.readable(parm):
        return unread
    try:
        then, now = line["states"][name]["new"], record.typed(parm, ctx.hou)
        take = then.get("take", "")
    except (*record.READ_ERRORS, *_HOU_ERRORS(ctx.hou)):
        return unread
    if take != now.get("take", ""):
        return _Seen(CANNOT_TELL, "A record says SYNAPSE %s on another take. I can't compare it on this one." % did)
    at = next(i for i, other in enumerate(ctx.lines) if other is line)
    after = ctx.lines[at + 1:]
    since = ctx.steps_after(line)
    carried = {c["id"] for c in ctx.held(node)["changes"]}
    later = [other for other in after if ctx.about(other, node) and other.get("id") not in carried and other.get("id") not in ctx.back
             and name in (other.get("states") or {})]
    if record.fingerprint(then) == record.fingerprint(now):
        return _Seen(SYNAPSE_HOLDS, since=since, later=bool(later))
    if any(record.fingerprint(other["states"][name].get("new") or {}) == record.fingerprint(now) for other in later):
        return _Seen(CANNOT_TELL, "This computer's log has a later SYNAPSE change to %s that matches what it holds now, but the "
                                  "node doesn't carry it. I can't tell which record counts." % named)
    again = _wrote_again(ctx, node, change, name, now)
    if again is not None:
        return _Seen(CANNOT_TELL, "SYNAPSE set %s %s. It was changed after that, and SYNAPSE wrote it again %s when it already held "
                                  "what it holds now. I can't tell who changed it in between." % (
                                      named, when_words(change.get("when"), ctx.now), when_words(again.get("when"), ctx.now)))
    holds = record.shown(now)
    if now.get("keys"):
        shown = "It has an expression or keys on it now."
    elif holds == record.HELD_BACK or _value(holds) == _value(change["set"][name][1]):
        shown = "It holds something else now."
    else:
        shown = "It holds %s now." % _value(holds)
    return _Seen(CHANGED_SINCE, now=shown, since=since, later=bool(later))


def _wrote_again(ctx: _Scene, node: Any, change: dict, name: str, now: dict) -> Optional[dict]:
    """A later record of SYNAPSE writing the value that the setting had, and still has."""
    changes = ctx.held(node)["changes"]
    for other in reversed(changes[changes.index(change) + 1:]):
        line, _ = _line(ctx, other, node) if name in other.get("same", ()) else (None, None)
        if line is not None and record.fingerprint((line.get("same") or {}).get(name) or {}) == record.fingerprint(now):
            return other
    return None


def _ran_since(steps: int) -> str:
    return " SYNAPSE has run %s it didn't itemise since, so I can't rule it out." % _count(steps, "step")


def _after(ctx: _Scene) -> str:
    """Who changed a setting after SYNAPSE's last record of it."""
    if ctx.gaps:
        return " %s, so I can't rule SYNAPSE out." % _cap(", and ".join(ctx.gaps))
    return " Who changed it after that isn't recorded."


def _HOU_ERRORS(hou: Any) -> tuple:
    failed = getattr(hou, "Error", None)
    return (failed,) if isinstance(failed, type) else ()


def _sentence(ctx: _Scene, seen: _Seen, change: dict, name: str, named: str) -> str:
    if seen.verdict in (CANNOT_TELL, UNCHECKED_RECORD):
        return seen.why
    old, new = (_value(v) for v in change["set"][name])
    when = when_words(change.get("when"), ctx.now)
    plain = new != record.HELD_BACK
    if seen.verdict == CHANGED_SINCE:
        if change.get("made"):
            said = "SYNAPSE made this node %s%s, with %s%s. %s" % (when, _part(change), named, " at %s" % new if plain else " set", seen.now)
        else:
            said = "SYNAPSE set %s%s %s. %s" % (named, " to %s" % new if plain else "", when, seen.now)
        if seen.later:
            return said + " This computer's log has a later SYNAPSE change to it too, so I can't rule SYNAPSE out."
        if seen.since:
            return said + _ran_since(seen.since)
        return said + _after(ctx)
    holds = " It holds %s." % (new if plain else "what SYNAPSE set")
    if change.get("made"):
        return "SYNAPSE made this node %s%s%s, with %s%s." % (when, _part(change), _by(change), named, " at %s" % new if plain else " set") + holds
    fromto = "" if not plain else " from %s to %s" % (old, new) if old not in ("", record.HELD_BACK) else " to %s" % new
    return "SYNAPSE set %s%s %s%s." % (named, fromto, when, _by(change)) + holds


# -- no record ----------------------------------------------------------------------------------------

def _doubts(ctx: _Scene, node: Any, names: Tuple[str, ...], held: dict) -> List[str]:
    """Why the lack of a record doesn't settle it. ``names``: () for the whole node."""
    out = []
    if any(not ctx.here or c.get("scene") != ctx.here["id"] for c in held["changes"]):
        out.append("this node carries records from another scene or computer")
    if ctx.doubtful or ctx.here and ctx.here.get("merged"):
        out.append("another scene was merged into this one")
    if ctx.here and not ctx.lines:
        out.append("this scene was recorded on another computer, or its log is gone")
    elif ctx.here and not ctx.whole:
        out.append("this computer's log for the scene is damaged or was altered")
    out.extend(ctx.gaps)
    if ctx.steps:
        out.append("%d of SYNAPSE's steps here %s itemised" % (ctx.steps, "wasn't" if ctx.steps == 1 else "weren't"))
    carried = {c["id"] for c in held["changes"]}
    if any(ctx.about(line, node) and line.get("id") not in carried and line.get("id") not in ctx.back
           and (not names or set(names) & set(line.get("states") or ())) for line in ctx.lines):
        out.append("this computer's log has a change to this node that it no longer carries")
    if held["dropped"]:
        out.append("older records on this node were dropped")
    return out


def _nothing(ctx: _Scene, node: Any, names: Tuple[str, ...], held: dict, what: str) -> Tuple[str, str]:
    doubts = _doubts(ctx, node, names, held)
    said = "No record on %s." % what
    if ctx.here:
        since = _moment(ctx.here.get("since"), ctx.now)
        said += " SYNAPSE has recorded this scene%s" % (" since %s" % _day(since, ctx.now or datetime.now()) if since else "")
        said += ", and %s, so I can't rule it out." % ", and ".join(doubts) if doubts else "."
    elif doubts:
        said += " %s, so I can't rule SYNAPSE out." % _cap(", and ".join(doubts))
    else:
        said += " SYNAPSE hasn't recorded in this scene, so this doesn't say who set it."
    back = next((line for line in reversed(() if ctx.doubtful else ctx.lines) if line.get("kind") == "back" and ctx.same(line, node)
                 and (not names or set(names) & set(line.get("settings") or ()))), None)
    if back is not None:
        said += " What SYNAPSE set there before was taken back %s." % when_words(back.get("when"), ctx.now)
    return (NOT_RECORDED_WITH_CAVEAT if doubts else NOT_RECORDED), said


def _wrote_the_same(ctx: _Scene, node: Any, parm: Any, held: dict) -> Optional[Tuple[str, str]]:
    """SYNAPSE typed the value that was there already, so the record doesn't name who chose it.
    ``parm`` None: the whole node."""
    change = next((c for c in reversed(held["changes"]) if (parm.name() in c.get("same", ()) if parm is not None else c.get("same"))), None)
    if change is None:
        return None
    named = label(parm) if parm is not None else "to this node"
    line, seen = _line(ctx, change, node)
    if line is None:
        return seen.verdict, seen.why % ("wrote %s" % named)
    then = line.get("same") if parm is not None else None
    if isinstance(then, dict) and parm.name() in then:
        since = ctx.steps_after(line)
        try:
            now = record.typed(parm, ctx.hou) if walk.readable(parm) else None
        except (*record.READ_ERRORS, *_HOU_ERRORS(ctx.hou)):
            now = None
        then = then[parm.name()]
        if now is not None and now.get("take") == then.get("take") and record.fingerprint(now) != record.fingerprint(then):
            return CHANGED_SINCE, "SYNAPSE wrote %s %s, with the value it already had. It holds something else now.%s" % (
                named, when_words(change.get("when"), ctx.now), _ran_since(since) if since else _after(ctx))
    return CANNOT_TELL, "SYNAPSE wrote %s %s, but %s. Who set %s before that isn't recorded." % (
        named, when_words(change.get("when"), ctx.now),
        *(("it already had that value", "it") if parm is not None else ("changed no value", "its values")))


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


# -- the question -----------------------------------------------------------------------------------

def who(node: Any, setting: str = "", hou: Any = None, now: Optional[datetime] = None) -> Touched:
    """``setting``: a parameter or a whole vector by its name, "" for the whole node."""
    path = safe(walk.ask(node, "path", ""), 400)
    try:
        hou = walk._hou(hou)
        answer = _who(_Scene(hou, now), node, setting)
        upstream = _upstream(_Scene(hou, now), node)
    except Exception:  # noqa: BLE001 -- a record can hold anything; the answer is then that it can't be told
        _log.warning("who touched %s could not be read", path, exc_info=True)
        return Touched(CANNOT_TELL, "SYNAPSE's records for this couldn't be read, so I can't tell.", path=path)
    return Touched(answer.verdict, answer.says, answer.rows, answer.steps, path, answer.unknown, upstream)


def _parms(node: Any, setting: str) -> list:
    one = walk.ask(node, "parm", None, setting)
    if one is not None:
        return [one]
    return list(walk.ask(node, "parmTuple", None, setting) or ())


def _who(ctx: _Scene, node: Any, setting: str) -> Touched:
    held = ctx.held(node)
    if held.get("unreadable"):
        return Touched(CANNOT_TELL, "Something is written on this node where SYNAPSE keeps its records, and it can't be read. "
                                    "I can't tell.", steps=ctx.steps)
    parms = _parms(node, setting) if setting else []
    if setting and not parms:
        return Touched(CANNOT_TELL, "There is no setting called %s on this node." % safe(setting), steps=ctx.steps)
    if len(parms) == 1:
        linked = _linked(ctx, node, parms[0], held)
        if linked is not None:
            return linked
    return _records(ctx, node, parms, held)


def _held(node: Any) -> dict:
    """The node's records. Anybody can type user data, so whatever breaks the reader is unreadable."""
    try:
        return record.load(node)
    except Exception:  # noqa: BLE001
        _log.debug("touched: records can't be read", exc_info=True)
        return {"changes": [], "dropped": 0, "unreadable": True}


def _newest(held: dict) -> dict:
    """setting -> the newest record that has it, newest first."""
    out: dict = {}
    for change in reversed(held["changes"]):
        for name in change["set"]:
            out.setdefault(name, change)
    return out


def _records(ctx: _Scene, node: Any, parms: list, held: dict) -> Touched:
    """The records of ``parms``, or of the whole node when there are none."""
    newest = _newest(held)
    made = next((c for c in reversed(held["changes"]) if c.get("made")), None)
    asked = [p.name() for p in parms]
    names = [n for n in (asked or newest) if n in newest]
    rows, told = [], []
    for name in names[:_MOST_ROWS]:
        parm = walk.ask(node, "parm", None, name)
        # A name the node doesn't have was typed by somebody, and this answer can reach a model.
        named = label(parm) if parm is not None else "a setting this node no longer has"
        change = newest[name]
        seen = _judge(ctx, node, parm, change, name, named)
        old, new = (_value(v) for v in change["set"][name])
        rows.append(Row(safe(node.path(), 400), name if parm is not None else "", named, seen.verdict, old, new,
                        when_words(change.get("when"), ctx.now)))
        told.append((seen, change, name, named))

    unknown = []
    if ctx.steps and rows:
        unknown.append("SYNAPSE ran %s here that it didn't itemise, so there may be more." % _count(ctx.steps, "step"))
    if held["dropped"] and rows:
        unknown.append("Older records on this node were dropped.")

    maker, origin = None, ""
    if made is not None:
        line, maker = _line(ctx, made, node)
        origin = ("SYNAPSE made this node %s%s%s." % (when_words(made.get("when"), ctx.now), _part(made), _by(made)) if line is not None
                  else maker.why % "made this node")

    if not rows:
        what = " and ".join(label(p) for p in parms[:1]) if len(parms) < 2 else "these settings"
        if made is not None and not parms:
            return Touched(maker.verdict, origin, steps=ctx.steps, unknown=tuple(unknown))
        verdict, said = (len(parms) < 2 and _wrote_the_same(ctx, node, parms[0] if parms else None, held)
                         or _nothing(ctx, node, tuple(asked), held, what or "this node"))
        if made is not None:
            if maker.verdict == SYNAPSE_HOLDS:
                said = "%s %s" % (origin, said)
            else:
                verdict, said = maker.verdict, "%s %s" % (origin, said)
        return Touched(verdict, said, steps=ctx.steps)

    missing = [label(p) for p in parms if p.name() not in newest]
    if missing:
        unknown.append("No record on %s." % ", ".join(missing))
    verdicts = [seen.verdict for seen, *_ in told]
    if len(rows) == 1 and (parms or made is None):
        verdict, said = verdicts[0], _sentence(ctx, *told[0])
    else:
        verdict = next(v for v in (SYNAPSE_HOLDS, CHANGED_SINCE, UNCHECKED_RECORD, CANNOT_TELL) if v in verdicts)
        said = _summary(ctx, told, len(names))
        if made is not None and not parms:
            said = "%s %s" % (origin, said)
    return Touched(verdict, said, tuple(rows), ctx.steps, unknown=tuple(unknown))


def _summary(ctx: _Scene, told: list, total: int) -> str:
    checked = [(seen, change) for seen, change, *_ in told if seen.verdict in (SYNAPSE_HOLDS, CHANGED_SINCE)]
    unchecked = sum(seen.verdict == UNCHECKED_RECORD for seen, *_ in told)
    others = len(told) - len(checked)
    if not checked:
        if unchecked == len(told):
            return ("A record says SYNAPSE set %s here on another computer or in another scene, or its log doesn't match. "
                    "I can't check it here." % _count(total, "setting"))
        return "Records here say SYNAPSE set %s, but I can't tell whether they still apply." % _count(total, "setting")
    last = max(str(change.get("when")) for _seen, change in checked)
    holds = sum(seen.verdict == SYNAPSE_HOLDS for seen, _ in checked)
    said = ["SYNAPSE changed %s here, last %s." % (_count(len(checked), "setting"), when_words(last, ctx.now))]
    if holds:
        said.append("%d %s what it set." % (holds, "holds" if holds == 1 else "hold"))
    if len(checked) > holds:
        said.append("%d changed since." % (len(checked) - holds))
    if others:
        said.append("%d can't be checked." % others)
    if total > len(told):
        said.append("%d more aren't listed." % (total - len(told)))
    return " ".join(said)


def _linked(ctx: _Scene, node: Any, parm: Any, held: dict) -> Optional[Touched]:
    """A setting that only reads another one: the other one's record is the other one's, and is said so."""
    held_by = walk.holder(parm)
    source = held_by.parm
    if not held_by.through or source.path() == parm.path():
        return None
    home = source.node()
    link = "%s takes its value from %s on %s." % (label(parm), label(source), safe(home.name()))
    there = _records(ctx, home, [source], ctx.held(home))
    said = there.says.replace("SYNAPSE set %s " % label(source), "SYNAPSE set %s on %s " % (label(source), safe(home.name())), 1)
    if parm.name() in _newest(held):
        own = _records(ctx, node, [parm], held)
        return Touched(own.verdict, "%s %s %s" % (own.says, link, said), own.rows + there.rows, ctx.steps,
                       unknown=tuple(dict.fromkeys((*own.unknown, *there.unknown))))
    return Touched(there.verdict, "%s %s" % (link, said), there.rows, ctx.steps, unknown=there.unknown)


def _upstream(ctx: _Scene, node: Any) -> str:
    """How many settings SYNAPSE changed, and that still hold, on nodes wired in above."""
    meter = walk.Meter(Budget(seconds=_UPSTREAM_SECONDS, nodes=_UPSTREAM_NODES))
    seen, queue, found, cut = {node.path()}, [node], [], False
    try:
        while queue:
            for feed in walk.inputs(queue.pop(0)):
                above = feed.node
                if above is None or above.path() in seen:
                    continue
                meter.look(above)
                seen.add(above.path())
                queue.append(above)
                held = ctx.held(above)
                for name, change in list(_newest(held).items())[:_MOST_ROWS]:
                    meter.tick()
                    parm = walk.ask(above, "parm", None, name)
                    if parm is not None and _judge(ctx, above, parm, change, name, "").verdict == SYNAPSE_HOLDS:
                        found.append("%s on %s" % (label(parm), safe(above.name())))
    except walk.OverBudget:
        cut = True
    if not found:
        return ""
    named = ", ".join(found[:_NAMED]) + (" and %d more" % (len(found) - _NAMED) if len(found) > _NAMED else "")
    return "Upstream, SYNAPSE changed %s%s that feed%s this: %s." % ("at least " if cut else "", _count(len(found), "setting"),
                                                                    "s" if len(found) == 1 else "", named)


__all__ = ["CANNOT_TELL", "CHANGED_SINCE", "NOT_RECORDED", "NOT_RECORDED_WITH_CAVEAT", "SYNAPSE_HOLDS", "UNCHECKED_RECORD",
           "Row", "Touched", "label", "safe", "when_words", "who"]
