"""Mark a look, and ask what changed since. On Houdini's main thread; ``hou`` is passed in.

Neither raises for a scene that can't be read: ``why`` says so. An unfinished read writes no mark,
and an unfinished comparison has ``finished`` off, whatever it found until then.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import replace

from ..shot import compare as comparing
from ..shot import mark as marking
from ..shot import mark_file, source
from ..shot.report import VALUE, Change, Difference, Marked

logger = logging.getLogger(__name__)

NO_MARK = "no mark"
UNREADABLE = "Reading the shot stopped because of a problem."
UNSAVED = "Save the scene first. A mark is kept in a folder beside the scene file."
STOPPED = "Stopped before the shot was read to the end, so nothing was marked."
UNLOADED = "Part of the shot isn't loaded, so nothing was marked: %s"
NO_NAME = "The mark needs a name."
THERE = "There is already a mark named \"%s\", made in %s."
NOT_THERE = "There is no mark named \"%s\" beside this scene."
OTHERS = "No mark here was made in this scene. Pick one by its name."


def mark(hou, name, node="", *, stopped=None, cook=False, replace=False) -> Marked:
    """Keep the look that the render node ``node`` gets, as ``name``."""
    name = mark_file.tidy(name or "")
    told = dict(name=name, node=node)
    if not name:
        return Marked(why=NO_NAME, **told)
    try:
        scene = _scene(hou)
        if not scene:
            return Marked(why=UNSAVED, **told)
        target = mark_file.folder(scene) / mark_file.file_name(name)
        there = target.exists()
        if there and not replace:
            old = mark_file.named(mark_file.heads(scene)[0], name)
            return Marked(file=str(target), why=THERE % (name, old.scene if old else "a file that can't be read"),
                          more={"exists": True, "marked": old.marked if old else ""}, **told)
        found = source.find(hou, node)
        told.update(node=found.node, frame=found.frame)
        if found.choose or found.why or found.would_cook and not cook:
            return Marked(choose=found.choose, why=found.why, would_cook=found.would_cook, **told)
        look, why, ended = _look(hou, found, stopped)
        if ended:
            return Marked(why=STOPPED, stopped=True, **told)
        if why:
            return Marked(why=why, **told)
        if not look.finished:
            return Marked(why=UNLOADED % ", ".join(path for path, _ in look.unread[:3]), **told)
        head = mark_file.write(scene, name, look, found.node, found.source, _said(found))
    except OSError as exc:
        logger.warning("the mark could not be written", exc_info=True)
        return Marked(why="The mark could not be written beside the scene: %s." % (exc.strerror or type(exc).__name__), **told)
    except Exception:  # noqa: BLE001 -- the scene couldn't be read, and saying so is the answer
        logger.warning("the look could not be marked", exc_info=True)
        return Marked(why=UNREADABLE, **told)
    return Marked(file=str(head.file), finished=True, replaced=there, more={"prims": len(look.prims)}, **told)


def compare(hou, name="", node="", *, stopped=None, cook=False) -> Difference:
    """What differs from the mark ``name``, or from the newest one of this shot."""
    began = time.perf_counter()
    told = Difference(name=name, node=node)
    try:
        told = _compare(hou, told, stopped, cook)
    except Exception:  # noqa: BLE001 -- the scene couldn't be read, and saying so is the answer
        logger.warning("the looks could not be compared", exc_info=True)
        told = replace(told, why=UNREADABLE, changes=(), finished=False)
    return replace(told, seconds=time.perf_counter() - began)


def _compare(hou, told, stopped, cook) -> Difference:
    scene = _scene(hou)
    if not scene:
        return replace(told, why=NO_MARK)
    heads, broken = mark_file.heads(scene)
    told = replace(told, names=tuple(h.name for h in heads))
    if told.name:
        head = mark_file.named(heads, told.name)
        lost = mark_file.file_name(told.name)
        why = mark_file.BROKEN % lost if lost in broken else NOT_THERE % told.name if heads else NO_MARK
    else:
        head = next(iter(mark_file.of_shot(heads, scene)), None)
        why = OTHERS if heads else mark_file.BROKEN % ", ".join(broken) if broken else NO_MARK
    if head is None:
        return replace(told, why=why)
    told = replace(told, name=head.name, marked=head.marked, marked_frame=head.frame)
    old, why = mark_file.load(head)
    if old is None:
        return replace(told, why=why)
    found = source.find(hou, told.node)
    if found.choose and head.node in found.choose:      # the one that was marked
        found = source.find(hou, head.node)
    told = replace(told, node=found.node, source=found.source, frame=found.frame)
    if found.choose or found.why or found.would_cook and not cook:
        return replace(told, choose=found.choose, why=found.why, would_cook=found.would_cook)
    look, why, ended = _look(hou, found, stopped)
    if look is None:
        return replace(told, why=why, stopped=ended)
    result = comparing.compare(old, look, (head.scene, scene), stopped=None if ended else stopped)
    return replace(told, changes=(*_over(found, head), *result.changes), finished=result.finished, unread=result.unread,
                   stopped=result.stopped)


def _look(hou, found, stopped):
    """``(look, why, whether the artist stopped it)``. Cut short, the look holds what was read."""
    stage, why = source.stage(hou, found)
    if stage is None:
        return None, why, why == source.STOPPED
    look = marking.read(stage, found.frame, stopped)
    return look, "", look.stopped


def _said(found):
    return (("camera", found.camera), ("render settings", found.settings))


def _over(found, head):
    """The render node can name another camera than the stage does, and then its own counts."""
    if found.node != head.node:
        return ()
    marked = dict(head.said)
    return tuple(Change(VALUE, found.node, setting, marked[setting] or None, now or None, found.node)
                 for setting, now in _said(found) if setting in marked and marked[setting] != now)


def _scene(hou) -> str:
    """The scene file, "" while it was never saved."""
    path = str(hou.hipFile.path() or "")
    if not re.match(r"^([A-Za-z]:|[\\/])", path) or hou.hipFile.isNewFile():
        return ""
    return path if os.path.isdir(os.path.dirname(path)) else ""
