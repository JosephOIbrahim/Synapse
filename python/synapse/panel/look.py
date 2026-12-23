"""What a change did to the picture, for work that no model started.

``claude_worker`` looks around a whole model turn. A build from the list, a repair or a
held change runs one call, so the look goes around that call. All of it is off unless the
artist turned sight on (docs/SIGHT.md), and it must run off Houdini's main thread.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

logger = logging.getLogger(__name__)


def block(note) -> str:
    """The receipt's "In the picture" part, or ""."""
    from synapse.scene_recipes.receipt import _safe
    if note is None or not note.lines:
        return ""
    return "### In the picture\n" + "\n".join("- " + _safe(line) for line in note.lines)


def paths(changes) -> dict[str, list[str]]:
    """Node paths by what happened to them. Takes ``reader.diff`` rows, as objects or as dicts."""
    out: dict[str, list[str]] = {"added": [], "removed": [], "changed": []}
    for change in changes or ():
        get = change.get if isinstance(change, Mapping) else lambda name, c=change: getattr(c, name, None)
        if get("path"):
            out[{"added": "added", "retyped": "added", "removed": "removed"}.get(get("kind"), "changed")].append(get("path"))
    return out


def around(call: Callable[[], tuple[Any, Any]], touched: Callable[[Any], Mapping[str, list]]):
    """``(result, error, block)``. ``call`` returns ``(result, error)``; ``touched`` says which
    nodes a good result changed, or None when it changed nothing."""
    from synapse.sight.turn import TurnSight
    sight = TurnSight()
    try:
        sight.before()
        result, error = call()
        where = None if error else touched(result)
        return result, error, "" if where is None else block(sight.closing(**where))
    finally:
        sight.closing(cancelled=True)       # does nothing after the one above


def built(result) -> "dict | None":
    """A recipe's receipt, as the paths it touched. None: nothing was written."""
    done = result.get("receipt") if isinstance(result, dict) else None
    if not isinstance(done, dict) or done.get("outcome") not in ("built", "partial"):
        return None
    where = paths(done.get("changes"))
    where["added"] = list(dict.fromkeys(where["added"] + list(done.get("made") or ())))
    return where


def last() -> str:
    """The newest look in words, and where its picture is."""
    from synapse.sight.last import last_note
    note = last_note()
    return note["says"] + ("\nBefore and after, side by side: %s" % note["picture"] if note["picture"] else "")
