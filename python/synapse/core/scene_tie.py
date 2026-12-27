"""A request works only in the scene it was asked in.

A model turn and a setup of the panel's own do their work from a second thread and wait for Houdini's
main thread between the steps, so the artist can open another scene in between. Each gets a :class:`Tie`
while the scene it is about is open. Once another scene has opened (File > New, File > Open), the tie is
cut, and the next step is refused before it starts: ``run_on_main`` and every tool call look here first.

Saving, also under another name, keeps the scene and the tie. A request whose own call opens a scene goes
on in that one. What an outside program asks for has no tie and isn't stopped.

Free of ``hou``: whoever watches passes it (:func:`watch`).
"""
from __future__ import annotations

import logging
import threading
import weakref
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar

logger = logging.getLogger(__name__)

#: What a refused step answers. The model gets it too, if it is still there to read it.
REFUSED = ("Another scene was opened while this request ran, so this step was not done. The request belongs to "
           "the scene that was open before. Do not send it again.")
_KEPT = 64

_lock = threading.Lock()
_ties: "weakref.WeakSet[Tie]" = weakref.WeakSet()
_by_token: "OrderedDict[str, Tie]" = OrderedDict()      # also of requests that are over: a late call can still arrive
_now: ContextVar = ContextVar("synapse_scene_tie", default=None)
_watched = None


class SceneLeft(RuntimeError):
    """A step of a request whose scene is not open any more. It did not start."""

    def __init__(self):
        super().__init__(REFUSED)


class Tie:
    """Between one request and the scene open now. Make it on Houdini's main thread, as the request starts."""

    def __init__(self):
        self.cut = False
        with _lock:
            _ties.add(self)


def current() -> "Tie | None":
    """The tie of the request behind the running step, or None."""
    return _now.get()


def is_cut(owner) -> bool:
    """Whether another scene has opened since ``owner`` (it keeps its tie as ``_scene_tie``) began."""
    return getattr(getattr(owner, "_scene_tie", None), "cut", False) is True


def check() -> None:
    """Raise :class:`SceneLeft` when the running step belongs to a scene that is not open any more."""
    tie = _now.get()
    if tie is not None and tie.cut:
        raise SceneLeft


@contextmanager
def during(tie):
    """What runs inside belongs to ``tie``, or with None to no request."""
    held = _now.set(tie)
    try:
        yield tie
    finally:
        _now.reset(held)


def follow(fn, tie=None):
    """``fn`` for another thread, with ``tie``, or with the running step's own, also when it has none."""
    tie = tie or _now.get()

    def run():
        with during(tie):
            return fn()
    return run


def delivering(on_main):
    """``on_main`` for a result: it has to arrive in whatever scene is open, or the panel would wait for it."""
    def deliver(fn):
        with during(None):
            return on_main(fn)
    return deliver


def name(token: str, tie: Tie) -> None:
    """Calls that carry ``token`` (core/request_scope.py) belong to ``tie``."""
    with _lock:
        _by_token[token] = tie
        while len(_by_token) > _KEPT:
            _by_token.popitem(last=False)


def named(token) -> "Tie | None":
    with _lock:
        return _by_token.get(token) if isinstance(token, str) else None


def scene_opened() -> None:
    """Another scene is open. Only the request whose own step opened it goes on. Safe to call twice."""
    own = _now.get()
    with _lock:
        for tie in _ties:
            if tie is not own:
                tie.cut = True


def watch(hou) -> None:
    """Follow File > New and File > Open for as long as Houdini runs, also with the panel closed."""
    global _watched
    if _watched is hou:
        return
    try:
        kinds = hou.hipFileEventType
        opened = (kinds.AfterClear, kinds.AfterLoad)

        def noticed(event, *_):
            if event in opened:
                scene_opened()
        hou.hipFile.addEventCallback(noticed)
        _watched = hou
    except Exception:  # noqa: BLE001 -- the panel's own scene event still tells it
        logger.warning("opening a scene is not noticed", exc_info=True)
