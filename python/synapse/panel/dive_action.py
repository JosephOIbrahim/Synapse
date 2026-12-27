"""Typed questions about where a value comes from, why nothing changed and what a node reaches.

No model takes part. ``prompts.dive`` read the line, ``server.dive_read`` finds the answer on
Houdini's main thread, and ``dive_card`` draws it. This file runs one question at a time, asks
when something is missing, asks before anything cooks, and can be stopped.

Learning a node (``SYNAPSE_LEARN=1``) goes by the same questions: the plan and a yes, a run in a
second Houdini, the result, and a second yes before anything is added to the scene.
"""
from __future__ import annotations

import logging
from dataclasses import replace

from synapse.core import scene_tie
from synapse.panel import dive_words as W
from synapse.prompts import dive, dive_pick, shot
from synapse.prompts.actions import ACTIONS
from synapse.prompts.conversation import Question, bare_answer
from synapse.server import dive_read

logger = logging.getLogger(__name__)

RUNNING = "Still working on the last question. Press Esc in Houdini to end it."
BUSY = "A task is still running. Wait for it to finish, or stop it, then ask again."
STOPPING = "Stopping."
STOPPED = "Stopped. Nothing was changed."
MARKED_COOK = "Cooking made Houdini mark the scene as unsaved. No setting, wire or file was changed."
MARKED = "While this was read, Houdini marked the scene as unsaved. SYNAPSE changed no setting, wire or file."
COOK_STOPPED = "The cook was stopped at %s before it finished, so there is no answer. Nothing was changed. Ask again to cook on."
NO_HOUDINI = "This needs an open Houdini scene."
MOVED_UNDER = "The scene file changed while this was being read, so the answer was left out. Ask again."
LOOKS_ON = "SYNAPSE read the settings, wires and flags%s and found no reason there. The chat model looks further."
UNSHOWN = "The scene was read, but the answer could not be shown. Nothing was changed. %s: %s"
LEARNING = "Working in a second Houdini. You can carry on here. Type stop to end it."
STILL_LEARNING = "A node is still being measured in a second Houdini. Type stop to end it first."
#: A read without a cook ends itself well before this. A cook takes what it takes.
MEASURED_ELSEWHERE = "The scene file changed while a node was being measured, so nothing is offered. Its files are in %s."
_WAIT, _WAIT_COOK, _COOK_SECONDS = 30.0, 3600.0, 600.0
_POLL_MS = 1000


def _drive():
    from synapse.panel import prompt_drive
    return prompt_drive


# -- the scene, as far as a question needs it -----------------------------------------------

#: No setup starts like this, so nothing is lost when the stage isn't read for it.
_A_QUESTION = dive.re.compile(r"\s*(?:so |and |but )?(?:why|where|how come)\b", dive.re.I)


def may_read_stage(panel, line, hou) -> bool:
    """Reading the stage for names can cook it. For one of these questions that would be a cook
    nobody said yes to, so the stage is read only when Houdini already holds it."""
    waiting = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    ours = waiting is not None and waiting.action in (*dive.ACTIONS, *shot.ACTIONS)
    if not ours and not shot.read(line or "") and not dive.might(line) and not dive.SLASH.fullmatch(line or "") and not _A_QUESTION.match(line or "") and not (
            dive_pick.enabled() and dive_pick.worth(line or "")):
        return True
    try:
        from synapse.dive import walk
        shown = hou.node("/stage").displayNode()
        return shown is None or walk.cooked(shown)
    except Exception:  # noqa: BLE001 -- no stage to read
        logger.debug("the stage's state was not read", exc_info=True)
        return False


def _displayed(hou, network: str) -> tuple:
    """The node on screen in the network the artist is in: the likeliest one to be asked about."""
    try:
        shown = hou.node(network).displayNode()
        return (shown.path(),) if shown is not None else ()
    except Exception:  # noqa: BLE001 -- a network without a display flag
        logger.debug("no displayed node in %s", network, exc_info=True)
        return ()


def answers(panel, line: str) -> bool:
    """Whether the panel will answer this typed line from the scene, with no model. The words alone
    aren't enough: they can be a question's shape about nothing that is in the scene."""
    drive = _drive()
    if not drive.enabled() or not dive.might(line) or getattr(panel, "_pending_context", None):
        return False
    from synapse.prompts import reader
    return reader.read(line, drive._world(panel, line)).action in dive.ACTIONS


# -- questions ----------------------------------------------------------------------------

_ATTRIBUTE = "What should be followed? Type an attribute or a setting, such as Cd, pscale or exposure."


def question(q: Question, plan: str = "") -> str:
    """The words of one of our questions, or "" for anybody else's."""
    if q.action not in dive.ACTIONS:
        return ""
    lines = ["**%s**" % (ACTIONS[q.action].title)]
    if q.left:
        lines.append("There is no node called %s here." % " or ".join(q.left) + (" Not looked into: %s." % plan if plan else ""))
    if q.asks == "what" and not q.options:
        lines.append(_ATTRIBUTE)
    elif q.asks:
        prims = q.action != dive.MODEL and q.options and all(not o.startswith(("/obj", "/stage")) for o in q.options)
        lines.append("Which setting?" if q.asks == "what" else "Which one on the stage?" if prims else "Which node?")
        if q.options:
            lines.append("\n".join("%d. %s" % (i, o) for i, o in enumerate(q.options, 1)))
            lines.append("Type its number or name." + (" Not looked into: %s." % plan if plan and q.asks == "node" else ""))
        else:
            lines.append("Type its name or path, or select it and type this.")
    else:
        lines += [plan, "Type yes or no."]
    return "\n\n".join(line for line in lines if line)


def _set_waiting_aside(panel) -> None:
    """Drop our question that waits, because another question takes its place. A yes that was
    waiting is said, never dropped quietly, and said now: what the new question ends in (a card,
    "not found", an error) doesn't change that."""
    talk = _drive().talk(panel)
    if talk.waiting is None or talk.waiting.action not in dive.ACTIONS:
        return
    gone = talk.drop()
    if gone.asks is None:
        from synapse.panel import prompt_text
        _drive().say(panel, prompt_text.set_aside(gone))


def show(panel, q: Question) -> bool:
    """Put a question on screen. Learning works out its plan first, and may turn out not to be possible."""
    hou, plan = _drive()._hou(), ""
    if q.asks == "node" and q.left and not q.options and hou is not None:
        # The list a line is read against leaves out the insides of locked assets, and our own answers name nodes there.
        inside, plan = dive_read.called(hou, None, q.left[0])
        if len(inside) == 1 and not plan and q.action not in dive._WRITES:
            return run(panel, q.action, {**q.values, "node": inside[0]}, q.line)
        plan = "; ".join(p for p in (plan, "%d more called that" % (len(inside) - 9) if len(inside) > 9 else "") if p)
        q = replace(q, options=inside[:9], left=() if inside else q.left)
    if q.asks == "node" and not q.options and hou is not None:
        q = replace(q, options=_displayed(hou, _network(hou)))
    if q.asks is None and q.action == dive.LEARN:
        q, plan = _plan(panel, hou, q)
        if q is None:
            waiting = _drive().talk(panel).waiting
            if waiting is not None and waiting.action == dive.LEARN:    # never another feature's yes
                _drive().talk(panel).drop()
            _drive().say(panel, plan)
            return True
    elif q.asks is None and q.action == dive.COOK:
        plan = _cook_plan(q.values)
    elif q.asks is None and q.action == dive.BUILD:
        plan = q.values["says"]
    _drive().ask(panel, q, plan)
    return True


def _network(hou) -> str:
    from synapse.panel import prompt_world
    return prompt_world._network(hou)


def answered(panel, line: str) -> "bool | None":
    """A line typed while one of our questions waits. None: it is for somebody else."""
    talk = _drive().talk(panel)
    q = talk.waiting
    if q is None or q.action not in dive.ACTIONS:
        return None
    if dive.might(line):                            # another question of the same kind takes its place
        found = dive.read(line, _drive()._world(panel, line))
        if found is None and dive.form(line) is not None:
            return None                             # for the model, which says it set this one aside
    else:
        found = None
    if found is not None:
        panel._hide_turn_receipt()
        _drive()._heard(panel, line)
        _set_waiting_aside(panel)
        if found.asks:
            return show(panel, Question(found.action, dict(found.values), found.asks, found.options, found.left, line))
        return run(panel, found.action, dict(found.values), line)
    if not q.asks:
        return None
    from synapse.prompts import reply
    said = reply._nth(line.lower(), q.options)
    got = None
    if said:
        got = {**q.values, q.asks: said}
    elif q.asks == "node":
        got = dive.answer(line, q.values, q.options, _drive()._world(panel, line))
    else:
        got = _what_was_said(line, q)
    if got is None:
        return None
    panel._hide_turn_receipt()
    _drive()._heard(panel, line)
    talk.drop()
    if isinstance(got, dive.Found):
        return show(panel, replace(q, options=got.options, left=()))
    if q.action == dive.LEARN:
        return show(panel, replace(q, values=got, asks=None, options=(), left=()))
    return run(panel, q.action, got, q.line or line)


#: What people type to a person, not to a list. None of these is taken for an attribute's name.
_CHAT = frozenset("""ok okay yes yeah yep yup no nope nah cool great nice perfect awesome good fine sure wait hold hmm hm um uh
    what why how who where when which huh stop cancel quit exit back never nevermind nvm forget thanks thank thx ty cheers please pls
    continue go done next again hi hello hey yo bye help maybe later sorry oops nothing none something anything this it that these
    those here there them lol wow right alright exactly correct wrong bad sweet neat super excellent brilliant fantastic lovely
    interesting really seriously actually anyway so then well not now never mind on idea hang""".split())
#: A line of several words is an attribute only when one of these says so.
_SAYS_ATTRIBUTE = frozenset("point prim primitive vertex detail group attribute attrib primvar".split())


def _what_was_said(line: str, q: Question) -> "dict | None":
    """The setting out of the list, or the attribute to follow."""
    text = dive.plain(line)
    # "yes" or "never mind" is no attribute. A capital N is: the normals.
    said, words = text.lower(), text.lower().split()
    typed = [w.strip(" ,.!?") for w in line.lower().split()]
    if (bare_answer(text) or all(w in _CHAT for w in typed)) and text not in dive.ATTRIBUTES:
        return None
    if q.options:
        near = [o for o in q.options if o.rpartition("/")[2].lower() == text.lower() or o.lower() == text.lower()]
        return {**q.values, "what": near[0]} if len(near) == 1 else None
    found = dive.form("trace %s" % text) if len(words) < 4 else None
    if len(words) > 1 and not (_SAYS_ATTRIBUTE & {words[0], words[-1]}) and not dive.is_said(said):
        return None
    if found is None and dive.re.fullmatch(r"@?[A-Za-z_]\w*", text):
        return {**q.values, "what": text.lstrip("@")}
    return {**q.values, "what": found.what} if found else None


def slash(panel, line: str) -> bool:
    """``/trace``, ``/why``, ``/reach`` and ``/who``."""
    drive = _drive()
    found = dive.slash(line, drive._world(panel, line))
    if found is None:
        return False
    if _busy(panel):
        drive.say(panel, _busy(panel))
        return False
    panel._hide_turn_receipt()
    drive._heard(panel, line)
    _set_waiting_aside(panel)
    if found.asks:
        return show(panel, Question(found.action, dict(found.values), found.asks, found.options, found.left, line))
    return run(panel, found.action, dict(found.values), line)


# -- the read -------------------------------------------------------------------------------

def _busy(panel) -> str:
    if getattr(panel, "_dive_running", False):
        return RUNNING
    if any(getattr(panel, name, False) for name in ("_spatial_running", "_recipe_running", "_report_running")):
        return BUSY
    # A typed question is refused while a model task runs; a slash command is the same question.
    from synapse.panel.synapse_panel import _ACTIVE_PANEL_WORKERS
    worker = getattr(panel, "_worker", None)
    if _ACTIVE_PANEL_WORKERS or worker is not None and worker.isRunning():
        return BUSY
    return ""


def _seams(panel):
    """How to leave the Qt thread and come back. The tests put their own here."""
    from synapse.panel.synapse_panel import _spatial_launch_default
    from synapse.server.main_thread import run_on_main
    own = getattr(panel, "_spatial_run_on_main", None)
    on_main = (lambda fn, timeout=None: own(fn)) if own else run_on_main
    return getattr(panel, "_spatial_launch", None) or _spatial_launch_default, on_main


def run(panel, action: str, values: dict, line: str, cook: bool = False) -> bool:
    drive = _drive()
    if action == dive.COOK:
        held = values["ask"]
        return run(panel, held["action"], dict(held["values"]), held["line"], cook=True)
    if action == dive.LEARN:
        return _learn(panel, values, line)
    if action == dive.BUILD:
        return _build(panel, values, line)
    why_not = _busy(panel)
    if why_not:
        drive.say(panel, why_not)
        return True
    hou = drive._hou()
    if hou is None:
        drive.say(panel, NO_HOUDINI)
        return True
    launch, on_main = _seams(panel)
    messages, hip, tie = getattr(panel, "_messages", None), drive._hip(), scene_tie.Tie()
    panel._dive_running, panel._dive_stop = True, False
    if cook:
        drive.say(panel, "Cooking to find out. Press Esc in Houdini to stop.")

    def done(reply, stopped, error):
        panel._dive_running = False
        if tie.cut or drive._hip() != hip:          # its paths belong to the other file
            drive.say(panel, MOVED_UNDER)
            return
        try:
            _finish(panel, action, values, line, reply, stopped, error, cook, messages)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat, never swallowed
            logger.exception("the answer for %s could not be shown", action)
            drive.say(panel, UNSHOWN % (type(exc).__name__, exc))

    def work():
        reply, stopped, error = None, False, None
        try:
            reply, stopped = on_main(lambda: _read(panel, hou, action, values, cook), timeout=_WAIT_COOK if cook else _WAIT)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat, never swallowed
            logger.exception("the scene could not be read for %s", action)
            error = drive._timed_out(exc) or "This could not be read. %s: %s" % (type(exc).__name__, exc)
        try:
            scene_tie.delivering(on_main)(lambda: done(reply, stopped, error))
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
    """On Houdini's main thread. Esc in Houdini ends it at the next look. So does a
    closing panel, or a typed stop where the panel still takes a line: a read keeps Houdini's own thread busy."""
    from synapse.server.long_operation import OperationCancelled, long_operation
    from synapse.server.main_thread import quiet_history
    with long_operation("SYNAPSE: %s" % ACTIONS[action].title.lower()) as op, quiet_history(hou):
        count = [0]

        def stopped() -> bool:
            if getattr(panel, "_dive_stop", False):
                return True
            count[0] += 1
            if count[0] % 50 == 1:
                try:
                    op.step(None, "")
                except OperationCancelled:
                    return True
            return False
        more = {"seconds": _COOK_SECONDS, "cook": True} if cook else {}
        budget = dive_read.Limit(stopped, **more)
        node, what = values.get("node", ""), values.get("what", "")
        if what.startswith("/") and action != dive.TRACE:       # a setting picked from the list
            node, what = what, ""
        before = _unsaved(hou)
        reply = dive_read.read(hou, action.partition("_")[2], node, what, budget=budget, network=values.get("network") or _network(hou),
                               slider=bool(values.get("slider")), setting=bool(values.get("setting")))
        if before is False and _unsaved(hou) and getattr(reply, "answer", None) is not None:
            reply = replace(reply, note=" ".join(p for p in (reply.note, MARKED_COOK if cook else MARKED) if p))
        if budget.cook_stopped:
            return COOK_STOPPED % budget.cook_stopped, True
        return reply, budget.was_stopped


def _unsaved(hou):
    try:
        return bool(hou.hipFile.hasUnsavedChanges())
    except Exception:  # noqa: BLE001 -- not known is not the same as saved
        logger.debug("whether the scene is saved was not read", exc_info=True)
        return None


def _finish(panel, action, values, line, reply, stopped, error, cook, messages) -> None:
    """On the Qt thread: the card, the next question, or the reason there is neither."""
    drive = _drive()
    if error or stopped:
        drive.say(panel, error or (reply if isinstance(reply, str) else STOPPED))
        return
    said = _named_already(line, reply)
    if said and said != values.get("node"):                                        # "the rim is dim on OUT": of rim and spill, rim was named
        run(panel, action, {**values, "node": said}, line, cook=cook)
        return
    if reply.choose:
        if reply.says:
            drive.say(panel, reply.says)
        left = {k: v for k, v in values.items() if k != reply.choose}
        if reply.choose == "node" and reply.options and "node" in values:
            left["network"] = values["node"]
        show(panel, Question(action, left, reply.choose, reply.options, (), line))
        return
    if reply.answer is None:
        drive.say(panel, reply.says)
        return
    if _hand_on(panel, action, values, line, reply, cook, messages):
        return
    if reply.would_cook and not cook:
        why = getattr(reply, "kind", "") == "why"
        if why:                     # what the settings say first, then the question that settles it
            _card(panel, W.story(reply.kind, reply.answer, reply.stage, reply.setting_of), line, messages, W.signed(values))
        show(panel, Question(dive.COOK, {"ask": {"action": action, "values": dict(values), "line": line},
                                         "nodes": tuple(reply.would_cook), **({"sorted": True} if values.get("sorted") else {}),
                                         **({"why": True} if why else {})}, line=line))
        return
    view = W.may_it_go(W.story(reply.kind, reply.answer, reply.stage, reply.setting_of), reply.answer, line)
    if dive.form(line) is None and not dive.SLASH.fullmatch(line or ""):    # read from free words: say what was understood
        view = replace(view, read_as=dive_pick.words(action, values))
    if reply.note:
        # "Nothing was changed" beside an asterisk in the title bar would read as a lie.
        foot = view.foot.replace(W.UNTOUCHED, "the scene was marked as unsaved") if MARKED in reply.note or MARKED_COOK in reply.note else view.foot
        view = replace(view, more=" ".join(p for p in (view.more, reply.note) if p), foot=foot)
    _card(panel, view, line, messages, W.signed(values))


_FOR_THE_MODEL = ("the panel already read the scene for this question and found no reason: %s. It can have looked at another node than the "
                  "artist means. Look further and say what the reason is, or what you could not check. Change nothing before the artist says so")
_FOR_THE_MODEL_CHARS = 1200


def _hand_on(panel, action, values, line, reply, cook, messages) -> bool:
    """A why that ended without a reason goes to the chat model, with what was read. False: the card says it, as before.

    ``/why`` asks for this reading and gets it. A node that the line names and Houdini hasn't cooked gets the question
    about cooking first, since that can settle it."""
    if action != dive.WHY or dive.SLASH.fullmatch(line or "") or not W.no_reason(reply.answer) or getattr(panel, "_messages", None) is not messages:
        return False
    node = str(values.get("node") or getattr(reply.answer, "source", ""))
    if reply.would_cook and not cook and node.rpartition("/")[2].lower() in dive.re.findall(r"[a-z0-9_]+", line.lower()):
        return False
    read = W.text(W.story(reply.kind, reply.answer, reply.stage, reply.setting_of))
    read = dive.re.sub(r"\s+", " ", dive.re.sub(r"\s*\n\s*(?:- )?", "; ", read.strip())).replace("[", "(").replace("]", ")")
    if len(read) > _FOR_THE_MODEL_CHARS:
        read = read[:_FOR_THE_MODEL_CHARS].rpartition(" ")[0] + " ..."
    added, panel._pending_context = getattr(panel, "_pending_context", []), []      # attached since, for the next line
    panel._line_shown, panel._scene_read = line, _FOR_THE_MODEL % read.rstrip(". ")
    try:
        sent = bool(panel._send(line, to_model=True))
    finally:
        panel._pending_context, panel._line_shown, panel._scene_read = added, None, ""
        panel._sync_attachment_button()
    if sent:
        _drive().say(panel, LOOKS_ON % (" from %s" % node if node else ""))
    return sent


#: The line sets a name apart: "not the key", "besides fill", "the key is fine, the other one".
_NOT_THAT_ONE = dive.re.compile(r"\b(?:not|isn['\u2019]?t|besides?|except|but|other|others|else|fine|ok|okay|instead|without|never|skip|leave|rather|no|nor|don['\u2019]?t|aren['\u2019]?t|apart from|ignor\w+)\b", dive.re.I)
_NO_IDEA = dive.re.compile(r"\bno (?:idea|clue)\b|\bi (?:don['\u2019]?t (?:know|get|see)|never touched)\b", dive.re.I)


def _named_already(line: str, reply) -> str:
    """The one option that the line names, when it names exactly one."""
    if reply.choose != "node" or len(reply.options) < 2 or _NOT_THAT_ONE.search(_NO_IDEA.sub("", line)):
        return ""
    heard = set(dive.re.findall(r"[a-z0-9_]+", line.lower()))
    fits = [o for o in reply.options if o.rstrip("/").rpartition("/")[2].lower() in heard]
    return fits[0] if len(fits) == 1 else ""


def _card(panel, view, line, messages, signed=W.SIGNED) -> None:
    from synapse.panel.dive_card import shelf
    shelf(panel._chat).add(view, signed)
    if getattr(panel, "_messages", None) is messages:           # not after another scene was opened
        panel._spatial_remember("%s\n\n%s" % (W.text(view), W.NOTE), ask=line)


def _cook_plan(values: dict) -> str:
    nodes = values["nodes"]
    named = ", ".join(nodes[:4]) + (" and %d more" % (len(nodes) - 4) if len(nodes) > 4 else "")
    first = "To be sure, Houdini has to cook" if values.get("why") else "Houdini has not worked this out yet, so SYNAPSE can't read it. It would have to cook"
    return ("%s %s: %s.\n\nIt can take as long as cooking them by hand. Nothing in the scene is changed. Cook now?" % (
        first, W.count(len(nodes), "node"), named))


def close(panel) -> None:
    """The panel is closing: a measurement still under way would have nobody to report to."""
    panel._dive_stop = True
    job, panel._dive_job = getattr(panel, "_dive_job", None), None
    if job is None:
        return
    panel._dive_timer.stop()
    try:
        job.discard()
    except Exception:  # noqa: BLE001 -- closing must go on
        logger.warning("the measurement was not cleared away", exc_info=True)


def stop(panel) -> bool:
    """End the read or the measurement that is under way. False when there is none."""
    if getattr(panel, "_dive_running", False):
        panel._dive_stop = True
        return True
    job = getattr(panel, "_dive_job", None)
    if job is not None:
        job.stop()
        return True
    return False


# -- learning a node ---------------------------------------------------------------------------

def _learnable(hou, path: str):
    """The geometry node the question is about: itself, or what an object shows."""
    from synapse.dive import walk
    node = hou.node(path)
    if node is None:
        return None, "There is no node at %s." % path
    if walk.category(node) == "Object":
        inner = walk.result(node, 0, hou).node
        return (inner, "") if inner is not None else (None, "%s shows no geometry." % path)
    if walk.category(node) != "Sop":
        return None, "Only geometry nodes can be measured. %s is not one." % path
    return node, ""


def _free_sliders(hou, node) -> list:
    """Decimal sliders that nothing else drives and that have a range to try."""
    from synapse.dive import walk
    out = []
    for parm in dive_read.sliders(node):
        template = walk.ask(parm, "parmTemplate")
        low, high = walk.ask(template, "minValue"), walk.ask(template, "maxValue")
        if walk.ask(template, "type") != hou.parmTemplateType.Float or low is None or high is None or not high > low:
            continue
        driven = walk.ask(parm, "isLocked", False) or walk.ask(parm, "keyframes", ()) or walk.ask(parm, "expression", None)
        if not driven:
            out.append({"parm": parm.path()})
    return out


def _plan(panel, hou, q: Question):
    """``(question, plan)``, or ``(None, why not)``. Reads only: no cook, no file."""
    from synapse.dive.learn import job, sampling
    if hou is None:
        return None, NO_HOUDINI
    if getattr(panel, "_dive_job", None) is not None:
        return None, STILL_LEARNING
    node, why_not = _learnable(hou, q.values["node"])
    if why_not:
        return None, why_not
    rows = _free_sliders(hou, hou.node(q.values["node"])) or _free_sliders(hou, node)
    if not rows:
        return None, "%s has no free decimal slider with a range to try." % node.path()
    if len(rows) > sampling.MAX_SLIDERS:
        return None, ("%s has %d sliders, too many to try at once. Put the ones that matter on a null, or ask about "
                      "a node with at most %d." % (node.path(), len(rows), sampling.MAX_SLIDERS))
    try:
        planned = job.plan(hou, node.path(), rows, q.values["mode"])
    except job.PlanRefusal as no:
        return None, str(no)
    panel._dive_plan = planned
    names = ", ".join(s["name"] for s in planned["sliders"])
    aim = ("Find out what each slider moves" if q.values["mode"] == "xray" else "Try to make a preview of it. It may turn out that a small "
           "model can't stand in for this node, and then SYNAPSE says so")
    plan = "\n\n".join([aim + ".", planned["text"], "Sliders: %s." % names, *planned["notes"], "Start?"])
    return replace(q, values={**q.values, "node": node.path()}), plan


def _learn(panel, values: dict, line: str) -> bool:
    from synapse.dive.learn import job
    drive, planned = _drive(), getattr(panel, "_dive_plan", None)
    panel._dive_plan = None
    if planned is None or planned["node"] != values["node"] or planned["mode"] != values["mode"]:
        drive.say(panel, "That plan is no longer there. Ask again.")
        return True
    if getattr(panel, "_dive_job", None) is not None:
        drive.say(panel, STILL_LEARNING)
        return True
    start = getattr(panel, "_dive_job_start", None) or job.start
    try:
        panel._dive_job = start(drive._hou(), planned, yes=True)
    except job.PlanRefusal as no:
        drive.say(panel, str(no))
        return True
    drive.say(panel, LEARNING)
    _watch(panel, planned, line)
    return True


def _watch(panel, planned: dict, line: str) -> None:
    from synapse.panel.dive_card import QtCore
    timer = panel._dive_timer = QtCore.QTimer(panel)
    timer.setInterval(_POLL_MS)
    hip = _drive()._hip()
    timer.timeout.connect(lambda: _polled(panel, planned, line, hip))
    timer.start()


def _polled(panel, planned: dict, line: str, hip: str) -> None:
    job = getattr(panel, "_dive_job", None)
    if job is None:
        return
    got = job.poll()
    if got["state"] == "running":
        _progress(panel, got)
        return
    panel._dive_timer.stop()
    panel._dive_job, panel._dive_told = None, 0
    if _drive()._hip() != hip:
        _drive().say(panel, MEASURED_ELSEWHERE % job.folder)
        return
    _learned(panel, planned, line, job, got)


def _progress(panel, got: dict) -> None:
    """A line at a quarter, half and three quarters, so a long run isn't silent and isn't noisy."""
    done, total = got.get("done") or 0, got.get("total") or 0
    quarter = int(4 * done / total) if total else 0
    if 0 < quarter < 4 and quarter > getattr(panel, "_dive_told", 0):
        panel._dive_told = quarter
        _drive().say(panel, "%d of %d settings measured." % (done, total))


def _learned(panel, planned: dict, line: str, job, got: dict) -> None:
    drive = _drive()
    if got["state"] != "done":
        drive.say(panel, got.get("message") or "The measurement ended without a result.")
        return
    if planned["mode"] == "xray":
        text = "**What the sliders on %s do**\n\n%s" % (planned["node"], "\n".join("- " + row for row in got["report"]["lines"]))
    else:
        text = "**A preview of %s**\n\n%s" % (planned["node"], got["claim"])
    panel._chat.append_synapse_message(text, signed=W.SIGNED)
    panel._spatial_remember(text, ask=line)
    if planned["mode"] == "learn" and got.get("verdict"):
        show(panel, Question(dive.BUILD, {"node": planned["node"], "folder": job.folder, "says":
                                          "Add the preview beside %s? It is one undo step. The original is not touched." % planned["node"]},
                             line=line))


def _build(panel, values: dict, line: str) -> bool:
    """The second yes. One undo step on the main thread, with the panel's receipt."""
    from synapse.dive.learn import network

    def words(made, error):
        if error or not made:
            return "", "The preview was not added. %s" % (error or "SYNAPSE could not confirm it. Look at the network.")
        text = "Added %s, as one undo step. %s" % (made["node"], made["claim"])
        if made["source_check"] != "same":
            text += "\n\nWhether the original changed since it was measured couldn't be checked."
        return text, ""

    def build():
        from synapse.server.main_thread import run_on_main
        hou = _drive()._hou()
        try:
            return run_on_main(lambda: network.build(hou, values["folder"]), timeout=60.0, label="dive_build"), None
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.warning("the preview was not added", exc_info=True)
            return None, _drive()._timed_out(exc) or str(exc) or type(exc).__name__
    return _drive()._edit(panel, build, words, line, lambda made: {"added": [made["node"]]} if made else None)


__all__ = ["answered", "may_read_stage", "question", "run", "show", "slash", "stop"]
