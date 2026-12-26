"""Going down into networks inside networks, and saying what could not be opened.

Right after a scene opens, Houdini leaves the insides of nested locked assets
unloaded: ``children()`` is empty or short, and a path into one finds nothing.
A reader that takes that for "no nodes" calls a scene clean that it never read.

Every reader asks here. Opening an asset is the one thing done to the scene; it
runs with undo off and cooks nothing. It can't be interrupted, and Houdini has
no way to unload it again, so each call opens at most ``Opener.limit`` assets.
The rest are named, never passed over.

hou-free: ``hou`` is handed in.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, List, Optional, Tuple

from synapse.dive import walk

_log = logging.getLogger(__name__)

#: Assets one ordinary read may open. A read that looks for something may open more.
OPEN_LIMIT = 8
OPEN_LIMIT_FIND = 200
#: Seconds after which no further asset is opened.
OPEN_SECONDS = 1.0

LIMIT = "not opened"
REFUSED = "could not be opened"


def is_closed(node: Any) -> bool:
    """Whether Houdini has not loaded what is inside ``node``. Loads nothing. A
    node that has the question and fails to answer it counts as closed."""
    asked = getattr(node, "isDelayedDefinition", None)
    if not callable(asked):
        return False
    try:
        return asked() is True
    except Exception as exc:  # noqa: BLE001 -- unknown is never "open"
        _log.debug("deep_path: loaded or not: %s", exc)
        return True


class Opener:
    """What one call may open, and what it left closed."""

    def __init__(self, hou: Any = None, limit: int = OPEN_LIMIT, seconds: float = OPEN_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self._hou = hou
        self._clock = clock
        self._until = clock() + seconds
        self.limit = limit
        self.opened = 0
        self.closed: List[Tuple[str, str, str]] = []     # (path, asset type, LIMIT or REFUSED)

    def children(self, node: Any, may_open: bool = True) -> List[Any]:
        """The nodes one level inside ``node``. An asset that stays closed gives
        ``[]`` and is added to ``closed``."""
        if not is_closed(node):
            return list(node.children())
        why = LIMIT
        if may_open and self.opened < self.limit and self._clock() <= self._until:
            self.opened += 1
            kids = walk.children(node, self._hou)
            if not is_closed(node):
                return kids
            why = REFUSED
        entry = (node.path(), str(node.type().name()), why)
        if entry not in self.closed:
            self.closed.append(entry)
        return []


def node_at(hou: Any, path: str, opener: Optional[Opener] = None) -> Tuple[Any, str]:
    """``(node, "")``, or ``(None, why)`` with the last level that does exist.

    Only the assets on the way down are opened, never their neighbours."""
    node = hou.node(path)
    if node is not None:
        return node, ""
    parts = [part for part in str(path).split("/") if part]
    if not str(path).startswith("/") or ".." in parts:
        return None, "Couldn't find a node at %s" % path
    opener = opener or Opener(hou, limit=max(len(parts), 1))
    here = hou.node("/")
    for part in parts:
        base = here.path().rstrip("/")
        below = hou.node(base + "/" + part)
        if below is None and is_closed(here):
            below = next((kid for kid in opener.children(here) if kid.name() == part), None)
            if below is None and is_closed(here):
                return None, "%s %s, so %s could not be read" % (here.path(), opener.closed[-1][2], path)
        if below is None:
            return None, "Couldn't find %s inside %s" % (part, here.path())
        here = below
    return here, ""


def above(node: Any) -> List[Any]:
    """The networks ``node`` sits in, outermost first, without the root."""
    out: List[Any] = []
    parent = node.parent()
    while parent is not None and parent.path() != "/":
        out.append(parent)
        parent = parent.parent()
    return out[::-1]


def closed_line(closed: List[Tuple[str, str, str]], named: int = 3) -> str:
    """What was not opened, assets of one type together. ``""`` for nothing."""
    if not closed:
        return ""
    groups: dict = {}
    for path, kind, why in closed:
        groups.setdefault((why, kind), []).append(path)
    parts = []
    for (why, kind), paths in sorted(groups.items(), key=lambda g: (g[0][0] != REFUSED, -len(g[1]))):
        more = " and %d more of this type" % (len(paths) - 1) if len(paths) > 1 else ""
        parts.append("%s (%s)%s %s" % (paths[0], kind, more, why))
    left = len(parts) - named
    return "; ".join(parts[:named]) + ("; and %d more types" % left if left > 0 else "")
