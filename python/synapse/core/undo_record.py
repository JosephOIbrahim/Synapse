"""Which steps in Houdini's undo list belong to which typed request.

A step's label can't show who made it: two edits can share one. So while a request of the
panel runs, every step it leaves gets a mark no other edit has, "(request 3fa91c, step 2)",
and the marks are kept here. ``take_back`` undoes a whole request, and only when its marked
steps are the newest in the list, all there and with no edit between them. It looks again after
every step. The one thing it passes on the way is a change of selection, which Houdini lists as
a step as well and which changes no node.

One block around a whole request isn't safe: Houdini handles the artist's clicks between two
tool calls, so an open block would swallow their edit too, and finished steps can't be joined.

Free of ``hou``: whoever calls passes ``hou.undos``. The artist's line stays in memory, for the
reply in the chat. It is in no label, no file and no scene.
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
import weakref
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

_MARK = re.compile(r" \(request ([0-9a-f]{6}), step (\d+)\)$")
_KEPT = 50
#: The step that starts a background cache. It has no mark, so "undo that" never takes it back.
START_CACHE = "SYNAPSE: start cache"
#: What Houdini calls the steps that only select something (measured on 22.0.508). Whole names with their
#: capitals, never a pattern: every other step may be an edit.
_SELECTING = frozenset({
    "Change Selection", "Clear Node Selection",  # a script
    "Change selection",                          # a click on a node, or a box drawn over some
    "Clear selection",                           # a click on empty space
    "Clear DopeSheet Selection",                 # a click in the timeline's menu area
})
#: The labels of SYNAPSE's own steps that don't start with its name.
_OURS = frozenset({"Import World Labs Gaussian splat"})
_lock = threading.Lock()
_requests: "list[Request]" = []
_older: "list[Request]" = []                     # beyond _KEPT: too old for "undo that", and part of "undo everything"
_first = ""                                      # the first marked step since this scene was opened
_outside = 0                                     # calls since then that belong to no request of a panel
_lines = 0                                       # lines typed to SYNAPSE so far
#: What looks at the scene around each step (touched/wiring.py): called with ``undos``, gives a context.
watcher = None
_panel_call: ContextVar[bool] = ContextVar("synapse_undo_panel_call", default=False)


@dataclass
class Request:
    line: str
    id: str = field(default_factory=lambda: secrets.token_hex(3))
    opened: int = 0
    steps: list = field(default_factory=list)    # labels, the oldest first
    did: list = field(default_factory=list)      # the _Step of each label
    made: list = field(default_factory=list)     # (path, session id) of the nodes it created
    silent: bool = False                         # a call ran and left no step
    unlisted: bool = False                       # a call ran while undo was off
    files: bool = False                          # it may have written files
    over: bool = False                           # taken back, or the artist was told it can't be
    turn: int = 0                                # how many lines had been typed when it began
    panel: "weakref.ref | None" = None           # where it was typed


def plain(label):
    """The label without the mark."""
    return _MARK.sub("", label) if isinstance(label, str) else label


def own(label) -> bool:
    """A step of SYNAPSE's that no request in a panel made: a button, or a call from another program."""
    return _owner(label) is None and label != START_CACHE and (label.lower().startswith("synapse") or label in _OURS)


def marked(label) -> bool:
    """It has a request's mark, which no other step has."""
    return _owner(label) is not None


def ours(label) -> bool:
    """A step of SYNAPSE's of any kind, or one that only selects."""
    return marked(label) or own(label) or label == START_CACHE or label in _SELECTING


def labels(undos):
    """Houdini's undo list, the newest first, or None while undo is off or unreadable."""
    return _labels(undos)


def _owner(label):
    found = _MARK.search(label) if isinstance(label, str) else None
    return found and found.group(1)


def _ref(panel):
    try:
        return weakref.ref(panel)
    except TypeError:                            # none given
        return None


def begin(line: str, panel=None) -> Request:
    """A new request starts. The steps of the panel's calls belong to it until the next one, so
    begin it only while holding the one slot all panels share (host/panel_workers.py)."""
    request = Request(" ".join(str(line or "").split()), panel=_ref(panel))
    with _lock:
        request.turn = _lines
        if _requests and not (_requests[-1].steps or _requests[-1].silent):
            _requests.pop()                      # a question, or nothing it did went through
        _requests.append(request)
        _older.extend(r for r in _requests[:-_KEPT] if r.steps or r.silent)
        del _requests[:-_KEPT]
    return request


def heard() -> None:
    """The artist typed another line to SYNAPSE."""
    global _lines
    with _lock:
        _lines += 1


def typed() -> int:
    """How many lines were typed so far. A request that began after a line has a higher ``turn``."""
    return _lines


def just_now(request) -> bool:
    """Nothing was typed since the line that began this request."""
    return request.turn == _lines


def latest() -> "Request | None":
    """The request that began last, also one that changed nothing."""
    with _lock:
        return _requests[-1] if _requests else None


def requests(undos=None) -> "list[Request]":
    """The requests that can still be meant by "undo that", the oldest first. One that was taken
    back counts again once the artist has redone it."""
    there = {_owner(label) for label in _labels(undos) or ()}
    with _lock:
        return [r for r in _requests if (r.steps or r.silent) and (not r.over or r.id in there)]


def forget() -> None:
    global _first, _outside
    with _lock:
        _requests.clear()
        _older.clear()
        _first, _outside = "", 0


def new_scene(running: bool = True) -> None:
    """Another scene is open: its undo list holds none of the steps. A request that is still ``running``
    keeps its id. One that ended goes too, or a later step without a request would get its name."""
    global _first, _outside
    with _lock:
        _older.clear()
        _first, _outside = "", 0
        del _requests[:-1 if running else None]
        for request in _requests:
            request.steps, request.did, request.made = [], [], []
            request.silent = request.unlisted = request.files = False


@contextmanager
def panel_call():
    """What runs inside was started by the panel, not by an outside program."""
    token = _panel_call.set(True)
    try:
        yield
    finally:
        _panel_call.reset(token)


def _labels(undos, which="undoLabels"):
    try:
        return tuple(getattr(undos, which)()) if undos is not None and undos.areEnabled() else None
    except Exception as exc:  # noqa: BLE001 -- unreadable: nothing is claimed from it
        logger.debug("undo labels unreadable: %s", exc)
        return None


class _Step:
    """One tool call of the current request. ``label`` is what its undo group is named."""

    def __init__(self, request, label):
        self.request, self.words, self.made, self.files = request, "", (), False
        self.tidy = False                        # it only arranged what the others made
        self.sets = ""                           # it only gave settings of this node other values
        self.ran = self.refused = False          # the tool started; it answered that it did nothing
        self.label = label
        if request is not None:
            with _lock:
                request.opened += 1
                self.label = "%s (request %s, step %d)" % (label, request.id, request.opened)


@contextmanager
def writes(undos, label=""):
    """Around everything SYNAPSE writes into the scene outside ``step``: a button, the tidying after a turn, a repair.
    What isn't inside one of the two counts as the artist's own work afterwards, and "undo everything" leaves it and
    says that they changed it. ``label``: its undo step. Without one the caller opens its own, or leaves none."""
    with watcher(undos) if watcher is not None and undos is not None else nullcontext():
        with undos.group(label) if label and undos is not None else nullcontext():
            yield


@contextmanager
def step(label, undos):
    """``_step``, seen by the watcher."""
    with (watcher(undos) if watcher is not None else nullcontext()), _step(label, undos) as made:
        yield made


@contextmanager
def _step(label, undos):
    """Name a call's undo group, and after it look whether it left a step. Outside a panel
    call the label stays as it is. Open it around the group, on Houdini's main thread."""
    global _first, _outside
    with _lock:
        request = _requests[-1] if _requests and _panel_call.get() else None
    undone = bool(_first) and _first in (_labels(undos, "redoLabels") or ())
    made = _Step(request, label)
    try:
        yield made
    finally:
        if undone and not {_first} & {*(_labels(undos) or (_first,)), *(_labels(undos, "redoLabels") or ())}:
            _first = ""                          # all of it was undone by hand, and this step emptied the redo list
        if request is None:
            _outside += bool(made.ran and not made.refused)
        else:
            now = _labels(undos)
            if now and now[0].endswith(made.label):
                _first = _first or now[0]
                request.steps.append(now[0])
                request.did.append(made)
            elif made.ran and not (made.refused and now is not None):
                request.silent = True
            request.unlisted = request.unlisted or made.ran and now is None
            request.made.extend(made.made)
            request.files = request.files or made.files


@contextmanager
def build(label, undos):
    """``step`` with its undo group, for what the panel builds itself, without a tool call."""
    with panel_call(), step(label, undos) as made:
        made.ran = True
        try:
            with undos.group(made.label) if undos is not None else nullcontext():
                yield made
        except Exception:
            made.refused, made.made = True, ()   # it took away what it had made
            raise


def ids(*nodes):
    """Nodes as a step keeps them. The id tells one from a later node of the same name."""
    return tuple((node.path(), node.sessionId() if hasattr(node, "sessionId") else None) for node in nodes)


#: The step that puts settings back to before SYNAPSE (touched/back.py). Undoing it brings SYNAPSE's values back.
PUT_BACK = "SYNAPSE: take back changes"
#: How ``take_back`` ended.
TAKEN, NOTHING, NO_STEP, GONE, NEWER, BETWEEN, CUT, OFF, STOPPED = (
    "taken", "nothing", "no step", "gone", "newer", "between", "cut", "off", "stopped")


@dataclass(frozen=True)
class Outcome:
    how: str
    request: "Request | None" = None
    steps: int = 0          # of its steps, how many were undone
    selecting: int = 0      # changes of selection undone on the way
    earlier: int = 0        # steps the artist had undone before
    label: str = ""         # the step in the way
    presses: int = 0        # Ctrl+Z it would take from here, their own steps included


def look(undos) -> Outcome:
    """What ``take_back`` would do now. Changes nothing."""
    known = requests(undos)
    if not known:
        return Outcome(NOTHING)
    request = known[-1]
    if not request.steps:
        return Outcome(NO_STEP, request)
    labels = _labels(undos)
    if labels is None:
        return Outcome(OFF, request)
    where = [i for i, label in enumerate(labels) if _owner(label) == request.id]
    if not where:
        return Outcome(GONE, request)
    first, last = where[0], where[-1]
    there = [labels[i] for i in reversed(where)]
    if there != request.steps[:len(there)]:      # the oldest fell off the list, or it isn't as we left it
        return Outcome(CUT, request)
    others = [i for i in range(last + 1) if i not in where]
    in_the_way = [i for i in others if labels[i] not in _SELECTING]
    if in_the_way:
        return Outcome(NEWER if in_the_way[0] < first else BETWEEN, request, label=plain(labels[in_the_way[0]]),
                       presses=last + 1)
    return Outcome(TAKEN, request, steps=len(there), selecting=len(others),
                   earlier=len(request.steps) - len(there), presses=last + 1)


def take_back(undos) -> Outcome:
    """Undo the last request that changed something: all its steps, or none."""
    plan = look(undos)
    if plan.how in (NO_STEP, GONE):
        plan.request.over = True                 # told once. The next order means the one before
    if plan.how != TAKEN:
        return plan
    before = _labels(undos)
    for done in range(1, plan.presses + 1):
        try:
            undos.performUndo()
            error = None
        except Exception as exc:  # noqa: BLE001 -- Houdini refused the step: stop and say so
            logger.warning("undo stopped: %s", exc)
            error = exc
        now = _labels(undos)
        if error is not None or now != before[done:]:
            whole = now == before[done:]
            return Outcome(STOPPED, plan.request, steps=done if whole else done - 1, earlier=plan.earlier,
                           presses=plan.presses)
    plan.request.over = True                     # the next order takes the one before
    return plan


# -- every request since the scene was opened ---------------------------------------------------------

@dataclass(frozen=True)
class Reach:
    """How far down Houdini's undo list SYNAPSE can go without undoing anybody else's step."""
    how: str                                     # TAKEN when there is something to undo
    requests: tuple = ()                         # those that would go, the newest first, each with all its steps
    labels: tuple = ()                           # the steps to undo, the newest first
    selecting: int = 0                           # changes of selection among them
    others: tuple = ()                           # steps among them that no request made: a button's, or another program's
    stop: str = ""                               # the step in the way below them, or "" at the end of the list
    cut: "Request | None" = None                 # the next request can't go whole: that step is in it, or the list is shorter
    stay: tuple = ()                             # older requests with steps still in the list, the newest first
    all: bool = False                            # nothing SYNAPSE did since the scene was opened lies outside it
    loose: tuple = ()                            # requests that did something without an undo step
    outside: bool = False                        # so may work that no request made
    files: bool = False                          # files may have been written

    def steps(self, request) -> int:
        return sum(_owner(label) == request.id for label in self.labels)


def reach(undos) -> Reach:
    """What ``take_back_all`` would undo now: whole requests, from the newest down to the first step that isn't
    theirs. Changes nothing. Where that leaves some of SYNAPSE's work, a step that had put settings back stays too:
    undone without what lies under it, it would bring SYNAPSE's values back."""
    got = _reach(undos, False)
    return got if got.all or not any(plain(label) == PUT_BACK for label in got.labels) else _reach(undos, True)


def _reach(undos, hold: bool) -> Reach:
    with _lock:
        since = [r for r in (*_older, *_requests) if r.steps or r.silent]
        first, outside = _first, _outside
    loose = tuple(r for r in reversed(since) if r.silent or r.unlisted)
    labels = _labels(undos)
    if labels is None:
        return Reach(OFF, loose=loose, outside=bool(outside))
    known = {r.id: r for r in since if r.steps}
    where: dict = {}
    for at, label in enumerate(labels):
        if _owner(label) in known:
            where.setdefault(_owner(label), []).append(at)
    went, end, at, stop, cut = [], 0, 0, "", None
    while at < len(labels):
        if labels[at] in _SELECTING:
            at += 1
            continue
        request = known.get(_owner(labels[at]))
        if hold and plain(labels[at]) == PUT_BACK:
            stop = PUT_BACK
            break
        if request is None:
            if own(labels[at]):
                at = end = at + 1
                continue
            stop = plain(labels[at])
            break
        mine = where[request.id]
        between = [i for i in range(at, mine[-1]) if i not in mine and labels[i] not in _SELECTING and not own(labels[i])]
        there = [labels[i] for i in reversed(mine)]
        if between or there != request.steps[:len(there)]:
            stop, cut = plain(labels[between[0]]) if between else "", request
            break
        went.append(request)
        at = end = mine[-1] + 1
    taken, below = labels[:end], labels[end:]
    stay = tuple(r for r in reversed(since) if r not in went and r.id in where)
    others = tuple(label for label in taken if own(label))
    missed = outside > len(others) or any(own(label) or label == START_CACHE for label in below)
    theirs = bool(where) or any(map(own, labels))        # something of SYNAPSE's is in the list at all
    how = (TAKEN if taken else NOTHING if not (since or outside or theirs) else CUT if cut and not stop else
           NEWER if theirs else NO_STEP if not known else GONE)
    return Reach(how, tuple(went), taken, sum(label in _SELECTING for label in taken), others, stop, cut, stay,
                 first in taken and not (stay or loose or missed), loose, missed,
                 any(r.files for r in since))


@dataclass(frozen=True)
class Undone:
    how: str                                     # TAKEN, STOPPED, or NEWER when the list isn't the one that was shown
    requests: tuple = ()                         # those undone whole, the newest first
    part: "Request | None" = None                # the one it stopped in
    steps: int = 0                               # Houdini's steps undone, of any kind


def take_back_all(undos, plan: Reach) -> Undone:
    """Undo what ``plan`` showed, or nothing when something changed since. It looks again after every step, and
    never redoes on its own."""
    if reach(undos) != plan or plan.how != TAKEN:
        return Undone(NEWER)
    before, done, whole = _labels(undos), 0, True
    for count in range(1, len(plan.labels) + 1):
        try:
            undos.performUndo()
        except Exception as exc:  # noqa: BLE001 -- Houdini refused the step: stop and say so
            logger.warning("undo stopped: %s", exc)
            whole = False
        as_meant = _labels(undos) == before[count:]
        done = count if as_meant else done
        whole = whole and as_meant
        if not whole:
            break
    gone = set(before[:done])
    full = tuple(r for r in plan.requests if all(label in gone for label in plan.labels if _owner(label) == r.id))
    for request in full:
        request.over = True
    if whole:
        return Undone(TAKEN, full, steps=done)
    part = next((r for r in plan.requests if r not in full and any(_owner(label) == r.id for label in gone)), None)
    return Undone(STOPPED, full, part, done)
