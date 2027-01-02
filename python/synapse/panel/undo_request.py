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


def _new_nodes(paths):
    """ "6 new nodes: /obj/geo1 with 5 inside it": the outermost ones by name, the rest counted."""
    tops = [p for p in paths if not any(p.startswith(other + "/") for other in paths)]
    named = []
    for top in tops[:_SHOWN]:
        inside = sum(p.startswith(top + "/") for p in paths)
        named.append(top + (" with %d inside it" % inside if inside else ""))
    more = len(tops) - _SHOWN
    return "%s: %s%s" % ("1 new node" if len(paths) == 1 else "%d new nodes" % len(paths), ", ".join(named),
                         " and %d more beside them" % more if more > 0 else "")


def _what(request, count):
    """What the undone steps had done: the new nodes, then the other work, the tidying last. Every step is
    in a line or in the count, so that nobody takes the list for the whole when it isn't."""
    did = request.did[:count]
    paths = list(dict.fromkeys(path for step in did for path, _ in step.made))
    work = [step for step in did if not step.made and not step.tidy]
    named = [step.words for step in work if step.words]
    lines = [_new_nodes(paths)] if paths else []
    lines += named[:_SHOWN]
    more = len(work) - len(named[:_SHOWN])
    if more:
        lines.append("%s%s" % ("" if not lines else "and ", "1 other step" if more == 1 else "%d other steps" % more))
    lines += dict.fromkeys(step.words for step in did if step.tidy)
    return "\n".join(["", *("- " + line for line in lines)]) if lines else ""


def _left(hou, request):
    """Nodes the request made that are still there after all its steps were undone."""
    there = []
    for path, session in dict.fromkeys(request.made):
        try:
            node = hou.node(path)                # the artist's old node may have the name again
            if node is not None and session in (None, node.sessionId()):
                there.append(path)
        except Exception as exc:  # noqa: BLE001 -- unreadable: nothing is claimed about it
            logger.debug("%s not read after undo: %s", path, exc)
    return there


def _newest(hou):
    try:
        labels = hou.undos.undoLabels()
        newest = record.plain(labels[0]) if labels else ""
        return newest if isinstance(newest, str) else ""
    except Exception as exc:  # noqa: BLE001 -- no Houdini, or unreadable: nothing is claimed about it
        logger.debug("undo labels unreadable: %s", exc)
        return ""


def _cache(presses):
    """A cache is written in the background. Its network can't go meanwhile: Houdini can hang on that."""
    return ("\"Undo that\" doesn't take a cache back, because it is written in the background. If it is still being written, "
            "type \"stop the cache\" and wait until it has stopped. Then %s Ctrl+Z in Houdini's window. "
            "Files it wrote stay on disk. Nothing was changed." % ("one" if presses == 1 else "%d times" % presses))


def words(done, hou=None, before=None):
    """What to tell the artist. ``done``: an ``undo_record.Outcome``. ``before``: the request that
    the next "undo that" would take."""
    request = done.request
    if done.how == record.NOTHING:
        newest = _newest(hou)
        if newest == record.START_CACHE:
            return _cache(1)
        if newest.lower().startswith("synapse"):  # its own buttons: a layout, a saved network put in
            return ("The newest step in Houdini's undo list is \"%s\". SYNAPSE can't take that one back by itself. "
                    "One Ctrl+Z in Houdini's window does. Nothing was changed." % newest)
        return "SYNAPSE has changed nothing here that it could take back. " + BY_HAND
    named = _named(request)
    if done.how == record.TAKEN:
        text = "Took back %s: %s.%s" % (named, _steps(done.steps), _what(request, done.steps))
        notes = []
        if done.earlier:
            notes.append("You had already undone the other %s." % _steps(done.earlier))
        if done.selecting:
            notes.append("Your selection since then went back too. That changes no node.")
        left = _left(hou, request) if hou is not None else []
        if left:
            notes.append("Still there: %s. Check %s." % (", ".join(left[:_SHOWN]), "it" if len(left) == 1 else "them"))
        if request.unlisted:
            notes.append("Undo was off for part of it, so that part may still be there. Check the scene.")
        if request.files:
            notes.append("Any files it wrote stay on disk.")
        notes.append("Edit > Redo in Houdini brings it back, %s." % (
            "one step" if done.presses == 1 else "%d times for all of it" % done.presses))
        return text + "\n\n" + " ".join(notes)
    if done.how == record.STOPPED:
        return ("Houdini stopped partway: %d of %d steps for %s are undone. The scene is between two states. "
                "Look at the next step under Edit > Undo in Houdini, and go on from there with Ctrl+Z." % (
                    done.steps, done.presses, named))
    if done.how == record.NEWER and done.label == record.START_CACHE:
        return "%s is older in Houdini's undo list than the cache that SYNAPSE started. %s" % (named, _cache(done.presses))
    why = {
        record.NO_STEP: "%s left no step in Houdini's undo list, so there is nothing SYNAPSE can take back.%s" % (
            named, " Any files it wrote stay on disk." if request.files else ""),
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
    why += " Nothing was changed."
    if done.how in (record.NO_STEP, record.GONE) and before is not None:
        why += " The change before it was %s. Type \"undo that\" again to take that one back." % _named(before)
    return why


def _elsewhere(panel, request):
    """Typed in another panel that is still in view. Its chat would go on as if nothing happened."""
    other = request.panel and request.panel()
    try:
        return other is not None and other is not panel and other.isVisible()
    except RuntimeError:                         # closed: Qt has deleted it
        return False


def would_take(request) -> bool:
    """Whether "undo that" would take back this very request now, and not another one."""
    if request is None:
        return False
    plan = record.look(getattr(_hou(), "undos", None))
    return plan.how == record.TAKEN and plan.request is request


def is_last(request) -> bool:
    """No other request is meant by "undo that", whether or not it can be taken back now."""
    known = record.requests(getattr(_hou(), "undos", None))
    return bool(known) and known[-1] is request


def take(panel, line):
    """None: the line is no order to take back the last request. True: it was, and was dealt with.
    False: it was, but not now, so the line stays in the box.
    A new request in the same line isn't sent: it waits in the box, for the artist to send."""
    from synapse.panel import prompt_drive
    hou = _hou()
    undos = getattr(hou, "undos", None)
    known = record.requests(undos)
    from synapse.panel import undo_all
    if prompt_drive.enabled() and undo_all.means_all(line):
        return undo_all.offer(panel, line)
    order = undo_words.read(line, [r.line for r in known])
    if order is None or not order.undo and prompt_drive.waits(panel):
        record.heard()                           # "put it back" while a question waits is its answer
        return None
    if order.limited:
        record.heard()
        _say(panel, line, "SYNAPSE can't undo everything and leave a part of it out. Type \"undo that\" to take back the last request%s. "
             "Nothing was changed." % (", or \"undo everything\" for all of them" if len(known) > 1 else ""))
        return True
    if not known:                                # after a restart only the records in the scene know a change
        from synapse.prompts import records
        if records.might(line):
            record.heard()
            return None
    if not order.named and not (known and record.just_now(known[-1]) and not prompt_drive.model_asked(panel)):
        record.heard()                           # "cancel that" is about what was said last
        return None
    if order.everything and len(known) > 1:
        if order.scoped or not prompt_drive.enabled():       # a part of it, or no yes can be typed
            _say(panel, line, "SYNAPSE takes back one request at a time, and it made changes for %d of yours. "
                 "The last was %s. Type \"undo that\" to take it back. Nothing was changed." % (len(known), _named(known[-1])))
            return True
        if order.rest:
            panel._keep_in_box = order.rest
        return undo_all.offer(panel, line)
    if getattr(panel, "_spatial_running", False) or getattr(panel, "_recipe_running", False):
        from synapse.panel import recipe_action
        panel._chat.append_system_message(recipe_action.BUSY)
        return False
    if known and _elsewhere(panel, known[-1]):
        _say(panel, line, "SYNAPSE's last change was %s, asked in another SYNAPSE panel. Type \"undo that\" there. "
             "Nothing was changed." % _named(known[-1]))
        return True
    prompt_drive.put_away(panel)
    done = record.take_back(undos)
    left = record.requests(undos)
    text = words(done, hou, left[-1] if left else None)
    if done.how == record.TAKEN:
        from synapse.panel import decision_action
        stands = decision_action.still_stands(panel, known[-1])
        text += "\n\n" + stands if stands else ""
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
