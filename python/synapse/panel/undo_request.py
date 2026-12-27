"""The artist types "undo that": SYNAPSE takes back its last request, all of it and nothing else."""
from __future__ import annotations

import logging

from synapse.core import undo_record as record
from synapse.core import undo_words

logger = logging.getLogger(__name__)

SIGNED = "SYNAPSE's own steps in Houdini's undo list · no model request"
_SHOWN = 5
BY_HAND = "Undo goes newest first. Ctrl+Z in Houdini's window takes back one step at a time."


def _hou():
    try:
        import hou
        return hou
    except ImportError:
        return None


def _steps(count):
    return "1 step" if count == 1 else "%d steps" % count


def _named(request):
    line = request.line if len(request.line) <= 90 else request.line[:87].rstrip() + "..."
    return "\"%s\"" % line


def _what(request, count):
    did = [d for d in reversed(request.did[:count]) if d]
    if not did:
        return ""
    more = len(did) - _SHOWN
    return "\n".join(["", *("- " + d for d in did[:_SHOWN]), *(["- and %d more" % more] if more > 0 else [])])


def _left(hou, request):
    """Nodes the request made that are still there after all its steps were undone."""
    there = []
    for path in dict.fromkeys(request.made):
        try:
            if hou.node(path) is not None:
                there.append(path)
        except Exception as exc:  # noqa: BLE001 -- unreadable: nothing is claimed about it
            logger.debug("%s not read after undo: %s", path, exc)
    return there


def words(done, hou=None):
    """What to tell the artist. ``done``: an ``undo_record.Outcome``."""
    request = done.request
    if done.how == record.NOTHING:
        return "SYNAPSE has changed nothing here that it could take back. " + BY_HAND
    named = _named(request)
    if done.how == record.TAKEN:
        text = "Took back %s: %s.%s" % (named, _steps(done.steps), _what(request, done.steps))
        notes = []
        if done.earlier:
            notes.append("You had already undone the other %s." % _steps(done.earlier))
        left = _left(hou, request) if hou is not None else []
        if left:
            notes.append("Still there: %s. Check %s." % (", ".join(left[:_SHOWN]), "it" if len(left) == 1 else "them"))
        if request.unlisted:
            notes.append("One of its edits left no step in Houdini's undo list, so that part may still be there. Check the scene.")
        if request.files:
            notes.append("Files it wrote stay on disk.")
        notes.append("Edit > Redo in Houdini brings it back, %s." % (
            "one step" if done.steps == 1 else "%d times for all of it" % done.steps))
        return text + "\n\n" + " ".join(notes)
    if done.how == record.STOPPED:
        return ("Houdini stopped partway: %d of %d steps of %s are undone. The scene is between two states. "
                "Look at the next step under Edit > Undo in Houdini, and go on from there with Ctrl+Z." % (
                    done.steps, done.presses, named))
    why = {
        record.NO_STEP: "%s left no step in Houdini's undo list, so there is nothing to take back." % named,
        record.GONE: "%s is no longer in Houdini's undo list. It was undone already, or the list was emptied." % named,
        record.CUT: "Houdini's undo list no longer holds all of %s, so SYNAPSE can't take it back whole." % named,
        record.OFF: "Undo is switched off in Houdini, or can't be read right now.",
        record.NEWER: "\"%s\" is newer than %s in Houdini's undo list. SYNAPSE takes back only its own last request." % (
            done.label, named),
        record.BETWEEN: "\"%s\" was changed while SYNAPSE worked on %s. SYNAPSE takes back only its own steps." % (
            done.label, named),
    }[done.how]
    if done.how in (record.NEWER, record.BETWEEN):
        why += " Undo goes newest first: %d times Ctrl+Z in Houdini's window takes back all of it, and that edit too." % done.presses
    return why + " Nothing was changed."


def take(panel, line):
    """True: the line was an order to take back the last request, and was dealt with.
    A new request in the same line isn't sent: it waits in the box, for the artist to send."""
    known = record.requests()
    order = undo_words.read(line, [r.line for r in known])
    if order is None:
        return False
    if order.everything and len(known) > 1:
        _say(panel, line, "SYNAPSE takes back one request at a time, and it made changes for %d of yours. "
             "The last was %s. Type \"undo that\" to take it back. Nothing was changed." % (len(known), _named(known[-1])))
        return True
    if getattr(panel, "_spatial_running", False) or getattr(panel, "_recipe_running", False):
        from synapse.panel import recipe_action
        panel._chat.append_system_message(recipe_action.BUSY)
        return False
    hou = _hou()
    done = record.take_back(getattr(hou, "undos", None))
    text = words(done, hou)
    if order.rest:
        if done.how == record.TAKEN:
            text += "\n\nThe rest of your line is in the box. Press Send for it."
        else:
            text += "\n\nThe rest of your line is in the box and was not sent."
    _say(panel, line, text)
    if order.rest:
        panel._keep_in_box = order.rest
    return True


def _say(panel, line, text):
    """In the chat, and in what the model is told, so that it doesn't build on nodes that are gone."""
    panel._hide_turn_receipt()
    dismiss = getattr(panel, "_dismiss_welcome", None)
    if dismiss is not None:
        dismiss()
    panel._chat.append_user_message(line)
    panel._chat.append_synapse_message(text, signed=SIGNED)
    panel._spatial_remember(text, ask=line)
