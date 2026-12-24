"""Names the nodes a request changed that the picture can't show.

A camera or a merge that nothing connects to the node on display is made and set, every
call succeeds, and the viewport is as it was. The reply then says what "you should see"
(a test without help: the camera of two replies, the merge of a third). ``read`` asks
Houdini whether each node feeds the node on display; ``note`` says which don't.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, List, Tuple

#: Nodes followed from one changed node before the answer is "can't tell".
_FOLLOWED = 300
#: Changed nodes looked at after one request (as menu_claims): Houdini waits while they are read.
_LOOKED_AT = 40
_NAMED = 3
_SAYS_SO = re.compile(r"\bside branch\b|\bnot (?:yet )?(?:connected|wired|on display|displayed|in the chain)\b"
                      r"|\b(?:isn't|aren't|won't|doesn't) (?:\w+ )?(?:connected|wired|show|displayed|on display|appear)\b", re.I)


def _after(shown: Any) -> set:
    """The nodes below the node on display."""
    after, pending = set(), [shown]
    while pending and len(after) <= _FOLLOWED:
        current = pending.pop()
        if current.path() not in after:
            after.add(current.path())
            pending.extend(n for n in current.outputs() if n is not None)
    return after | {n.path() for n in pending}


def _reaches(node: Any, shown: Any, after: set) -> bool:
    """``node`` feeds ``shown`` by a wire or a reference, comes after it, or that can't
    be told: something in another network reads it (an Object Merge, a SOP Import)."""
    if node.path() in after:
        return True         # below the node on display: the artist's flag, not a loose node
    seen, pending = set(), [node]
    while pending:
        current = pending.pop()
        path = current.path()
        if path == shown.path():
            return True
        if path in seen:
            continue
        seen.add(path)
        if len(seen) > _FOLLOWED:
            return True
        pending.extend(n for n in current.outputs() if n is not None)
        readers = [n for n in current.dependents() if n is not None]
        if any(n.path().rsplit("/", 1)[0] != current.path().rsplit("/", 1)[0] for n in readers):
            return True
        pending.extend(readers)
    return False


def _in_a_chain(node: Any) -> Any:
    """The node, or the nearest one around it, that is a SOP or a LOP. A shader is
    judged by the material library that holds it."""
    while node is not None:
        category = node.type().category().name()
        if category in ("Sop", "Lop") and callable(getattr(node.parent(), "displayNode", None)):
            return node
        node = node.parent()
    return None


def read(hou: Any, paths: Iterable[str]) -> List[Tuple[str, str]]:
    """``(node, node on display)`` for each node that doesn't reach it. Main thread."""
    out: List[Tuple[str, str]] = []
    after: dict = {}
    for path in list(paths)[:_LOOKED_AT]:
        node = _in_a_chain(hou.node(path))
        if node is None or node.isInsideLockedHDA():
            continue
        shown = node.parent().displayNode()
        # A render node sits after the node on display and shows nothing itself.
        if shown is None or "render" in node.type().name().lower():
            continue
        if shown.path() not in after:
            after[shown.path()] = _after(shown)
        if _reaches(node, shown, after[shown.path()]):
            continue
        if (node.path(), shown.path()) not in out:
            out.append((node.path(), shown.path()))
    return out


def note(text: str, paths: List[str]) -> str:
    """The line to show under the reply, or "". Reads the scene on the main thread."""
    if not text or not paths or _SAYS_SO.search(text):
        return ""
    import hou
    from synapse.server.main_thread import run_on_main
    loose = run_on_main(lambda: read(hou, paths), label="panel:off_display")
    if not loose:
        return ""
    shown = loose[0][1]
    names = [node for node, on_display in loose if on_display == shown]
    named = ", ".join(names[:_NAMED]) + (" and %d more" % (len(names) - _NAMED) if len(names) > _NAMED else "")
    return ("\n\nCheck: %s %s not connected to the node on display (%s), so the picture doesn't show %s."
            % (named, "is" if len(names) == 1 else "are", shown, "it" if len(names) == 1 else "them"))
