"""What SYNAPSE says about a Solaris network's progress (docs/PROGRESS.md). No hou, no Qt.

Four kinds of line and no others. Each repeats what was read, without working out what it
means:

1. ``wires_lines``: nodes with no wire path to the node on display, or below it, in one
   whole snapshot.
2. ``error_line`` and 3. ``warning_line``: a node's own message, read on the way up from
   the node on display.
4. ``counts_line``: how many objects, lights and cameras the last look read.

What a change did to the shot (new, gone, hidden, a material lost) is not said: three
examinations found false sentences of that sort after every repair. Nor are nodes counted
as added or removed: a fourth found that false for a node made again under its old name.
The full facts of the shot (sight/words.py) stand beside these lines instead.

``memory`` keeps the last look of each network for the session.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass

from ..scene_recipes import reader
from ..scene_recipes.receipt import CLIP            # a longer line is cut where it is shown
from . import words

ERROR_CHARS = 120
PATH_ROOM = 60             # for one node path inside a sentence
NOT_WHOLE = "The networks were not read whole, so nothing is said about wires."


@dataclass(frozen=True)
class Look:
    network: str
    network_id: "int | None"
    display: str
    ident: "int | None"                 # the display node's own, which survives a rename
    frame: "float | None"
    shot: object                        # shot.Shot
    snapshot: "reader.NetSnapshot"
    error: tuple = ()                   # (path, text)
    warnings: tuple = ()                # (path, text)


def look(found: dict, shot, snapshot) -> "Look | None":
    """The ``Look`` from what ``live.read`` filled in, or None when it named no display node."""
    if not found.get("display") or shot is None or snapshot is None:
        return None
    return Look(found.get("network", ""), found.get("network_id"), found["display"], found.get("ident"),
                found.get("frame"), shot, snapshot, tuple(found.get("error") or ()), tuple(found.get("warnings") or ()))


# -- the memory -------------------------------------------------------------------

class Memory:
    """The last look of each network. Three places reach it: a model turn, a panel action,
    and a typed request, on different threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self._looks: dict = {}

    def last(self, network: str) -> "Look | None":
        with self._lock:
            return self._looks.get(network)

    def keep(self, now: Look) -> None:
        with self._lock:
            self._looks[now.network] = now

    def forget(self, network: "str | None") -> None:
        """A look that was not kept: the older one is no longer the last, so it goes too.
        Without a network, the one looked at is not known, and every one goes."""
        with self._lock:
            if network:
                self._looks.pop(network, None)
            else:
                self._looks.clear()

    def clear(self) -> None:
        self.forget(None)


memory = Memory()


def _afresh(before, now) -> bool:
    """Another scene, or no node of ``before`` is the one it was: rebuilt or loaded again."""
    old = {row.ident for row in before.nodes.values() if row.ident is not None}
    return reader.another_scene(before, now) or not old & {row.ident for row in now.nodes.values()}


def _same_network(before: "Look | None", now: Look) -> bool:
    return (before is not None and before.network == now.network and before.network_id == now.network_id
            and not _afresh(before.snapshot, now.snapshot))


# -- the sentences ----------------------------------------------------------------

def _count(n: int, word: str = "node") -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _path(path) -> str:
    return words._short(path, PATH_ROOM)


def _message(text, room: int) -> str:
    """The error's own text: whole when it fits ``room``, else cut after a word and marked
    with "…". The words around it are never cut."""
    text = " ".join(str(text).split())
    if len(text) <= room:
        return text.rstrip(". ")
    head = text[:room]
    return (head.rsplit(" ", 1)[0] if " " in head else head[:room - 1]) + "…"


def _ending(says: str) -> str:
    return says if says.endswith("…") else says + "."


def _told(head: str, text) -> str:
    return _ending("%s: %s" % (head, _message(text, max(20, min(ERROR_CHARS, CLIP - len(head) - 3)))))


def error_line(error) -> str:
    """One error found on the way up from the display node (``live.upstream`` picks it).
    Not "the first": only wires were followed."""
    return _told("An error is at %s" % _path(error[0]), error[1]) if error else ""


def warning_line(now: Look) -> str:
    return _told("A warning is at %s" % _path(now.warnings[0][0]), now.warnings[0][1]) if now.warnings else ""


def _above(nodes, path) -> set:
    """Every node that reaches ``path`` by wires."""
    seen, todo = set(), [path]
    while todo:
        row = nodes.get(todo.pop())
        for _, source, _ in (row.wires or ()) if row else ():
            if source not in seen:
                seen.add(source)
                todo.append(source)
    return seen


def _is_render(row) -> bool:
    kind = re.sub(r"::\d+(\.\d+)*$", "", row.type)
    return row.category == "Driver" or kind.endswith("_rop") or kind == "karma"


def _mentioned(nodes, path) -> bool:
    """Whether some other node's parameter holds this node's name or path: it may be
    brought in that way, so nothing is said about its wires."""
    name = re.compile(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(path.rpartition("/")[2]))
    return any(name.search(value) for other, row in nodes.items() if other != path
               for value in (row.parms or {}).values())


def wires_lines(before: "Look | None", now: Look, asked: bool = False) -> tuple:
    """Which nodes directly in the network have no wire path to or from the node on
    display, and which sit below it. Read from one whole snapshot. After a request, only
    said when one of them was added, rewired or cut off since ``before``; all are counted."""
    snap = now.snapshot
    shown = snap.nodes.get(now.display)
    if not snap.complete or shown is None or not shown.display or shown.ident != now.ident:
        return ()
    nodes = snap.nodes
    lately = set(nodes)
    if not asked:
        if not _same_network(before, now) or not before.snapshot.complete:
            return ()
        lately = {c.path for c in reader.diff(before.snapshot, snap)
                  if c.kind == "rewired" or c.kind == "added" and not c.detail.startswith("renamed from ")}
        was = before.snapshot.nodes                    # and what fed the node then on display
        lately |= {p for p in nodes if p in was and p in _above(was, before.display)}
    above = _above(nodes, now.display)
    aside = [p for p, row in nodes.items() if p != now.display and p not in above
             and p.rpartition("/")[0] == now.network and row.category == "Lop"]
    below = [p for p in aside if now.display in _above(nodes, p)]
    says = []
    for paths, where in (([p for p in aside if p not in below], "not wired into"), (below, "below")):
        if any(p in lately and not nodes[p].flags.get("bypass") and not _is_render(nodes[p])
               and not _mentioned(nodes, p) for p in paths):
            one = len(paths) == 1
            says.append("%s %s %s the node on display, %s." % (
                _path(paths[0]) if one else "%d nodes" % len(paths), "is" if one else "are", where, _path(now.display)))
    return tuple(says)


def _plain(shot) -> bool:
    """Every object, light and camera of the shot is counted once and under one name:
    nothing unread, left out, stood in for, copied, or both an object and a light."""
    return not (shot.why or shot.stand_ins or shot.guides or shot.copies or shot.copied_lights or shot.hidden
                or words._unchecked(shot) or any(t.instancer for t in shot.things)
                or any(not re.search(r"Light(_\d+)?$", light.kind) for light in shot.lights))


def counts_line(before: "Look | None", now: Look) -> str:
    """What the last look counted, where it differs from now. It repeats that reading and
    does not say what became of anything. The counts of now are in the facts beside it."""
    if not _same_network(before, now) or before.frame != now.frame or not (_plain(before.shot) and _plain(now.shot)):
        return ""
    count = lambda shot: (len(shot.things), len(shot.lights), len(shot.cameras))  # noqa: E731
    was = count(before.shot)
    if was == count(now.shot) or not any(was):
        return ""
    return "At the last look, with %s on display: %s." % (_path(before.display), ", ".join(
        _count(n, what) for n, what in zip(was, ("object", "light", "camera")) if n))


def lines(before: "Look | None", now: Look, asked: bool = False) -> tuple:
    """The lines, in the order they are read. ``asked``: the artist asked."""
    said = (error_line(now.error), *wires_lines(before, now, asked), counts_line(before, now),
            warning_line(now), NOT_WHOLE if asked and not now.snapshot.complete else "")
    return tuple(line for line in said if line)
