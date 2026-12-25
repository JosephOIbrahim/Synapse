"""What a change did to the picture and what the shot holds after it.

``claude_worker`` looks around a whole model turn. A build from the list, a repair or a
held change runs one call, so the look goes around that call. The pictures are off unless
the artist turned sight on (docs/SIGHT.md); the shot is read from the scene and needs no
picture. All of it must run off Houdini's main thread.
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


def shot(changes=None, scene="", unread=True) -> "tuple[str, str]":
    """``(the receipt's "In the scene when this finished" part, its one-line form)`` after a change, or
    ("", "") when there is no Solaris shot to read. ``changes`` are the node paths.
    ``scene`` is the file they were in: another one that is open by now is not read.
    Without ``unread``, a shot that could not be read gives ("", "") too."""
    from synapse.scene_recipes.receipt import _safe
    from synapse.sight import live, words
    try:
        found = live.read(changes or (), scene)
        if found is None or found.why and not unread:
            return "", ""
        return ("### In the scene when this finished\n" + "\n".join("- " + _safe(line) for line in words.shot_lines(found)),
                words.shot_headline(found))
    except Exception:  # noqa: BLE001 -- the change itself is done
        logger.warning("the shot could not be put in words", exc_info=True)
        return "", ""


def around(call: Callable[[], tuple[Any, Any]], touched: Callable[[Any], Mapping[str, list]], unread=True):
    """``(result, error, block)``. ``call`` returns ``(result, error)``; ``touched`` says which
    nodes a good result changed, or None when it changed nothing. ``unread`` as in ``shot``."""
    from synapse.sight import live
    from synapse.sight.turn import TurnSight
    sight = TurnSight()
    try:
        scene = live.scene()
        sight.before()
        result, error = call()
        where = None if error else touched(result)
        if where is None:
            return result, error, ""
        paths_ = [p for some in where.values() for p in some]
        picture = block(sight.closing(**where))
        if picture and live.scene() != scene:
            picture = ""                    # of another scene's view, opened meanwhile
        seen = picture, "" if scene is None else shot(paths_, scene, unread)[0]
        return result, error, "\n\n".join(part for part in seen if part)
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
