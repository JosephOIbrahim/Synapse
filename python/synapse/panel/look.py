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


def shot(changes=None, scene="", unread=True, snapshot=None) -> "tuple[str, str]":
    """``(the receipt's part, its one-line form)`` after a change, or ("", "") when there is
    no Solaris shot to read, or nothing to say. ``changes`` are the node paths.
    ``scene`` is the file they were in: another one that is open by now is not read.
    Without ``unread``, a shot that could not be read gives ("", "") too.

    With ``snapshot``, the networks as read after the change, a "Progress" part goes above
    the facts when there is something to say (sight/progress.py)."""
    from synapse.sight import live, progress, words
    context: dict = {}
    try:
        found = live.read(changes or (), scene, context)
        if found is None or found.why and not unread:
            _drop(context, found)
            error = progress.error_line(context.get("error")) if found is not None else ""
            return (_part("Progress", [error]), error) if error else ("", "")
        now = progress.look(context, found, snapshot)
        if now is None:
            said = tuple(filter(None, [progress.error_line(context.get("error"))]))
            _drop(context, found)
        else:
            said = progress.lines(progress.memory.last(now.network), now)
            progress.memory.keep(now)
        parts = [_part("Progress", said), _part("In the scene when this finished", words.shot_lines(found))]
        return "\n\n".join(part for part in parts if part), words.shot_headline(found)
    except Exception:  # noqa: BLE001 -- the change itself is done
        logger.warning("the shot could not be put in words", exc_info=True)
        progress.memory.forget(context.get("network"))
        return "", ""


def _part(heading, lines) -> str:
    """A part of a receipt, or "" without lines. Scene text is kept from reading as markup."""
    from synapse.scene_recipes.receipt import _safe
    return "### %s\n%s" % (heading, "\n".join("- " + _safe(line) for line in lines)) if lines else ""


def _drop(context, found) -> None:
    """A read that was not kept: the look before it is not the last any more."""
    from synapse.sight import progress
    if context.get("network") or found is not None:     # else there was no network to look at
        progress.memory.forget(context.get("network"))


def _snapshot():
    """The networks as they are now, or None. Only while receipts are on."""
    from synapse.scene_recipes import panel_turn, surface
    try:
        return panel_turn._read_scene() if surface.enabled() else None
    except Exception:  # noqa: BLE001 -- not read: nothing is compared
        logger.debug("the networks were not read for a look", exc_info=True)
        return None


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
        snapshot = None if scene is None else _snapshot()
        seen = picture, "" if scene is None else shot(paths_, scene, unread, snapshot)[0]
        return result, error, "\n\n".join(part for part in seen if part)
    finally:
        sight.closing(cancelled=True)       # does nothing after the one above


def coming_along() -> str:
    """The answer to "how is the network coming along": the full facts and what moved since
    the last look. Always says something. Off Houdini's main thread. A read asked for never
    counts toward stopping the reads of this session."""
    from synapse.sight import live, progress, words
    if not live.enabled():
        return "Reading the scene for this is switched off in this install."
    context: dict = {}
    try:
        scene = live.scene()
        if scene is None:
            return "Could not tell how the network is coming along: the scene could not be read."
        snapshot = _snapshot()
        network = _editor_network()
        found = live.read((network, "/stage") if network else (), scene, context, counted=False)
        if found is None:
            _drop(context, found)
            return ("Could not tell how the network is coming along: no Solaris network with a node on "
                    "display was read.")
        now = progress.look(context, found, snapshot)
        if now is not None:
            said = progress.lines(progress.memory.last(now.network), now, asked=True)
            progress.memory.keep(now)
        else:
            said = tuple(filter(None, [progress.error_line(context.get("error")),
                                       progress.NOT_WHOLE if snapshot is None else ""]))
            _drop(context, found)
        parts = [_part("Progress", said),
                 _part("In the scene now", [*(["%s is the node on display." % context["display"]]
                                              if context.get("display") else []), *words.shot_lines(found)])]
        return "\n\n".join(part for part in parts if part)
    except Exception:  # noqa: BLE001 -- "could not tell" is an answer
        logger.warning("the network's progress could not be put in words", exc_info=True)
        progress.memory.forget(context.get("network"))
        return "Could not tell how the network is coming along: reading it stopped because of a problem."


def _editor_network() -> str:
    """The network the artist is looking at, or ""."""
    try:
        import hou

        from synapse.panel.prompt_world import _network
        from synapse.server.main_thread import run_on_main
        return run_on_main(lambda: _network(hou), timeout=5.0, record_stall=False, label="progress_network")
    except Exception:  # noqa: BLE001 -- /stage then
        logger.debug("the editor's network was not read", exc_info=True)
        return ""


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
