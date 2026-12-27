"""Which steps in Houdini's undo list belong to which typed request.

A step's label can't show who made it: two edits can share one. So while a request of the
panel runs, every step it leaves gets a mark no other edit has, "(request 3fa91c, step 2)",
and the marks are kept here. ``take_back`` undoes a whole request, and only when its marked
steps are the newest in the list, all there and with nothing between them. It looks again
after every step. It never steps over an edit it didn't mark.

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
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

_MARK = re.compile(r" \(request ([0-9a-f]{6}), step (\d+)\)$")
_KEPT = 50
_lock = threading.Lock()
_requests: "list[Request]" = []
_panel_call: ContextVar[bool] = ContextVar("synapse_undo_panel_call", default=False)


@dataclass
class Request:
    line: str
    id: str = field(default_factory=lambda: secrets.token_hex(3))
    opened: int = 0
    steps: list = field(default_factory=list)    # labels, the oldest first
    did: list = field(default_factory=list)      # what each step was, in words
    made: list = field(default_factory=list)     # node paths it created
    silent: bool = False                         # a call did something and left no step
    unlisted: bool = False                       # so did one while undo was off
    files: bool = False                          # it may have written files


def plain(label):
    """The label without the mark."""
    return _MARK.sub("", label) if isinstance(label, str) else label


def _owner(label):
    found = _MARK.search(label) if isinstance(label, str) else None
    return found and found.group(1)


def begin(line: str) -> Request:
    """A new request starts. The steps of the panel's calls belong to it until the next one."""
    request = Request(" ".join(str(line or "").split()))
    with _lock:
        if _requests and not (_requests[-1].steps or _requests[-1].silent):
            _requests.pop()                      # a question, or nothing it did went through
        _requests.append(request)
        del _requests[:-_KEPT]
    return request


def requests() -> "list[Request]":
    """The requests that changed something, the oldest first."""
    with _lock:
        return [r for r in _requests if r.steps or r.silent]


def forget() -> None:
    with _lock:
        _requests.clear()


@contextmanager
def panel_call():
    """What runs inside was started by the panel, not by an outside program."""
    token = _panel_call.set(True)
    try:
        yield
    finally:
        _panel_call.reset(token)


def _labels(undos):
    try:
        return tuple(undos.undoLabels()) if undos is not None and undos.areEnabled() else None
    except Exception as exc:  # noqa: BLE001 -- unreadable: nothing is claimed from it
        logger.debug("undo labels unreadable: %s", exc)
        return None


class _Step:
    """One tool call of the current request. ``label`` is what its undo group is named."""

    def __init__(self, request, label):
        self.request, self.words, self.made, self.wrote, self.files = request, "", (), False, False
        self.label = label
        if request is not None:
            with _lock:
                request.opened += 1
                self.label = "%s (request %s, step %d)" % (label, request.id, request.opened)


@contextmanager
def step(label, undos):
    """Name a call's undo group, and after it look whether it left a step. Outside a panel
    call the label stays as it is. Open it around the group, on Houdini's main thread."""
    with _lock:
        request = _requests[-1] if _requests and _panel_call.get() else None
    made = _Step(request, label)
    try:
        yield made
    finally:
        if request is not None:
            now = _labels(undos)
            if now and now[0].endswith(made.label):
                request.steps.append(now[0])
                request.did.append(made.words)
            elif made.wrote:
                request.silent = True
                request.unlisted = request.unlisted or now is None
            request.made.extend(made.made)
            request.files = request.files or made.files


#: How ``take_back`` ended.
TAKEN, NOTHING, NO_STEP, GONE, NEWER, BETWEEN, CUT, OFF, STOPPED = (
    "taken", "nothing", "no step", "gone", "newer", "between", "cut", "off", "stopped")


@dataclass(frozen=True)
class Outcome:
    how: str
    request: "Request | None" = None
    steps: int = 0          # steps undone
    earlier: int = 0        # steps the artist had undone before
    label: str = ""         # the step in the way
    presses: int = 0        # Ctrl+Z it would take from here, their own steps included


def look(undos) -> Outcome:
    """What ``take_back`` would do now. Changes nothing."""
    with _lock:
        request = next((r for r in reversed(_requests) if r.steps or r.silent), None)
    if request is None:
        return Outcome(NOTHING)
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
    in_the_way = [i for i in range(last + 1) if i not in where]
    if in_the_way:
        return Outcome(NEWER if first else BETWEEN, request, label=plain(labels[in_the_way[0]]), presses=last + 1)
    return Outcome(TAKEN, request, steps=len(there), earlier=len(request.steps) - len(there))


def take_back(undos) -> Outcome:
    """Undo the last request that changed something: all its steps, or none."""
    plan = look(undos)
    if plan.how != TAKEN:
        return plan
    done, before = 0, _labels(undos)
    for done in range(1, plan.steps + 1):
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
                           presses=plan.steps)
    with _lock:
        if plan.request in _requests:
            _requests.remove(plan.request)       # the next order takes the one before
    return plan
