"""The artist types "undo everything": what SYNAPSE did since the scene was opened, after one yes.

It presses Houdini's own Undo, from the newest step down, and only as far as the steps are SYNAPSE's own
(core/undo_record.py). The question says what goes and what stays. Everything is read again at the yes, and
when something changed meanwhile, the question is asked again with the new list.

The reply says "all of SYNAPSE's steps" only when the first change since the opening was still in the list and went
too, and nothing was done without an undo step. It speaks of steps, not of the scene: a node that edits itself while
Houdini undoes leaves that edit without a step (seen in 22.0.508), and nothing here can know of it. It never says that the scene is as it was opened: the artist may
have worked before SYNAPSE's first change.
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager

from synapse.core import undo_record as record
from synapse.panel.undo_request import _SHOWN, _elsewhere, _left, _named, _steps

logger = logging.getLogger(__name__)

ACTION = "undo_all"
_US = r"(?:you|synapse|the ai|the assistant)(?:'ve| have| has)?"
_SINCE = (r"(?:since|from when|after) (?:i|we) (?:opened|loaded|started)(?: up)?(?: (?:it|(?:the|this|my) (?:scene|file|shot|hip|session)))?|"
          r"since (?:the|this|my) (?:scene|file|shot|hip) (?:was opened|was loaded|opened)|since opening(?: (?:it|(?:the|this|my) (?:scene|file|shot|hip)))?|"
          r"(?:from |in |of )?(?:this|the) (?:whole )?session|today")
#: Every change SYNAPSE made, in a line that says nothing else.
_ALL = re.compile(
    r"(?:(?:please|ok|okay|no|actually|now|just|hey|synapse|can you|could you|would you|will you) )*"
    r"(?:undo|revert|reverse|take back|roll back|scrap|throw away|throw out|rewind) "
    r"(?:(?:absolutely |literally )?(?:everything|all)(?: of)?(?: (?:it|that|this))?|(?:all(?: of)?|every one of) (?:your|synapse's|the) (?:changes|edits|work|steps)|"
    r"every (?:change|edit|single change)|the lot|your (?:changes|edits|work))"
    r"(?P<who> (?:that )?%s (?:just )?(?:did|done|changed|made|touched|edited|built|added)(?: (?:here|in here|(?:to|in) (?:the|this|my) (?:scene|file|shot)))?)?"
    r"(?P<since> (?:%s))?(?: (?:please|thanks|thank you|now))*" % (_US, _SINCE))


def means_all(line: str) -> bool:
    """It asks for everything SYNAPSE did since the scene was opened."""
    low = " ".join(re.sub(r"[,.!?]+(?=\s|$)", " ", (line or "").lower().replace("’", "'")).split())
    low = re.sub(r"\bun-do\b", "undo", low)
    if re.fullmatch(r"(?:please )?undo the rest(?: please)?", low):     # offered by the reply when settings are left
        return True
    said = _ALL.fullmatch(low)
    return bool(said and (said["since"] or said["who"] and "just" not in said["who"]))


# -- words ------------------------------------------------------------------------------------

def _count(number, word):
    return "1 %s" % word if number == 1 else "%d %ss" % (number, word)


def _what(plan, panel, requests=None) -> str:
    """ "7 steps in Houdini, for 3 requests:" and the list."""
    went = plan.requests if requests is None else requests
    rows = ["- %s: %s%s" % (_named(r), _steps(plan.steps(r)), ", asked in another SYNAPSE panel" if _elsewhere(panel, r) else "") for r in went[:_SHOWN]]
    more = len(went) - _SHOWN
    rows += ["- and %s before them" % _count(more, "request")] if more > 0 else []
    names = list(dict.fromkeys("“%s”" % label for label in plan.others))
    if names:
        rows.append("- no request, but a button or another program: %s%s (%s)" % (
            ", ".join(names[:_SHOWN]), " and %d more" % (len(names) - _SHOWN) if len(names) > _SHOWN else "", _steps(len(plan.others))))
    return "%s in Houdini%s:\n%s" % (_steps(len(plan.labels) - plan.selecting), ", for %s" % _count(len(went), "request") if went else "", "\n".join(rows))


def _names(requests) -> str:
    more = len(requests) - _SHOWN
    return ", ".join(_named(r) for r in requests[:_SHOWN]) + (" and %d more" % more if more > 0 else "")


def _in_the_way(plan) -> str:
    """The step SYNAPSE doesn't go past."""
    if plan.stop == record.START_CACHE:
        return "a cache that SYNAPSE started, which is written in the background"
    if plan.stop == record.PUT_BACK:
        return "the one that put settings back to before SYNAPSE"
    return "“%s”, which isn't a step of SYNAPSE's" % plan.stop


def _stays(plan) -> list:
    """What would still be there afterwards, as far as SYNAPSE can tell."""
    out = []
    older = [r for r in plan.stay if r is not plan.cut]
    if plan.stop and plan.cut:
        out.append("%s. SYNAPSE doesn't undo past it. It lies between the steps for %s, so that request stays whole." % (_in_the_way(plan).replace("a cache", "A cache", 1), _named(plan.cut)))
    elif plan.stop and older:
        out.append("%s. SYNAPSE doesn't undo past it." % _in_the_way(plan).replace("a cache", "A cache", 1).replace("the one", "The step", 1))
    elif plan.cut:
        out.append("Houdini's undo list no longer holds all of %s, so it stays whole." % _named(plan.cut))
    if older:
        out.append("%s: %s." % ("One older request" if len(older) == 1 else "%d older requests" % len(older), _names(older)))
    if plan.loose:
        out.append("Part of %s: it left no undo step." % _names(plan.loose))
    if plan.outside:
        out.append("Other changes by SYNAPSE that no request in the panel made, such as a button's or another program's.")
    if not plan.all and not out:
        out.append("Perhaps older changes: the list doesn't reach back to SYNAPSE's first one since this scene was opened.")
    if plan.files:
        out.append("Any files it wrote, such as renders and caches.")
    return ["\n".join(["**What stays:**", *("- " + row for row in out)])] if out else []


def question(q) -> str:
    """The question in words, or "" for another one."""
    if q.action != ACTION:
        return ""
    plan = q.values["plan"]
    parts = ["Undo " + q.values["what"]]
    if plan.all:
        parts.append("Those are all of SYNAPSE's steps since this scene was opened. Your own work from before its first change stays.")
    parts += _stays(plan)
    if plan.selecting:
        parts.append("Your selection goes back too.")
    return "\n\n".join(parts + ["Undo it? Type yes or no."])


def _nothing(plan) -> str:
    """Why there is nothing to ask about."""
    if plan.how == record.OFF:
        return "Undo is switched off in Houdini, or can't be read right now."
    if plan.how == record.NO_STEP:
        return "What SYNAPSE did since this scene was opened left no step in Houdini's undo list, so it can't be undone this way."
    if plan.how == record.NOTHING:
        return "SYNAPSE has changed nothing since this scene was opened that it could undo."
    if plan.how == record.NEWER and not plan.cut:
        why = "The newest step in Houdini's undo list is %s. SYNAPSE doesn't undo past it." % _in_the_way(plan)
    elif plan.how == record.NEWER:
        why = "%s lies between the steps for %s, and SYNAPSE doesn't undo past it." % (_in_the_way(plan).capitalize() if plan.stop == record.START_CACHE else _in_the_way(plan), _named(plan.cut))
    elif plan.how == record.CUT:
        why = "Houdini's undo list no longer holds all of %s, so SYNAPSE can't take it back whole." % _named(plan.cut)
    else:
        why = "None of SYNAPSE's steps is in Houdini's undo list now. They were undone already, or the list was emptied."
    return why


def _by_itself(plan) -> str:
    """Ahead of an offer that leaves the step in the way alone: Houdini's Undo can't pass it, and the offer needn't."""
    if plan.how != record.NEWER or plan.stop == record.PUT_BACK:
        return ""
    return "%s is newer than SYNAPSE's steps, and Houdini's Undo would take it back first. It can stay: what SYNAPSE did goes back by itself, as one new step." % (
        "A cache that SYNAPSE started" if plan.stop == record.START_CACHE else "“%s”, which isn't a step of SYNAPSE's," % plan.stop)


def words(done, plan, left=(), panel=None, unlike=None) -> str:
    """What was undone, and what is still there. ``left``: nodes the requests made that are there all the same.
    ``unlike``: how many settings SYNAPSE's records name, and those that don't read as before."""
    if done.how == record.STOPPED:
        text = "Houdini stopped partway. %s undone" % ("No step is" if not done.steps else "%d of %s are" % (done.steps, _steps(len(plan.labels))))
        text += ": all of %s." % _names(done.requests) if done.requests else "."
        if done.part:
            text += " %s may be half undone, so the scene can be between two states." % _named(done.part)
        return text + "\n\nLook at the next step under Edit > Undo in Houdini and go on from there. Edit > Redo brings back what was undone."
    parts = ["Undid " + _what(plan, panel)]
    if left:
        parts.append("Still there: %s. Check %s." % (", ".join(left[:_SHOWN]) + (" and %d more" % (len(left) - _SHOWN) if len(left) > _SHOWN else ""), "it" if len(left) == 1 else "them"))
    elif unlike and unlike[1]:
        rows = ["- %s · %s: now %s, before %s" % row for row in unlike[1][:_SHOWN]]
        more = len(unlike[1]) - _SHOWN
        parts.append("**%s read as before**, although SYNAPSE's steps are undone:\n%s\nA node may have changed itself during the undo. Check %s." % (
            "1 setting doesn't" if len(unlike[1]) == 1 else "%d settings don't" % len(unlike[1]),
            "\n".join(rows + (["- and %d more" % more] if more > 0 else [])), "it" if len(unlike[1]) == 1 else "them"))
    elif plan.all:
        parts.append("Those were all of SYNAPSE's steps since this scene was opened." + (
            " I compared the %s in its records, and %s as before." % (_count(unlike[0], "setting"), "it reads" if unlike[0] == 1 else "they read") if unlike and unlike[0] else ""))
    parts += _stays(plan)
    parts.append("Edit > Redo in Houdini brings it back, %s, until the next edit." % ("one step" if done.steps == 1 else "%d times for all of it" % done.steps))
    return "\n\n".join(parts)


# -- the order, and the yes --------------------------------------------------------------------------

def _hou():
    from synapse.panel import undo_request
    return undo_request._hou()


def _blocked(panel) -> str:
    """Why it can't be done now, or ""."""
    if getattr(panel, "_spatial_running", False) or getattr(panel, "_recipe_running", False):
        return "A task is still running. Wait for it to finish, or stop it."
    from synapse.sims import cache_control
    writing = cache_control.writing()                # its network can't go meanwhile: Houdini can hang on that
    if writing:
        return ("A cache is being written on %s. Wait for it, or type “stop the cache”." % ", ".join(writing[:_SHOWN]))
    return ""


def offer(panel, line: str, heard: bool = False) -> bool:
    """Say what would go, and ask. ``heard``: the line is on screen already."""
    from synapse.panel import prompt_drive
    from synapse.prompts.conversation import Question
    plan = record.reach(getattr(_hou(), "undos", None))
    stop = _blocked(panel) or (_nothing(plan) if plan.how != record.TAKEN else "")
    prompt_drive.went_on(panel)
    panel._hide_turn_receipt()
    if not heard:
        record.heard()
        prompt_drive._heard(panel, line)
    if stop:
        if plan.how not in (record.NOTHING, record.OFF) and not _blocked(panel) and _settings(panel, line, _by_itself(plan) or stop):
            return True
        prompt_drive.say(panel, stop + " Nothing was changed.")
        return True
    prompt_drive.ask(panel, Question(ACTION, {"plan": plan, "what": _what(plan, panel)}, line=line))
    return True


@contextmanager
def _no_cooking(hou):
    """Nothing cooks between two undo steps, in the artist's own update mode again afterwards. Houdini makes an undo
    step of a switch, which would lie on top of SYNAPSE's and empty the redo list, so both go without one."""
    try:
        mode, manual = hou.updateModeSetting(), hou.updateMode.Manual
        if mode == manual:
            mode = None
        else:
            with hou.undos.disabler():
                hou.setUpdateMode(manual)
    except Exception:  # noqa: BLE001 -- then it is only slower
        logger.debug("the update mode was not changed", exc_info=True)
        mode = None
    try:
        yield
    finally:
        if mode is not None:
            with hou.undos.disabler():
                hou.setUpdateMode(mode)


def run(panel, values, line: str) -> bool:
    """The yes: exactly the steps the question showed, or a new question."""
    from synapse.host.panel_workers import active_workers
    from synapse.panel import decision_action, prompt_drive, undo_request
    plan, hou = values["plan"], _hou()
    stop = _blocked(panel)
    if stop:
        prompt_drive.say(panel, stop + " Nothing was changed.")
        return True
    admission = active_workers.reserve()             # no other panel's task may add a step meanwhile
    if admission is None:
        prompt_drive.say(panel, "Another task is running. Wait for it to finish, or stop it. Nothing was changed.")
        return True
    try:
        with _no_cooking(hou):
            done = record.take_back_all(getattr(hou, "undos", None), plan)
    finally:
        active_workers.release_reservation(admission)
    if done.how == record.NEWER:
        prompt_drive.say(panel, "Something changed since that question, so nothing was undone.")
        return offer(panel, line, heard=True)
    left = list(dict.fromkeys(path for request in done.requests for path in _left(hou, request))) if done.how == record.TAKEN else []
    text = words(done, plan, left, panel, _unlike(hou) if done.how == record.TAKEN and plan.all and not left else None)
    if done.how == record.TAKEN and not plan.all and _more_settings(hou):
        # said and not asked: a second yes sent by mistake would answer it
        text += "\n\nSome of what SYNAPSE did before that can still go back. Type “undo the rest” to see them first."
    _tell_others(panel, done)
    stands = next(filter(None, (decision_action.still_stands(panel, request) for request in done.requests)), "")
    text += "\n\n" + stands if stands else ""
    panel._hide_turn_receipt()
    panel._chat.append_synapse_message(text, signed=undo_request.SIGNED)
    panel._spatial_remember(text, ask=line)
    return True


# -- what lies under the artist's own work: settings, one by one ----------------------------------------

def _unlike(hou):
    """What the records say about the scene after the undo, or None."""
    from synapse.panel.record_action import _value
    from synapse.touched import back
    try:
        count, items = back.unlike(hou)
        return count, [(i.path, i.label, _value(i.now), _value(i.then)) for i in items]
    except Exception:  # noqa: BLE001 -- then the reply says nothing about it
        logger.debug("the settings were not compared", exc_info=True)
        return None


def _more_settings(hou) -> bool:
    from synapse.touched import back
    try:
        got = back.plan(hou, None, back.OPENED)
        return bool(got.any or got.mine)
    except Exception:  # noqa: BLE001
        logger.debug("the records were not read", exc_info=True)
        return False


def _settings(panel, line: str, lead: str = "") -> bool:
    """Ask about the settings that SYNAPSE's records can still put back. False: there are none, and nothing was said."""
    from synapse.panel import prompt_drive, record_action
    from synapse.prompts.conversation import Question
    from synapse.touched import back
    try:
        said, values, rest = record_action.plan(Question(record_action.TAKE_BACK, {"window": back.OPENED}, line=line), _hou())
    except Exception:  # noqa: BLE001 -- the records are an offer more, and never stop the answer
        logger.warning("the records were not read", exc_info=True)
        return False
    if not said and not values.get("mine"):
        return False
    if lead:
        prompt_drive.say(panel, lead)
    if said:
        prompt_drive.ask(panel, Question(record_action.TAKE_BACK, values, line=line), said)
        return True
    if rest:
        prompt_drive.say(panel, rest)
    prompt_drive.ask(panel, record_action.conflicts(values["mine"], line, after_yes=False))
    return True


def put_one_back(panel, values, line: str) -> bool:
    """The yes to one setting that was changed after SYNAPSE. Then the ones that are left."""
    from synapse.panel import prompt_drive, record_action
    record.begin(record_action.NAMES[record_action.MINE], panel)
    prompt_drive.say(panel, record_action.put_mine_back(values, _hou()))
    ask_mine(panel, line, [row["item"] for n, row in enumerate(values["rows"]) if n != values["row"]] + list(values["rest"]))
    return True


def ask_mine(panel, line: str, among=None) -> None:
    """Ask about the changed settings as they are now, of ``among`` if given: they may have moved since the last list."""
    from synapse.panel import prompt_drive, record_action
    from synapse.touched import back
    only = None if among is None else {(i.path, i.setting) for i in among}
    if only == set():
        return
    left = [i for i in back.plan(_hou(), None, back.OPENED).mine if only is None or (i.path, i.setting) in only]
    if left:
        prompt_drive.ask(panel, record_action.conflicts(left, line))


def _tell_others(panel, done) -> None:
    """A chat that goes on as if its work were still there would mislead the artist and the model."""
    there: dict = {}
    for request in (*done.requests, *([done.part] if done.part else ())):
        if _elsewhere(panel, request):
            other = request.panel()
            there.setdefault(id(other), (other, []))[1].append(request)
    for other, requests in there.values():
        said = "Undone from another SYNAPSE panel: %s." % _names(requests)
        other._chat.append_system_message(said)
        other._spatial_remember(said, ask="Undo what you did for these requests.")


def read(line: str, waiting):
    """Only a plain yes is one."""
    from synapse.prompts import reply as R
    from synapse.prompts.world import World
    bare = re.sub(r"[\s.!]+$", "", " ".join((line or "").lower().split()))
    if re.fullmatch(r"(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|please do|confirm|y)(?:,? (?:please|pls|thanks|thank you|do it|go ahead|undo it|undo them|undo everything))*", bare):
        return R.Reply(R.CONFIRM)
    said = R._read(line, waiting, World(read=False), own=False)
    return said if said.kind == R.CANCEL else R.Reply(R.OTHER)
