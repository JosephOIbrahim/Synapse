"""Check this shot, mark this look, what changed since: run from a typed line, with no model.

``prompts.shot`` read the line, ``server.shot_read`` reads the scene on Houdini's main thread and
the dive card draws the answer. One read runs at a time, shared with the dive questions, so Esc,
a typed stop and a closing panel end it the same way. Nothing in the scene is changed.
"""
from __future__ import annotations

import importlib
import logging
import re
import time

from synapse.core import scene_tie
from synapse.panel import dive_action as D
from synapse.panel import shot_words as W
from synapse.prompts import shot
from synapse.prompts.actions import ACTIONS
from synapse.prompts.conversation import DROPPED, NOT_A_YES, Question
from synapse.prompts.world import World

logger = logging.getLogger(__name__)

READING = "Reading the shot. Press Esc in Houdini to stop."
#: No time limit ends a read, only Esc does. This is how long the panel waits to hear of it.
_WAIT = 24 * 3600.0
_POLL_S = 0.1


def _drive():
    from synapse.panel import prompt_drive
    return prompt_drive


def question(q: Question, plan: str = "") -> str:
    """The words of one of our questions, or "" for anybody else's."""
    if q.action not in shot.ACTIONS:
        return ""
    lines = ["**%s**" % ACTIONS[q.action].title]
    if q.asks:
        lines.append(W.choose(q.options))
    else:
        lines += [plan, "Type yes or no."]
    return "\n\n".join(lines)


def show(panel, q: Question) -> bool:
    plan = ""
    if q.action == shot.COOK:
        plan = D._cook_plan(q.values)
    elif q.action == shot.REPLACE:
        plan = W.replacing(q.values["name"], q.values.get("scene", ""), q.values.get("other_shot", False))
    elif q.action == shot.OFFER:
        plan = W.offer(q.values["name"])
    _drive().ask(panel, q, plan)
    return True


def _picked(line: str, options) -> str:
    """The render node the answer names, by its number, its name or its path."""
    from synapse.prompts import reply
    said = line.strip(" .!?").lower()
    fits = [o for o in options if said in (o.lower(), o.rpartition("/")[2].lower())]
    return fits[0] if len(fits) == 1 else reply._nth(line.lower(), options) or ""


def answered(panel, line: str) -> "bool | None":
    """A line typed while one of our questions waits. None: it is for somebody else."""
    talk = _drive().talk(panel)
    q = talk.waiting
    if q is None or q.action not in shot.ACTIONS:
        return None
    found = shot.read(line)
    if found is not None:                           # another of ours takes its place
        _heard(panel, line)
        _set_aside(panel)
        return run(panel, found.action, dict(found.values), line)
    if q.asks:
        node = _picked(line, q.options)
        if not node:
            return None
        _heard(panel, line)
        talk.drop()
        return run(panel, q.action, {**q.values, "node": node}, q.line or line)
    from synapse.prompts import reply
    said = reply.read(line, q, World(read=False))
    if said.kind not in (reply.CONFIRM, reply.CANCEL):
        return None
    _heard(panel, line)
    talk.drop()
    if said.kind == reply.CANCEL:
        _drive().say(panel, NOT_A_YES if said.why == reply.UNCLEAR else DROPPED)
        return True
    return run(panel, q.action, dict(q.values), q.line or line)


def _heard(panel, line: str) -> None:
    panel._hide_turn_receipt()
    _drive()._heard(panel, line)


def _set_aside(panel) -> None:
    talk = _drive().talk(panel)
    if talk.waiting is None or talk.waiting.action not in shot.ACTIONS:
        return
    gone = talk.drop()
    if gone.asks is None:
        from synapse.panel import prompt_text
        _drive().say(panel, prompt_text.set_aside(gone))


def slash(panel, line: str) -> bool:
    """``/check`` and ``/changes``."""
    drive = _drive()
    found = shot.slash(line)
    if found is None:
        drive.say(panel, "Type /check, /check with a render node's path, or /changes with a mark's name.")
        return False
    if D._busy(panel):
        drive.say(panel, D._busy(panel))
        return False
    _heard(panel, line)
    _set_aside(panel)
    return run(panel, found.action, dict(found.values), line)


def default_name(hip: str) -> str:
    """A mark nobody named takes the scene's version, as v012, or else the day and the time."""
    said = re.search(r"(?<![A-Za-z])v\d+(?![A-Za-z0-9])", hip.replace("\\", "/").rpartition("/")[2], re.I)
    return said.group() if said else time.strftime("look_%m%d_%H%M")


def run(panel, action: str, values: dict, line: str, cook: bool = False) -> bool:
    drive = _drive()
    if action == shot.COOK:
        held = values["ask"]
        return run(panel, held["action"], dict(held["values"]), held["line"], cook=True)
    if action == shot.REPLACE:
        action, values = shot.MARK, {**values, "replace": True}
    elif action == shot.OFFER:
        action, values = shot.MARK, {"name": values["name"], "node": values.get("node", ""), "free": True}
    why_not = D._busy(panel)
    if why_not:
        drive.say(panel, why_not)
        return True
    hou = drive._hou()
    if hou is None:
        drive.say(panel, D.NO_HOUDINI)
        return True
    hip = drive._hip()
    if action == shot.MARK and not values.get("name"):
        values = {**values, "name": default_name(hip), "free": True}
    launch, on_main = D._seams(panel)
    messages, tie = getattr(panel, "_messages", None), scene_tie.Tie()
    panel._dive_running, panel._dive_stop = True, False
    drive.say(panel, "Cooking to find out. Press Esc in Houdini to stop." if cook else READING)

    def done(reply, note, error):
        panel._dive_running = False
        if tie.cut or drive._hip() != hip:          # its paths belong to the other file
            drive.say(panel, D.MOVED_UNDER)
            return
        try:
            if error:
                drive.say(panel, error)
            else:
                _finish(panel, action, values, line, reply, note, cook, messages)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat, never swallowed
            logger.exception("the answer for %s could not be shown", action)
            drive.say(panel, D.UNSHOWN % (type(exc).__name__, exc))

    def work():
        reply, note, error = None, "", None
        try:
            reply, note = on_main(lambda: _read(panel, hou, action, values, cook), timeout=_WAIT)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat, never swallowed
            logger.exception("the scene could not be read for %s", action)
            error = drive._timed_out(exc) or "This could not be read. %s: %s" % (type(exc).__name__, exc)
        try:
            scene_tie.delivering(on_main)(lambda: done(reply, note, error))
        except Exception:  # noqa: BLE001 -- the Qt thread never got it
            panel._dive_running = False
            logger.exception("the answer could not be shown")
    try:
        launch(scene_tie.follow(work, tie))
    except Exception:
        panel._dive_running = False
        raise
    return True


def _read(panel, hou, action, values, cook):
    """On Houdini's main thread: ``(the reading side's answer, a note about the scene's state)``."""
    from synapse.server.long_operation import OperationCancelled, long_operation
    from synapse.server.main_thread import quiet_history
    reading = importlib.import_module("synapse.server.shot_read")
    with long_operation("SYNAPSE: %s" % ACTIONS[action].title.lower()) as op, quiet_history(hou):
        seen = {"at": float("-inf"), "stop": False}

        def stopped() -> bool:
            if getattr(panel, "_dive_stop", False):
                seen["stop"] = True
            now = time.monotonic()
            if not seen["stop"] and now - seen["at"] >= _POLL_S:    # Esc is noticed by asking Houdini
                seen["at"] = now
                try:
                    op.step(None, "")
                except OperationCancelled:
                    seen["stop"] = True
            return seen["stop"]
        before = D._unsaved(hou)
        node, name = values.get("node", ""), values.get("name", "")
        if action == shot.MARK and values.get("free"):  # nobody typed it, so it takes no other shot's mark
            free = getattr(reading, "free_name", None)
            if free is not None:
                name = values["name"] = free(hou, name) or name
        if action == shot.CHECK:
            reply = reading.check(hou, node, stopped=stopped, cook=cook)
        elif action == shot.MARK:
            reply = reading.mark(hou, name, node, stopped=stopped, cook=cook, replace=bool(values.get("replace")))
        else:
            reply = reading.compare(hou, name, node, stopped=stopped, cook=cook)
        note = (D.MARKED_COOK if cook else D.MARKED.replace("setting, wire or file", "setting or wire")) if before is False and D._unsaved(hou) else ""
        return reply, note


def _exists(reply) -> bool:
    """A mark of that name is there, and nothing was written over it."""
    return not reply.finished and bool(reply.more.get("exists"))


def _finish(panel, action, values, line, reply, note, cook, messages) -> None:
    """On the Qt thread: the card, the next question, or the reason there is neither."""
    drive = _drive()
    if reply.choose:
        show(panel, Question(action, {k: v for k, v in values.items() if k != "node"}, "node", tuple(reply.choose), (), line))
        return
    if reply.would_cook and not cook:
        show(panel, Question(shot.COOK, {"ask": {"action": action, "values": dict(values), "line": line},
                                         "nodes": tuple(reply.would_cook)}, line=line))
        return
    if action == shot.MARK:
        if _exists(reply) and not values.get("replace"):
            old = {k: reply.more[k] for k in ("scene", "other_shot") if k in reply.more}
            show(panel, Question(shot.REPLACE, {"name": values["name"], "node": values.get("node", ""), **old}, line=line))
            return
        said = " ".join(p for p in (W.marked(reply), note) if p)
        drive.say(panel, said)
        if reply.finished and getattr(panel, "_messages", None) is messages:
            panel._spatial_remember(said, ask=line)
        return
    if reply.stopped and (reply.why or not (reply.node or reply.source)):      # before anything was read
        drive.say(panel, D.STOPPED)
        return
    if reply.why == W.NO_MARK and values.get("name"):
        drive.say(panel, W.not_there(values["name"]))
        return
    if reply.why == W.NO_MARK:
        show(panel, Question(shot.OFFER, {"name": default_name(drive._hip()), "node": values.get("node", "")}, line=line))
        return
    if reply.why:
        # Listed only when no mark was settled on: once one was, its own reason is the whole answer.
        names = () if getattr(reply, "marked", "") else getattr(reply, "names", ())
        drive.say(panel, reply.why + (" The marks beside this scene: %s." % ", ".join(names[:12]) if names else ""))
        return
    view = W.check(reply, note) if action == shot.CHECK else W.compare(reply, note)
    D._card(panel, view, line, messages)


__all__ = ["answered", "question", "run", "show", "slash"]
