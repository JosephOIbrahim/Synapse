"""What SYNAPSE made, wired and switched since this scene was opened, and what of it can go again.

``around`` takes a picture of the scene before and after each of SYNAPSE's edits: every node's wires, bypass flag and
display flag, by session id. The difference is what SYNAPSE did, whichever tool or script did it. A node it made also
gets a print of everything in it. All of this is in memory only and ends with the scene, as session ids do.

``plan`` reads and says what can go. A wire or a flag goes back from the newest edit down, and only while it is what
SYNAPSE left. A node goes only while its print is one that SYNAPSE left and no use of it by anything else is found.
What the artist touched or uses stays, with the reason. ``do`` checks the whole scene afterwards, and raises when
anything else changed: its caller undoes the step then.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any, Dict, List, Optional, Tuple

from ..core import undo_record
from . import capture, record

_log = logging.getLogger(__name__)

MOST_NODES = 3000       # beyond it no picture is taken
MOST_MADE = 40          # a print of a light takes about 4 ms
MOST_INSIDE = 200       # a made node with more in it than this is read again at each edit
MOST_EDITS = 1000
FLAGS = ("shows", "renders")            # one node in a network has it
KINDS = ("wires", *FLAGS, "bypass", "shown")
_MANY = 100             # a node with more inputs than this closes up when one goes, as a Merge does

SINCE = "it was changed since"
UNSURE = "Houdini's undo list no longer shows whether that step still stands"
GONE = "what it had before is gone"
DOT = "it ran through a dot before"
KEEPS = "going back all the way would cut off a node that stays"
STAYS = "the node stays"                # said with the node, not with its wires
CLOSES = "its inputs close up when one goes, so I can't tell which is which"
TOUCHED = "you changed it, or something in it"
TOO_MANY = "SYNAPSE made more nodes than it keeps an eye on"
REPLACED = "nodes that weren't SYNAPSE's went into it, or went when it was made"
SHUT = "it is inside an asset"
BUNDLED = "it is in a node bundle"
SHOWN = "that network shows or renders it, and has nothing else to go back to"
RENAMED = "SYNAPSE gave it this name. It was %s before, and a name isn't put back"
TAKE = "another take changes it, or something in it"
ALONE = "no other node had it before"
WIRED = "%s is wired to it"
NAMED = "%s uses it by name"
PRIM = "%s names a prim that it makes"


@dataclass(frozen=True)
class Row:
    """One node in a picture. ``wires``: (input, what comes in, its output)."""
    name: str
    parent: Optional[int]
    wires: tuple
    bypass: Optional[bool]
    shown: Optional[bool]


@dataclass
class Picture:
    rows: Dict[int, Row]
    shows: Dict[int, Optional[int]]     # network -> the node with its display flag. Objects have one each instead
    renders: Dict[int, Optional[int]]   # network -> the node with its render flag
    labels: Optional[tuple]             # Houdini's undo list


@dataclass(frozen=True)
class Step:
    """Where an edit sits in Houdini's undo list."""
    labels: tuple
    below: tuple

    def stands(self, now: Optional[tuple]) -> Optional[bool]:
        """True: it is there. False: it was undone. None: the list can't tell."""
        if not self.labels:
            return True                 # it left no step, so nothing could undo it
        if now is None:
            return None
        end = len(now) - len(self.below)
        if end >= 0 and now[end:] == self.below:
            if now[max(0, end - len(self.labels)):end] == self.labels:
                return True
            return False if self.below else None
        # the list lost its oldest steps; a step of a request in the panel has a name of its own
        return True if all(undo_record.marked(label) and label in now for label in self.labels) else None


LOST = Step(("",), ())          # no list holds it: nobody can tell


@dataclass
class Edit:
    step: Step
    wires: Dict[int, tuple] = field(default_factory=dict)       # node -> (before, after)
    shows: Dict[int, tuple] = field(default_factory=dict)
    renders: Dict[int, tuple] = field(default_factory=dict)
    bypass: Dict[int, tuple] = field(default_factory=dict)
    shown: Dict[int, tuple] = field(default_factory=dict)
    name: Dict[int, tuple] = field(default_factory=dict)        # only said, never put back
    taken: Dict[tuple, Step] = field(default_factory=dict)      # (kind, node) -> the step that took it back


@dataclass
class Made:
    prints: set                 # each print it had when SYNAPSE was done; empty: not kept
    rendered: bool = False      # it had the render flag then
    replaced: bool = False


@dataclass(frozen=True)
class Back:
    """One wire list or flag that goes back. ``kind``: one of KINDS."""
    kind: str
    path: str                   # the node, or for FLAGS the network
    id: int
    now: Any
    then: Any
    by_itself: bool = False     # a node that goes takes it along


@dataclass
class Plan:
    backs: List[Back] = field(default_factory=list)
    nodes: List[Tuple[str, int]] = field(default_factory=list)
    left: List[Tuple[str, str]] = field(default_factory=list)
    along: List[Tuple[str, str]] = field(default_factory=list)  # (path, MOVED or DATA): the artist's, and it goes with the node
    missed: int = 0             # edits without a picture
    deleted: int = 0            # nodes it deleted
    made: set = field(default_factory=set)      # paths of all it made that are still there


class _Seen:
    def __init__(self):
        self.run, self.edits, self.made, self.born = capture.RUN, [], {}, set()
        self.ours: Dict[tuple, set] = {}        # (kind, node) -> what SYNAPSE gave a node of its own
        self.missed = 0
        self.deleted: List[tuple] = []      # (step, the nodes of others that SYNAPSE deleted in it)
        # What is known of a made node is read again only when Houdini said that it changed, when the undo list isn't
        # as SYNAPSE left it, or when SYNAPSE gave a node another name, so that an edit doesn't get slower with each light there is.
        self.code: Dict[int, str] = {}
        self.heard: set = set()                 # made nodes that something happened to
        self.ears: Dict[int, set] = {}          # made node -> it and all in it that say so
        self.labels: Optional[tuple] = None     # the undo list after the last edit
        # What a print leaves out. It doesn't keep a node from going, so it is said that it goes along.
        self.small: Dict[int, tuple] = {}       # a made node, or one in it -> (where it lies, others' data on it)
        self.along: Dict[int, set] = {}         # the same nodes -> what of that the artist changed


_seen = _Seen()
_lock = threading.Lock()
_depth = 0
_first: Any = None              # the look before the outermost edit
_taking: Optional[list] = None  # while something is taken back: [(edit, key)]


def forget() -> None:
    global _seen, _depth, _first
    _seen, _depth, _first = _Seen(), 0, None


def _now() -> _Seen:
    """What was seen in the scene that is open."""
    global _seen
    if _seen.run != capture.RUN:
        _seen = _Seen()
    return _seen


# -- pictures ----------------------------------------------------------------------------------------

def _ask(thing: Any, name: str, *args: Any, default: Any = None) -> Any:
    """What this kind of node doesn't have is ``default``."""
    call = getattr(thing, name, None)
    if call is None:
        return default
    try:
        return call(*args)
    except Exception:  # noqa: BLE001 -- Houdini has an error of its own for each of these
        _log.debug("wiring: %s can't be read", name, exc_info=True)
        return default


def _is_node(item: Any, hou: Any) -> bool:
    return isinstance(item, hou.Node)


def _wire(connection: Any, hou: Any) -> tuple:
    item = connection.inputItem()
    if _is_node(item, hou):
        return connection.inputIndex(), ("node", item.sessionId()), connection.inputItemOutputIndex()
    if hasattr(item, "number"):
        return connection.inputIndex(), ("inside", item.number()), connection.inputItemOutputIndex()
    return connection.inputIndex(), ("dot", item.path()), connection.inputItemOutputIndex()


def picture(hou: Any) -> Optional[Picture]:
    """None: too many nodes."""
    root = hou.node("/")
    nodes = root.allSubChildren(True, False)
    if len(nodes) > MOST_NODES:
        return None
    rows, shows, renders = {root.sessionId(): Row("", None, (), None, None)}, {}, {}
    for node in nodes:
        parent = node.parent().sessionId()
        shown = _ask(node, "isDisplayFlagSet")
        alone = node.type().category().name() == "Object"
        rows[node.sessionId()] = Row(node.name(), parent, tuple(_wire(c, hou) for c in node.inputConnections()),
                                     _ask(node, "isBypassed"), shown if alone else None)
        if shown is not None and not alone:
            shows[parent] = node.sessionId() if shown else shows.get(parent)
        rendered = None if alone else _ask(node, "isRenderFlagSet")
        if rendered is not None:
            renders[parent] = node.sessionId() if rendered else renders.get(parent)
    return Picture(rows, shows, renders, undo_record.labels(hou.undos))


#: Statements of ``asCode`` about the node itself. The same words in a setting, such as an artist's code, are not.
_PASSING = tuple("hou_node.%s(" % name for name in ("setPosition", "move", "setUserData", "setSelected", "setCurrent")) + ("# Code for ", "# Code to ")
_TWO_FLAGS = ("hou_node.setDisplayFlag(", "hou_node.setRenderFlag(")


def _without(text: str, words: str, once: bool = False) -> str:
    """Without the lines that begin with these words."""
    out, at, done = [], 0, 0
    while (at := text.find(words, at)) >= 0:
        start = text.rfind("\n", 0, at) + 1
        if text[start:at].strip():
            at += len(words)                    # in the middle of a line, such as an artist's code
            continue
        end = text.find("\n", at) + 1 or len(text)
        out.append(text[done:start])
        at = done = end
        if once:
            break
    return "".join([*out, text[done:]])


def _code(node: Any) -> str:
    """Everything an artist could have changed in the node, but for what its row in the picture says. Not where it
    lies, SYNAPSE's records on it, and the two flags that leave it when another node gets them."""
    text = node.asCode(recurse=True)
    for words in _PASSING:
        text = _without(text, words)
    for words in _TWO_FLAGS:                    # the first is the node's own, the others are inside
        text = _without(text, words, once=True)
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


_EVENTS = ("NameChanged FlagChanged AppearanceChanged InputRewired InputDataChanged ParmTupleChanged ParmTupleAnimated "
           "ParmTupleChannelChanged ParmTupleLockChanged SpareParmTemplatesChanged ChildCreated ChildDeleted ChildReordered "
           "NetworkBoxCreated NetworkBoxChanged NetworkBoxDeleted StickyNoteCreated StickyNoteChanged StickyNoteDeleted "
           "IndirectInputCreated IndirectInputRewired IndirectInputDeleted").split()


def _listen(hou: Any, seen: _Seen, id_: int, node: Any) -> bool:
    """Hear of every change to the node and to all in it. False: it has to be read each time."""
    ears, inside = seen.ears.setdefault(id_, set()), node.allSubChildren(True, False)
    if len(inside) > MOST_INSIDE:
        return False
    try:
        kinds = tuple(getattr(hou.nodeEventType, name) for name in _EVENTS if hasattr(hou.nodeEventType, name))
        for one in (node, *inside):
            if one.sessionId() not in ears:
                one.addEventCallback(kinds, lambda *_, **__: seen.heard.add(id_))
                ears.add(one.sessionId())
    except Exception:  # noqa: BLE001 -- then it is read each time
        _log.debug("wiring: a node doesn't say when it changes", exc_info=True)
        return False
    return True


def _print(hou: Any, seen: _Seen, id_: int, row: Row, again: bool = False) -> str:
    node = hou.nodeBySessionId(id_)
    if again or id_ in seen.heard or id_ not in seen.code:
        listens = _listen(hou, seen, id_, node)
        code = _code(node)
        seen.heard.discard(id_)
        seen.code.pop(id_, None)
        if listens:
            seen.code[id_] = code
    else:
        code = seen.code[id_]
    return "%r %s" % ((row.name, row.parent, row.wires, row.bypass, row.shown), code)


def _prints(hou: Any, seen: _Seen, pic: Picture, again: bool = False) -> Dict[int, str]:
    """``again``: read them all, whatever was heard."""
    return {id_: _print(hou, seen, id_, pic.rows[id_], again) for id_, made in seen.made.items() if made.prints and id_ in pic.rows}


MOVED, DATA = "moved", "data"


def _small(hou: Any, seen: _Seen) -> Dict[int, tuple]:
    """Where SYNAPSE's nodes and those in them lie, and what others keep on them, such as a shape. Without Houdini's own
    data and SYNAPSE's."""
    out = {}
    for id_ in seen.made:
        node = hou.nodeBySessionId(id_)
        inside = node.allSubChildren(True, False) if node is not None else ()
        for one in (node, *inside) if node is not None else ():
            data = _ask(one, "userDataDict", default={}) or {}
            out[one.sessionId()] = (tuple(_ask(one, "position", default=()) or ()),
                                    tuple(sorted((k, v) for k, v in data.items() if not k.lower().startswith(("synapse", "___")))))
    return out


def _differs(was: tuple, is_: tuple) -> set:
    """Undo brings a place back with fewer digits, so a hair's breadth is no move."""
    far = len(was[0]) != len(is_[0]) or any(abs(a - b) > 1e-3 for a, b in zip(was[0], is_[0]))
    return {what for what, so in ((MOVED, far), (DATA, was[1] != is_[1])) if so}


def _theirs(seen: _Seen, small: Dict[int, tuple]) -> Dict[int, set]:
    """What the artist changed of it, up to now."""
    return {id_: what for id_, is_ in small.items()
            if (what := seen.along.get(id_, set()) | (_differs(seen.small[id_], is_) if id_ in seen.small else set()))}


def _keep_small(hou: Any, seen: _Seen, first: Dict[int, tuple]) -> None:
    """After an edit of SYNAPSE's: what it placed itself is its own again."""
    along, seen.small = _theirs(seen, first), _small(hou, seen)
    seen.along = {id_: left for id_, what in along.items() if id_ in seen.small
                  and (left := what - (_differs(first[id_], seen.small[id_]) if id_ in first else set()))}


def _at(pic: Picture, kind: str, id_: int) -> Any:
    if kind in FLAGS:
        return getattr(pic, kind).get(id_)
    return getattr(pic.rows[id_], kind) if id_ in pic.rows else None


def _inside(pic: Picture, id_: Optional[int], among: Any) -> Optional[int]:
    """The node of ``among`` that this one is, or is in."""
    while id_ is not None:
        if id_ in among:
            return id_
        row = pic.rows.get(id_)
        id_ = row.parent if row is not None else None
    return None


# -- around every edit ---------------------------------------------------------------------------------

@contextmanager
def around(hou: Any):
    """Around one edit of SYNAPSE's. Inside another one it does nothing: the outer one sees it all. Never raises of
    its own, and adds no undo step."""
    global _depth, _first
    from ..server.main_thread import MainThreadTimeout
    with _lock:
        _depth += 1
        outer = _depth == 1
    if outer:
        _first = _try(lambda: _look(hou))
    late = False
    try:
        yield
    except MainThreadTimeout:
        late = True                         # Houdini is busy, and it may still be at work on this
        raise
    finally:
        with _lock:
            _depth = max(0, _depth - 1)
            last, first = _depth == 0, _first
            if last:
                _first = None
        if last and late:
            _now().missed += 1
        elif last:
            if not _try(lambda: (_keep(hou, first),)):
                _now().missed += 1          # Houdini was too busy to be looked at


def _try(work: Any) -> Any:
    try:
        return capture._on_main(work, "touched:look")
    except Exception:  # noqa: BLE001 -- the edit goes on, and counts as one that wasn't seen
        _log.debug("wiring: no picture of the scene", exc_info=True)
        return None


def _look(hou: Any) -> Optional[tuple]:
    capture.watch(hou)
    seen = _now()
    pic = picture(hou) if capture.run() else None       # unwatched, another scene could open without a word
    if pic is None:
        return None
    # An edit of the artist's makes a step, also when none of its events came through.
    return seen, pic, _prints(hou, seen, pic, again=pic.labels is None or pic.labels != seen.labels), _small(hou, seen)


def _new_labels(before: Optional[tuple], after: Optional[tuple]) -> Optional[Step]:
    """The steps added to Houdini's list, which may have lost its oldest. None: it isn't that list any more."""
    if before is None or after is None:
        return None
    for count in range(len(after) + 1):
        rest = after[count:]
        if before[:len(rest)] == rest and (rest or not before):
            return Step(after[:count], rest)
    return None


def _changed(was: dict, is_: dict) -> dict:
    return {key: (was[key], is_[key]) for key in was.keys() & is_.keys() if was[key] != is_[key]}


def _settle(seen: _Seen, labels: tuple) -> None:
    """A new step empties Houdini's redo list: what was undone before it is undone for good. A later step of the same
    name in the same place must not stand for it."""
    for edit in list(seen.edits):
        stands = edit.step.stands(labels)
        if stands is False:
            seen.edits.remove(edit)
        elif stands is None:
            edit.step = LOST
        edit.taken = {key: step if step.stands(labels) else LOST for key, step in edit.taken.items() if step.stands(labels) is not False}


def _keep(hou: Any, first: Optional[tuple]) -> None:
    global _taking
    seen, pic = _now(), picture(hou)
    taking, _taking = _taking, None
    seen.labels = None                  # until all of this has been looked at
    if first is not None and first[0] is not seen:
        return                          # it opened another scene
    if first is None or pic is None:
        seen.missed += 1
        return
    was, prints = first[1], first[2]
    made, gone = pic.rows.keys() - was.rows.keys(), was.rows.keys() - pic.rows.keys()
    wires, bypass, shown, name = (_changed({i: getattr(r, k) for i, r in was.rows.items()}, {i: getattr(r, k) for i, r in pic.rows.items()})
                            for k in ("wires", "bypass", "shown", "name"))
    flags = []
    for old, new in ((was.shows, pic.shows), (was.renders, pic.renders)):
        networks = (old.keys() | new.keys()) & was.rows.keys() & pic.rows.keys()
        flags.append(_changed({i: old.get(i) for i in networks}, {i: new.get(i) for i in networks}))
    edit = Edit(Step((), ()), wires, *flags, bypass, shown, {id_: pair for id_, pair in name.items() if id_ not in seen.born})
    step = _new_labels(was.labels, pic.labels)
    if step is None or not all(map(undo_record.ours, step.labels)):
        # the artist worked while this ran, or it left steps that can't be told from theirs
        seen.missed += bool(made or gone or edit.name or any(getattr(edit, kind) for kind in KINDS))
        return
    if step.labels:
        _settle(seen, was.labels)
    clean = {id_ for id_, text in prints.items() if text in seen.made[id_].prints}
    if taking is None:
        lost = [i for i in gone if i not in seen.born and was.rows[i].parent not in gone]
        if lost:
            seen.deleted.append((step, lost))
        edit.step = step
        for id_ in made:
            if pic.rows[id_].parent in made or _inside(pic, pic.rows[id_].parent, clean) is not None:
                continue
            keep = len(seen.made) < MOST_MADE
            seen.made[id_] = Made({_print(hou, seen, id_, pic.rows[id_])} if keep else set(), replaced=bool(gone - seen.born))
        seen.born |= made
        for id_ in seen.born & pic.rows.keys():
            for kind in KINDS:
                if id_ in made or id_ in getattr(edit, kind):
                    seen.ours.setdefault((kind, id_), set()).add(_at(pic, kind, id_))
        if edit.name or any(getattr(edit, kind) for kind in KINDS):
            seen.edits.append(edit)
        if len(seen.edits) > MOST_EDITS:
            del seen.edits[0]
            seen.missed += 1
    else:
        for old, key in taking:
            old.taken[key] = step
            if _at(pic, *key) not in seen.ours.get(key, ()):        # it went back to what the artist had set
                clean.discard(_inside(pic, key[1], clean))
    # A new name is silently in the code of every node that is wired to the renamed one or refers to it: read them all.
    named = bool(gone) or any((was.rows[i].name, was.rows[i].parent) != (pic.rows[i].name, pic.rows[i].parent) for i in was.rows.keys() & pic.rows.keys())
    for id_, text in _prints(hou, seen, pic, again=named).items():
        if id_ in clean:
            seen.made[id_].prints.add(text)
        if id_ in clean or id_ in made:
            seen.made[id_].rendered = bool(_ask(hou.nodeBySessionId(id_), "isRenderFlagSet"))
    _keep_small(hou, seen, first[3])
    seen.labels = pic.labels


# -- what would go -------------------------------------------------------------------------------------

def plan(hou: Any, items: Any = ()) -> Plan:
    """``items``: the settings that go back in the same step (touched/back.py). Reads only."""
    seen = _now()
    out = Plan(missed=seen.missed)
    if not (seen.edits or seen.made or seen.deleted):
        return out
    pic = picture(hou)
    if pic is None:
        out.missed += 1
        out.deleted = sum(len(ids) for _, ids in seen.deleted)
        return out
    out.deleted = sum(i not in pic.rows for step, ids in seen.deleted if step.stands(pic.labels) is not False for i in ids)
    return _Planner(hou, seen, pic, items, out).run()


class _Planner:
    def __init__(self, hou, seen, pic, items, out):
        self.hou, self.seen, self.pic, self.out = hou, seen, pic, out
        self.going_back = {(i.path, i.setting): i.then for i in items}
        self.there = {id_: made for id_, made in seen.made.items() if id_ in pic.rows}
        self.nodes = {id_: hou.nodeBySessionId(id_) for id_ in self.there}
        self.why: Dict[int, str] = {}           # made nodes that stay
        self.held: set = set()                  # those of them that no wire or flag may be taken from
        self.users: Dict[int, dict] = {}        # made node -> {node that uses it: how}
        self.backs: Dict[tuple, tuple] = {}     # (kind, id) -> (then, why no further, by itself)

    def path(self, id_: int) -> str:
        return self.hou.nodeBySessionId(id_).path()

    def run(self) -> Plan:
        out = self.out
        out.made = {node.path() for node in self.nodes.values()}
        prints = _prints(self.hou, self.seen, self.pic, again=True)
        for id_, made in self.there.items():
            self.why.update({id_: why} if (why := self._own_reason(id_, made, prints.get(id_))) else {})
        self.held |= self.why.keys()
        self._find_users()
        while True:
            before = len(self.why), len(self.held)
            self._by_name()
            self._unwind_all()
            self._wired()
            if before == (len(self.why), len(self.held)):
                break
        goes = self._goes()
        out.nodes = sorted((self.nodes[id_].path(), id_) for id_ in goes)
        out.along = sorted((self.path(id_), what) for id_, those in _theirs(self.seen, _small(self.hou, self.seen)).items()
                           if _inside(self.pic, id_, goes) is not None for what in those)
        for (kind, id_), (then, why, alone) in sorted(self.backs.items()):
            now = self._value(kind, id_)
            if then != now:
                out.backs.append(Back(kind, self.path(id_), id_, now, then, alone))
            if why and why != STAYS and not self._as_before(kind, id_, then, why):
                out.left.append((self.path(id_) + {"wires": ", its wires", "bypass": ", its bypass flag", "renders": ", the render flag"}.get(kind, ", the display flag"), why))
        for id_ in sorted({key for edit in self.seen.edits for key in edit.name} & self.pic.rows.keys()):
            at = now = self.pic.rows[id_].name
            for edit, _ in self._edits("name", id_):
                at = edit.name[id_][0] if edit.name[id_][1] == at else at
            if at != now:
                out.left.append((self.path(id_), RENAMED % at))
        out.left += sorted((self.nodes[id_].path(), why) for id_, why in self.why.items())
        return out

    def _goes(self) -> set:
        return self.there.keys() - self.why.keys()

    # -- a node by itself
    def _own_reason(self, id_: int, made: Made, text: Optional[str]) -> str:
        node = self.nodes[id_]
        if made.replaced or any(n.sessionId() not in self.seen.born for n in node.allSubChildren(True, False)) and text in made.prints:
            return REPLACED
        if not made.prints:
            return TOO_MANY
        if text not in made.prints or _ask(node, "isRenderFlagSet") and not made.rendered:
            return TOUCHED
        if _on_a_take(node, self.hou):
            return TAKE
        if _shut(node):
            return SHUT
        for bundle in _ask(self.hou, "nodeBundles", default=()) or ():
            if any(_inside(self.pic, n.sessionId(), (id_,)) for n in _ask(bundle, "nodes", default=()) or ()):
                return BUNDLED
        return ""

    # -- who names it
    def _find_users(self) -> None:
        goes = self._goes()
        if not goes:
            return
        names, prims = {}, {}
        for id_ in goes:
            names[id_] = re.compile(r"(?<!\w)%s(?!\w)" % re.escape(self.nodes[id_].name()))
            made = _prims(self.nodes[id_])
            if made:
                prims[id_] = re.compile("(?:%s)(?!\\w)" % "|".join(map(re.escape, sorted(made))))
            for other in _ask(self.nodes[id_], "dependents", default=()) or ():
                path = other.path()
                above = self.nodes[id_].path().startswith(path.rstrip("/") + "/")
                if not above and not any(at[0] == path for at in self.going_back):
                    self._use(id_, other.sessionId(), NAMED)
        for other in self.hou.node("/").allSubChildren(True, False):
            text = self._texts(other)
            stars = _stars(text)
            for id_ in goes if text else ():
                if names[id_].search(text) or any(fnmatchcase(self.nodes[id_].name(), star) for star in stars):
                    self._use(id_, other.sessionId(), NAMED)
                elif id_ in prims and prims[id_].search(text):
                    self._use(id_, other.sessionId(), PRIM)
        source = _ask(self.hou, "sessionModuleSource", default="") or ""
        for id_ in goes:
            if isinstance(source, str) and names[id_].search(source):
                self._use(id_, None, NAMED)

    def _use(self, id_: int, user: Optional[int], how: str) -> None:
        if user is None or _inside(self.pic, user, (id_,)) is None:
            self.users.setdefault(id_, {}).setdefault(user, how)

    def _texts(self, node: Any) -> str:
        """Everything typed in the node's settings, as it will be."""
        found = []
        path = node.path()
        for parm in node.parms():
            then = self.going_back.get((path, parm.name()))
            if then is None and _at_default(parm):
                continue
            try:
                state = then or record.typed(parm, self.hou)
            except Exception:  # noqa: BLE001 -- a button or a folder holds no text
                _log.debug("wiring: a setting has no text", exc_info=True)
                continue
            found += [state["raw"]] if isinstance(state.get("raw"), str) else []
            found += [str(key[1]) for key in state.get("keys") or () if isinstance(key[1], str)]
        return "\n".join(found)

    def _by_name(self) -> None:
        """A use by a node that goes too is none."""
        goes = self._goes()
        for id_ in list(goes):
            for user, how in self.users.get(id_, {}).items():
                if user is None or _inside(self.pic, user, goes) is None:
                    self.why[id_] = how % ("a script in this scene" if user is None else self.path(user))
                    self.held.add(id_)
                    return self._by_name()
        return None

    # -- wires and flags, from the newest edit down
    def _value(self, kind: str, id_: int) -> Any:
        return _at(self.pic, kind, id_)

    def _edits(self, kind: str, id_: int) -> list:
        """The edits of this one that still stand, the newest first: (edit, whether it is sure)."""
        found = []
        for edit in reversed(self.seen.edits):
            if id_ not in getattr(edit, kind):
                continue
            taken = edit.taken.get((kind, id_))
            stands = edit.step.stands(self.pic.labels)
            if stands is False or taken is not None and taken.stands(self.pic.labels):
                continue
            found.append((edit, bool(stands) and taken is None or stands and taken.stands(self.pic.labels) is False))
        return found

    def _as_before(self, kind: str, id_: int, now: Any, why: str) -> bool:
        """It has the value from before SYNAPSE all the same, so there is nothing to say."""
        origin = None
        for edit, _ in self._edits(kind, id_):
            then, left = getattr(edit, kind)[id_]
            if origin and left != origin[0]:
                return False                # somebody else set it in between
            origin = (then,)
        return why in (SINCE, UNSURE) and origin == (now,)

    def _unwind_all(self) -> None:
        self.backs, goes = {}, self._goes()
        for kind in KINDS:
            for id_ in {key for edit in self.seen.edits for key in getattr(edit, kind)}:
                home = id_ if kind in FLAGS or id_ not in self.pic.rows else self.pic.rows[id_].parent
                if _inside(self.pic, home, self.why) is not None:
                    continue                # inside a setup that stays, everything stays
                if id_ in self.pic.rows and _inside(self.pic, id_, goes) is None and self._edits(kind, id_):
                    self.backs[kind, id_] = self._unwind(kind, id_, goes)

    def _unwind(self, kind: str, id_: int, goes: set) -> tuple:
        now = at = self._value(kind, id_)
        why = ""
        for edit, sure in self._edits(kind, id_):
            then, left = getattr(edit, kind)[id_]
            why = (SINCE if left != at else UNSURE if not sure else self._barred(kind, id_, at, then))
            if why:
                break
            at = then
        node = self.hou.nodeBySessionId(id_)
        if at != now and _shut(node if kind not in FLAGS else self.hou.nodeBySessionId(at or now)):
            return now, SHUT, False
        if kind == "wires" and at != now and _closes_up(node):
            rest = [w[1:] for w in now if w[1] not in {("node", g) for g in goes}]
            return (at, why, True) if rest == [w[1:] for w in at] else (now, CLOSES, False)
        if kind in FLAGS and at is None and now is not None and now not in goes:
            return now, why or ALONE, False
        return at, why, False

    def _barred(self, kind: str, id_: int, at: Any, then: Any) -> str:
        """Why it can't go from ``at`` back to ``then``."""
        if kind in FLAGS:
            if at in self.held:
                return KEEPS
            row = self.pic.rows.get(then)
            return "" if then is None or row is not None and row.parent == id_ else GONE
        if kind != "wires":
            return ""
        had, has = {w[1] for w in at}, {w[1] for w in then}
        if id_ in self.why and had - has:
            return STAYS                    # what hangs on a node that stays may get its data through this wire
        if any(what == "node" and i in self.held for what, i in had - has):
            return KEEPS
        for what, i in has:
            if what == "node" and (i not in self.pic.rows or self.pic.rows[i].parent != self.pic.rows[id_].parent):
                return GONE
        now = self.pic.rows[id_].wires
        return DOT if any(w[1][0] == "dot" and w not in now for w in then) else ""

    # -- what hangs on a node that would go
    def _wired(self) -> None:
        goes = self._goes()
        for id_ in goes:
            for wire in _ask(self.nodes[id_], "outputConnections", default=()) or ():
                if not _is_node(wire.outputItem(), self.hou):
                    self.why[id_] = WIRED % "a dot"
        for id_, row in self.pic.rows.items():
            if _inside(self.pic, id_, goes) is not None:
                continue
            wires = self.backs.get(("wires", id_), (row.wires,))[0]
            for _, (what, source), _ in wires:
                if what == "node" and source in goes:
                    self.why.setdefault(source, WIRED % self.path(id_))
        for kind, network, now in [(kind, *pair) for kind in FLAGS for pair in getattr(self.pic, kind).items()]:
            if _inside(self.pic, network, goes) is not None:
                continue
            then = self.backs.get((kind, network), (now,))[0]
            stay = any(row.parent == network and id_ not in goes for id_, row in self.pic.rows.items())
            if stay and now in goes and (then is None or then in goes):
                self.why.setdefault(now, SHOWN)
            elif stay and then in goes:
                self.why.setdefault(then, SHOWN)


def _shut(node: Any) -> bool:
    from ..server import deep_hands
    return deep_hands.is_shut(node) or capture._in_asset(node)


_PATH = re.compile(r"(?:\.{1,2}/|/\w+/)[^\s\"';,]*")
_WORDS = re.compile(r"[\w*?^ ]+")


def _stars(text: str) -> set:
    """What may stand for several nodes at once: ``../wall*``, or ``wall*`` where a setting holds nothing but names."""
    found = {path.rsplit("/", 1)[1] for path in _PATH.findall(text)}
    for line in text.splitlines():
        if _WORDS.fullmatch(line):
            found |= {word.lstrip("^") for word in line.split() if re.search(r"\w", word)}
    return {word for word in found if "*" in word or "?" in word}


def _on_a_take(node: Any, hou: Any) -> bool:
    """A take holds values that don't show while another one is on."""
    takes = [take for take in _ask(getattr(hou, "takes", None), "takes", default=()) or () if _ask(take, "parent") is not None]
    return bool(takes) and any(_ask(take, "hasParmTuple", parms) for one in (node, *node.allSubChildren(True, False))
                               for parms in one.parmTuples() for take in takes)


def _at_default(parm: Any) -> bool:
    try:
        return bool(parm.isAtDefault(True, True))
    except Exception:  # noqa: BLE001 -- then it is read
        _log.debug("wiring: a default can't be read", exc_info=True)
        return False


def _closes_up(node: Any) -> bool:
    return bool(_ask(node.type(), "hasUnorderedInputs")) or (_ask(node.type(), "maxNumInputs") or 0) > _MANY


def _prims(node: Any) -> set:
    """The prims that a Solaris node makes, as far as that is known without a cook."""
    found: set = set()
    for lop in (node, *node.allSubChildren(True, False)):
        if lop.type().category().name() != "Lop":
            continue
        for name in ("primpath", "primname", "destpath"):
            parm = lop.parm(name)
            text = _ask(parm, "unexpandedString") if parm is not None else None
            if isinstance(text, str) and text.startswith("/") and "`" not in text:
                found.add(text.replace("${OS}", lop.name()).replace("$OS", lop.name()).rstrip("/"))
        if _ask(lop, "needsToCook", default=True):
            continue
        made = {str(path) for path in _ask(lop, "lastModifiedPrims", default=()) or ()}
        above = lop.input(0)
        stage = _ask(above, "stage") if above is not None and not _ask(above, "needsToCook", default=True) else None
        if stage is not None:
            made = {path for path in made if not stage.GetPrimAtPath(path)}
        found |= made
    found = {path for path in found if "$" not in path and len(path) > 1}
    return {path for path in found if not any(other.startswith(path + "/") for other in found)}


# -- doing it ------------------------------------------------------------------------------------------

def do(wanted: Plan, hou: Any) -> None:
    """Call it inside one undo group. Raises when the scene isn't exactly what the plan says afterwards."""
    global _taking
    seen, was = _now(), picture(hou)
    if was is None:
        raise ValueError("there is no picture of the scene")
    gone = {id_ for _, id_ in wanted.nodes}
    for back in wanted.backs:
        node = hou.nodeBySessionId(back.id)
        if back.kind == "wires" and not back.by_itself:
            _rewire(node, back, hou)
        elif back.kind in FLAGS and back.then is not None:
            getattr(hou.nodeBySessionId(back.then), "setDisplayFlag" if back.kind == "shows" else "setRenderFlag")(True)
        elif back.kind == "bypass":
            node.bypass(back.then)
        elif back.kind == "shown":
            node.setDisplayFlag(back.then)
    for _, id_ in wanted.nodes:
        hou.nodeBySessionId(id_).destroy()
    _check(wanted, was, picture(hou), gone)
    keys = {(back.kind, back.id) for back in wanted.backs}
    _taking = [(edit, key) for edit in seen.edits for key in keys if key[1] in getattr(edit, key[0])]


def _rewire(node: Any, back: Back, hou: Any) -> None:
    now, then = ({w[0]: w[1:] for w in wires} for wires in (back.now, back.then))
    for index in sorted(now.keys() | then.keys()):
        if now.get(index) == then.get(index):
            continue
        if index not in then:
            node.setInput(index, None)
            continue
        (what, which), output = then[index]
        node.setInput(index, hou.nodeBySessionId(which) if what == "node" else node.parent().indirectInputs()[which], output)


def _check(wanted: Plan, was: Picture, is_: Optional[Picture], gone: set) -> None:
    """Nothing else may have changed: no node of the artist's lost, no wire, no flag."""
    if is_ is None:
        raise ValueError("there is no picture of the scene")
    backs = {(back.kind, back.id): back for back in wanted.backs}
    stay = {id_: row for id_, row in was.rows.items() if _inside(was, id_, gone) is None}
    if stay.keys() != is_.rows.keys():
        raise ValueError("other nodes went or came")
    for id_, row in stay.items():
        new = is_.rows[id_]
        for kind in ("wires", "bypass", "shown"):
            back = backs.get((kind, id_))
            then, there = back.then if back else getattr(row, kind), getattr(new, kind)
            if back is not None and back.by_itself:
                then, there = [w[1:] for w in then], [w[1:] for w in there]
            if then != there:
                raise ValueError("%s of %s isn't as it should be" % (kind, row.name))
        if (new.name, new.parent) != (row.name, row.parent):
            raise ValueError("%s was renamed or moved" % row.name)
    for kind, network, now in [(kind, *pair) for kind in FLAGS for pair in getattr(was, kind).items()]:
        back = backs.get((kind, network))
        then = back.then if back else now
        if network in is_.rows and then is not None and then not in gone and getattr(is_, kind).get(network) != then:
            raise ValueError("%s: %s isn't where it should be" % (was.rows[network].name, kind))
