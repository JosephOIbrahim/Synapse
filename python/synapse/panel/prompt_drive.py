"""A typed line, before any model sees it.

``early``  what must work while a task runs: stop, a window, sending less. Also keeps keys out.
``take``   everything else. True: handled. False: refused, the draft stays. None: the model's turn.

Reading and deciding is ``synapse.prompts``. This file only calls what the buttons call,
so a prompt and a button can't drift apart. No model takes part in anything here, and a
model can't answer a question that SYNAPSE asked.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import types
import uuid
from dataclasses import replace

from synapse.core import scene_tie
from synapse.panel import prompt_text as T
from synapse.prompts import commands, decisions, reader
from synapse.prompts.actions import ACTIONS
from synapse.prompts.conversation import DROPPED, RUN, SAY, SHOW, Conversation, Question, bare_answer
from synapse.prompts.kinds import LOOK, TIGHTEN
from synapse.prompts.world import World
from synapse.scene_recipes.names import NODE

logger = logging.getLogger(__name__)

IDLE = "Nothing is running."
NO_SELECTION = "Nothing is selected in Houdini, so no subnet was made. Select the nodes to put in it, then ask again."
NO_CLOTH_SELECTION = ("Nothing is selected in Houdini, so no cloth was made. Select the object or geometry node that should be the cloth, "
                      "then ask again. For a small test scene, say \u201cmake a cloth sim\u201d.")
CLOTH_GONE = "That cloth is no longer in the scene, so nothing was read."
NO_PYRO_SELECTION = {
    "smoke": ("Nothing is selected in Houdini, so no smoke was made. Select the object or geometry node that should give "
              "off smoke, then ask again. For a small test scene, say \u201cmake a smoke test\u201d."),
    "fire": ("Nothing is selected in Houdini, so nothing was set on fire. Select the object or geometry node that should "
             "burn, then ask again. For a small test scene, say \u201cmake a fire test\u201d.")}
PYRO_GONE = "That %s is no longer in the scene, so nothing was read or changed."
MOVED = "The scene file changed, so the last question was dropped. Nothing was changed."
NO_HDA = ("SYNAPSE's panel rules don't let a model create asset files, so it can't build the HDA for you. "
          "In Houdini, put the nodes in a subnetwork, then use Assets > New Digital Asset From Selection.")
_SLASH = re.compile(r"\s*/[a-z][a-z_-]*(?:\s|$)", re.I)


def enabled() -> bool:
    return os.environ.get("SYNAPSE_PROMPTS", "1").strip() != "0"


def _hou():
    try:
        import hou
        return hou
    except ImportError:
        return None


def _hip() -> str:
    hou = _hou()
    try:
        return hou.hipFile.path() if hou is not None else ""
    except Exception:  # noqa: BLE001
        logger.debug("scene path not read", exc_info=True)
        return ""


def talk(panel) -> Conversation:
    if getattr(panel, "_prompt_talk", None) is None:
        panel._prompt_talk, panel._prompt_hip = Conversation(), ""
    return panel._prompt_talk


UNASKED = " A question that was waiting for a yes was set aside."


def yes_waits(panel) -> bool:
    waiting = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    return waiting is not None and waiting.asks is None and waiting.consent


def start_over(panel) -> None:
    """A new conversation: no question or refusal of the one before is taken up in it.
    A held change stays on record, so its question waits again once that chat is restored."""
    panel._prompt_talk = panel._prompt_declined = panel._prompt_no_setup = panel._prompt_left = None
    panel._light_refused = None
    panel._order_used = panel._decision_hint = panel._decision_just_saved = panel._just_offered = None
    panel._exposure_deferred = False        # its "state the value" was about a request in that chat
    panel._dive_plan = None
    from synapse.sight import last
    last.remember(None)                     # it goes with the next request, and was measured for that chat
    if getattr(panel, "_prompt_render", None) is not None:
        panel._prompt_render.chat_changed()


def scene_opened(panel) -> None:
    """Another scene is open: what was asked, offered or changed in the one before is not about it. Two scenes
    that were never saved have the same path, so that alone doesn't tell them apart."""
    if getattr(panel, "_prompt_talk", None) is not None:
        panel._prompt_hip = None                # a question that waits is dropped with the next line, and says so
    panel._last_edits = []
    panel._offer_after = panel._prompt_left = None


def answer_on_its_way(panel):
    """Whether something that isn't a model request will still answer in this chat."""
    if getattr(panel, "_dive_job", None) is not None:       # a measurement reports when it ends
        return True
    return any(getattr(panel, name, False) for name in ("_spatial_running", "_recipe_running", "_report_running", "_dive_running"))


def say(panel, words: str) -> None:
    panel._chat.append_system_message(words)


def ask(panel, question: Question, plan: str = "") -> None:
    """Put one question on screen, bound to this scene file."""
    if question.action == "held_edit":
        question = _open(question)
    old = talk(panel).ask(question).dropped
    if old is not None and old.action == "held_edit":
        _settle(panel, old)
    elif old is not None and old.id != question.id and old.action != question.action and old.consent:
        _say_aside(panel, old)        # a read that ended can ask while another yes waits
    panel._prompt_hip = _hip()
    panel._prompt_times_asked = _times_asked(panel) + 1
    from synapse.panel import decision_action, dive_action, exposure_offer, record_action, restore, shot_action, undo_all
    words = decision_action.question(question) or restore.question(question) or undo_all.question(question) or record_action.question(question) or exposure_offer.question(question) or dive_action.question(question, plan) or shot_action.question(question, plan) or T.question(question, plan)
    from synapse.panel import dive_words
    panel._chat.append_synapse_message(words, signed=dive_words.SORTED if question.values.get("sorted") else T.SIGNED)
    panel._prompt_words = (question.id, words)
    if question.action == "held_edit":
        _remember(panel, question, plan)
    from synapse.panel import file_yes
    file_yes.shown(panel, question)


def hold(panel, call: dict) -> None:
    """A model's change that goes against a saved decision: ask the artist (decision_hold)."""
    from synapse.panel import decision_hold
    line = getattr(panel, "_last_request_text", "") or "the change"
    panel._prompt_declined = None
    question, plan = Question("held_edit", {**call, "line": line}, line=line), decision_hold.plan(call["found"])
    ask(panel, question, plan)
    asked_about(panel, call["found"])


def asked_about(panel, found: list) -> None:
    """The artist sees this question now. Ordered again after it, the change goes through."""
    from synapse.panel import decision_hold
    panel._notes_asked = {*getattr(panel, "_notes_asked", ()), *((_hip(), *key) for key in decision_hold.note_keys(found))}


def notes_asked(panel) -> frozenset:
    return frozenset(key[1:] for key in getattr(panel, "_notes_asked", ()) if key[0] == _hip())


# -- a held change, and a panel that is closed while it waits ------------------------------

#: Questions about held changes that this Houdini may still act on: ``{key: {"values", "hip",
#: "node"}}``, the node by its own id. An entry is used up by the first yes, whichever panel gets
#: it. Opening a panel drops every synapse.panel module (synapse_panel.pypanel), so this one is
#: kept outside them, and holds plain values: a class of a dropped module matches nothing later.
_waiting_candidate = types.ModuleType("_synapse_held_questions_v1")
_waiting_candidate.waiting = {}
_WAITING: dict = sys.modules.setdefault(_waiting_candidate.__name__, _waiting_candidate).waiting
del _waiting_candidate
ANSWERED = "That question was already answered, so nothing was changed now."
EXPIRED = ("That question has expired, so nothing was changed. Ask for the change again and SYNAPSE will "
           "ask you once more.")
ASKED_AGAIN = "That question was from before, so the yes was not used. Here it is again."


def _node_id(given: dict):
    from synapse.panel import decision_hold
    hou = _hou()
    try:
        return hou.node(decision_hold.node_of(given)).sessionId() if hou is not None else None
    except Exception:  # noqa: BLE001 -- gone, or no scene to ask
        logger.debug("held node not read", exc_info=True)
        return None


def _question(values: dict) -> Question:
    return Question("held_edit", dict(values), line=str(values.get("line") or ""))


def _open(question: Question) -> Question:
    """Give the question a key of its own, unless it is the one already waiting."""
    if question.values.get("key") in _WAITING:
        return question
    question = replace(question, values={**question.values, "key": uuid.uuid4().hex})
    _WAITING[question.values["key"]] = {
        "values": json.loads(json.dumps(dict(question.values), default=str)),
        "hip": _hip(), "node": _node_id(question.values.get("input") or {})}
    return question


def _remember(panel, question: Question, plan: str) -> None:
    """Store the question in the chat, so a reopened panel shows it and knows what it was about."""
    from synapse.panel.history_view import held_in
    keep, stored = getattr(panel, "_keep_panel_line", None), held_in(getattr(panel, "_messages", None))
    if not callable(keep) or stored and stored["values"].get("key") == question.values["key"]:
        return
    _forget(panel)
    held = json.loads(json.dumps({"values": dict(question.values), "hip": _hip()}, default=str))
    keep(T.question(question, plan), by="ask", held=held)


def _forget(panel) -> None:
    """Nothing waits on the stored question any more, also after a restart."""
    from synapse.panel.history_view import answer_held
    if not answer_held(getattr(panel, "_messages", None)):
        return
    try:
        from synapse.server import session_store
        session_store.save_conversation_pinned(panel._messages, getattr(panel, "_conversation_path", None))
    except Exception:  # noqa: BLE001 -- unsaved, it can only be asked again, never run
        logger.warning("an answered question was not saved as answered", exc_info=True)


def _settle(panel, question: Question) -> bool:
    """The question is answered or dropped. False when another panel did that first."""
    from synapse.panel.history_view import held_in
    key, stored = question.values.get("key"), held_in(getattr(panel, "_messages", None))
    if stored and stored["values"].get("key") == key:
        _forget(panel)
    return key is None or _WAITING.pop(key, None) is not None


def _reopened(panel, line: str) -> "str | Question | None":
    """The chat was opened again while a held change waited. In the same scene of the same
    Houdini the question simply waits on. After a restart, a yes only gets it asked again.
    Returns what to say, a question to show, or None."""
    from synapse.panel import decision_hold
    from synapse.panel.history_view import held_in
    from synapse.prompts import words
    held = held_in(getattr(panel, "_messages", None))
    if held is None:
        return None
    values, now = held["values"], _hip()
    waits = _WAITING.get(values.get("key"))
    panel._prompt_hip = now
    if waits is not None and waits["hip"] == now and waits["node"] == _node_id(waits["values"].get("input") or {}):
        talk(panel).waiting = _question(waits["values"])
        return None
    _WAITING.pop(values.get("key"), None)
    _forget(panel)
    if not isinstance(values.get("input"), dict) or not values.get("tool") or held.get("hip") != now:
        return EXPIRED if bare_answer(line) else None
    old = {k: v for k, v in values.items() if k != "key"}
    if _AFTER_ALL.fullmatch(line):
        found = decision_hold.conflicts(old["tool"], old["input"])
        return Question("held_edit", {**old, "found": found}, line=str(old.get("line") or "")) if found else EXPIRED
    if bare_answer(line):
        return DROPPED
    panel._prompt_declined = ({"line": "", **old}, _last_message(panel))      # the same request asks again
    return None


#: Said to a reply that refused the change. It only brings the question back.
_AFTER_ALL = re.compile(r"\W*(?:(?:yes|yeah|yep|yup|y|ok|okay|sure|please|then|just|now|actually|go|go ahead|do it|do that|confirm|proceed|anyway|"
                        r"override(?: it| that| the decision)?|(?:change|set) it)\W*)+", re.I)


_REFUSED = re.compile(r"\b(?:can't|cannot|can not|won't|unable|held|hold|not (?:made|changed|set|allowed)|conflicts?|goes against|blocked)\b")
_THE_DECISION = re.compile(r"\bdecisions?\b|\boverrid\w*")


def _about_the_refusal(reply: str, old: dict) -> bool:
    """The reply says this very change was refused for the decision, and does not end by asking something else."""
    from synapse.panel import decision_hold
    names = [decision_hold.node_of(old["input"]).rstrip("/").rsplit("/", 1)[-1], *(str(c.get("parm") or "") for c in old["found"])]
    # "cuspangle" is written "cusp angle". Short names such as "tx" only count as they are.
    ours = [r"[\s_]?".join(map(re.escape, n)) if len(n) > 3 else re.escape(n) for n in (n.lower() for n in names) if n]
    named = re.compile(r"(?<![\w])(?:%s)(?!\w)" % "|".join(ours)) if ours else None
    said = reply.lower().replace("\u2019", "'").strip(" *_)\"'\n")
    if named is None or not (named.search(said) and _REFUSED.search(said) and _THE_DECISION.search(said)):
        return False
    last = re.split(r"(?<=[.!?])\s+", said)[-1]
    return not last.endswith("?") or bool(named.search(last) or _THE_DECISION.search(last) or "anyway" in last)


def _held_again(panel, line: str) -> "Question | None":
    """The held change the artist said no to, when this line asks for it after all: the same
    request again, or a yes to a reply that refused it. The model tends to answer that one itself."""
    if not getattr(panel, "_prompt_declined", None):
        return None
    old, last = panel._prompt_declined
    from synapse.panel import decision_hold
    from synapse.prompts import words
    own = decision_hold.node_of(old["input"]).rstrip("/").rsplit("/", 1)[-1].lower()

    def low(text):
        return words.norm(text).lower().strip(" .!?")
    if low(line) == low(old["line"]) and _POINTS.search(low(line)) and (not own or own not in low(line)):
        return None                                     # "make this brighter" may mean another node by now
    if low(line) != low(old["line"]) and not _same_order(line, old):
        about = _about_the_refusal(_last_reply(panel), old)
        if not about and _last_message(panel) is not last:
            panel._prompt_declined = None               # the talk has moved on
        if not about or not _AFTER_ALL.fullmatch(line):
            return None
    found = decision_hold.conflicts(old["tool"], old["input"])
    if not found:                                       # the decision changed, so nothing stands against it
        panel._prompt_declined = None
        return None
    return Question("held_edit", {**old, "found": found}, line=old["line"])


_FILLER = frozenset("""a an the my our please pls just now again so and then still yes yeah ok okay well hey i said it to at be of light value setting""".split())
#: What these mean may have changed since: "make this brighter".
_POINTS = re.compile(r"\b(?:this|that|these|those|it|them|here|selected|selection|current)\b")


def _same_order(line: str, held: dict) -> bool:
    """The order that a held change came from, typed again: the same words, or fewer, with the same numbers."""
    from synapse.panel import decision_hold
    from synapse.prompts import words
    new, old = (words.norm(t).lower().strip(" .!") for t in (line, str(held.get("line") or "")))
    if not new or not old or new.endswith("?") and not old.endswith("?"):
        return False
    own = decision_hold.node_of(held.get("input") or {}).rstrip("/").rsplit("/", 1)[-1].lower()
    if _POINTS.search(old) and (not own or own not in new) or not _is_that_change(new, held):
        return False
    if new == old:
        return True
    split = re.compile(r"-?\d+(?:\.\d+)?|-?\.\d+|[^\W\d]+(?:'[^\W\d]+)?")
    number = re.compile(r"-?\.?\d")
    first, then = ([w for w in split.findall(t) if w not in _FILLER] for t in (old, new))
    figures = [sorted(float(w) for w in part if number.match(w)) for part in (first, then)]
    known = {w for c in held.get("found") or () for w in re.findall(r"[a-z]+", re.sub(r"^xn__inputs|_[a-z0-9]{3}$", "", str(c.get("parm") or "").lower()))}
    known |= set(first) | {own}
    return bool(figures[0]) and figures[0] == figures[1] and len(then) > 1 and all(w in known or number.match(w) for w in then)


def _is_that_change(line: str, held: dict) -> bool:
    """The held change does what the line says. "Set the key to 7" is no yes to a change of the fill, or to 2."""
    from synapse.memory.decision_links import same_value
    from synapse.panel import decision_hold, exposure_hold
    given = held.get("input") or {}
    if not exposure_hold.names_this(line, decision_hold.node_of(given), " ".join(str(c.get("decision") or "") for c in held.get("found") or ())):
        return False
    to = re.search(r"\bto (-?\d+(?:\.\d+)?|-?\.\d+)(?![\w.]*\d)", line)
    values = [e.get("value") for e in decision_hold.edits(held.get("tool") or "", given) if re.search("exposure|intensity", str(e.get("parm")))]
    return not to or not values or any(same_value(v, to.group(1)) for v in values)


def ordered_again(panel, line: str) -> bool:
    """A held change is on screen and its order is typed again. That is a yes: the artist has read what it
    goes against. The model isn't asked, because it tends to refuse this one by itself."""
    waiting = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    return enabled() and waiting is not None and waiting.action == "held_edit" and panel._prompt_hip == _hip() and _same_order(line, waiting.values)


def _heard(panel, line: str) -> None:
    dismiss = getattr(panel, "_dismiss_welcome", None)
    if dismiss is not None:
        dismiss()
    panel._chat.append_user_message(line)


# -- while a task may be running ------------------------------------------------------

def early(panel, line: str, running) -> "bool | None":
    """``running``: every panel's live tasks in this Houdini."""
    if commands.holds_secret(line):                 # also when prompts are switched off
        say(panel, commands.SECRET_SAYS)
        return False
    if not enabled():
        return None
    if commands.is_halt(line) or commands.is_cancel_cook(line):
        _heard(panel, line)
        (panel._on_emergency_halt if commands.is_halt(line) else panel._on_cancel_cook)()
        return True
    if not running or getattr(panel, "_worker", None) not in running:
        from synapse.panel import dive_action
        if commands.is_stop(line) and dive_action.stop(panel):
            _heard(panel, line)
            say(panel, dive_action.STOPPING)
            return True
    if not running:
        return None
    worker = getattr(panel, "_worker", None)
    if commands.is_stop(line):
        if worker is None or worker not in running:
            return None                             # another panel's task: the busy message says so
        panel._on_stop()
        return True
    reading = reader.read(line, World(read=False))
    if reading.route == reader.ACT and (reading.action in _WINDOWS or reader.risk(reading) == TIGHTEN):
        _heard(panel, line)
        return _run(panel, reading.action, dict(reading.values), line)
    return None


# -- when nothing is running ------------------------------------------------------------

#: "Let me know if you want it anyway" is a question too, whatever it ends in.
_OFFERS = re.compile(r"\b(?:let me know|say (?:yes|so|the word)|(?:type|reply|answer) yes|just (?:say|ask)|(?:do|did|would) you (?:want|like)|"
                     r"if you(?:'d| would)? (?:like|want|prefer)|shall i|should i|tell me (?:if|to|and|when))\b", re.I)


def _last_message(panel) -> "dict | None":
    return (getattr(panel, "_messages", None) or [None])[-1]


def _last_reply(panel) -> str:
    last = _last_message(panel) or {}
    content = last.get("content")
    if isinstance(content, list):
        from synapse.panel.history_view import ENDING_KEY  # a receipt is not the model's words
        content = " ".join(str(b.get("text", "")) for b in content
                           if isinstance(b, dict) and ENDING_KEY not in b)
    return str(content or "") if last.get("role") == "assistant" else ""


def _model_asked(panel) -> bool:
    text = _last_reply(panel).rstrip(" *_)\"'")
    return text.endswith("?") or bool(_OFFERS.search(text[-240:].replace("\u2019", "'")))


def model_asked(panel) -> bool:
    return _model_asked(panel)


def waits(panel) -> bool:
    """A question of SYNAPSE's own waits for a yes or no."""
    from synapse.panel.history_view import held_in
    return talk(panel).waiting is not None or held_in(getattr(panel, "_messages", None)) is not None


def put_away(panel) -> None:
    """Nothing waits any more: the artist went on to something else."""
    gone = talk(panel).drop()
    if gone is not None and gone.action == "held_edit":
        _settle(panel, gone)
    _forget(panel)


def _say_aside(panel, question: Question) -> None:
    if question.action in ("decision_replaces", "decision_setting"):
        from synapse.panel import decision_action
        if not decision_action.still_open(question):
            return                                  # one of the two was just taken back or replaced
    say(panel, T.set_aside(question))
    if question.action == "decision_setting" and decision_action.may_end(question):
        say(panel, T.NOT_SETTLED)                   # that question was to come after this one


def went_on(panel) -> None:
    """The panel dealt with a line that was no answer. The next yes must not reach the question before it."""
    waiting = talk(panel).waiting
    if waiting is None:
        return
    put_away(panel)
    from synapse.panel import file_yes
    file_yes.over(panel)
    if waiting.action == "held_edit":
        panel._prompt_declined = (dict(waiting.values), _last_message(panel))      # the same request asks again
    _say_aside(panel, waiting)


def _times_asked(panel) -> int:
    return getattr(panel, "_prompt_times_asked", 0)


def before_a_line(panel) -> tuple:
    """For :func:`after_a_line`: the question that waits, and how many were put on screen so far. One about a file
    ends here when anything has happened since it was shown, so the line can't be its yes (file_yes)."""
    from synapse.panel import file_yes
    waiting = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    if file_yes.guards(waiting) and not file_yes.still_on_screen(panel, waiting):
        went_on(panel)
        waiting = None
    return waiting, _times_asked(panel)


def after_a_line(panel, line: str, before: tuple, sent, to_model, busy: bool = False) -> None:
    """Whatever the panel made of ``line``, a refusal too, the question from before it is over, or a later yes would
    reach it from far down the chat. It stays when it was put on screen again under the answer, and when ``line`` is
    an answer to it that could not be used yet: a yes while a task runs, or a color it doesn't know. A no ends it.
    One about a file stays only for a plain yes that came while a task was running (``busy``)."""
    from synapse.panel import file_yes
    waiting, times = before
    now = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    if not file_yes.guards(now):
        file_yes.over(panel)
    if waiting is None or now is not waiting:
        return
    if file_yes.guards(waiting):
        if busy and not sent and not to_model and not getattr(panel, "_pending_context", None) and _is_a_yes(line, waiting):
            file_yes.yes_had_to_wait(panel, waiting)
        elif waiting.action not in file_yes.DECISIONS or _times_asked(panel) == times:
            went_on(panel)                  # a look at the saved decisions put that question on screen again
        return
    if _times_asked(panel) != times:
        return
    if not (to_model and sent) and (ordered_again(panel, line) or _is_an_answer(line, waiting)):
        return
    went_on(panel)


def _is_a_yes(line: str, waiting: Question) -> bool:
    from synapse.prompts import reply
    return reply.read(line, waiting, World(read=False)).kind == reply.CONFIRM


def _is_an_answer(line: str, waiting: Question) -> bool:
    from synapse.panel import shot_action
    from synapse.prompts import reply
    if waiting.asks and shot_action._picked(line, waiting.options):
        return True
    return reply.read(line, waiting, World(read=False)).kind not in (reply.OTHER, reply.CANCEL)


def ask_again(panel, question: Question) -> None:
    """The question that waits, on screen once more."""
    if panel._prompt_hip == _hip():             # of another scene, it is dropped with the next line
        _show(panel, question)


#: A held change waits on in the chat that these put away or bring back.
_CHATS = frozenset(("/new", "/new-conversation", "/clear", "/restore-session", "/restore_session"))


def went_on_by_command(panel, line: str) -> None:
    """A report or a window came between a question and its answer, and the question left the screen."""
    if _SLASH.match(line or "") and line.strip().lower() not in _CHATS:
        went_on(panel)


def _models(panel) -> dict:
    try:
        return {"%s, %s" % (label, provider) if label.lower() != provider.lower() else label: (pid, mid)
                for pid, provider, rows in panel._author_menu_items() for mid, label, _on in rows}
    except Exception:  # noqa: BLE001
        logger.debug("models not listed", exc_info=True)
        return {}


def _world(panel, line: str) -> World:
    from synapse.panel import prompt_world
    from synapse.scene_recipes import surface
    from synapse.panel import dive_action
    from synapse.prompts import cloth, fire, smoke, untested
    hou = _hou()
    world = prompt_world.gather(hou, line, stage=dive_action.may_read_stage(panel, line, hou), recipes=surface.enabled(), models=_models(panel))
    if untested.read(line) and not _model_is_here(panel):
        world = replace(world, local_model=False)
    if hou is None:
        return world
    if cloth.hears(line):
        world = replace(world, cloths=_cloths(hou, world))
    if fire.hears(line) or smoke.hears(line):       # each asks whether the other could be meant
        return replace(world, smokes=_smokes(hou, world), fires=_fires(hou, world))
    return world


def _model_is_here(panel) -> bool:
    """Whether the chosen chat model runs on this machine, by its address and name. Nothing is asked of it. Cloud
    models weren't measured on simulations, so a line stays theirs, also when this can't be told."""
    from synapse.panel.connections import ConnectionFacts, is_loopback, provider_spec
    try:
        spec = provider_spec(panel._make_provider())
        facts = getattr(panel, "_connection_facts", {}).get(spec) or ConnectionFacts(spec)
        return facts.location in ("Local", "Unverified") and is_loopback(spec.endpoint)
    except (AttributeError, TypeError, ValueError):
        logger.debug("the model's place isn't known", exc_info=True)
        return False


def _marked(hou, world: World, mark: str) -> list:
    """``(path, note)`` of the objects that carry the mark of a setup SYNAPSE built."""
    nodes = ((k.path, hou.node(k.path)) for k in world.things if k.kind == NODE and re.fullmatch(r"/obj/[^/]+", k.path))
    return [(path, node.userData(mark)) for path, node in nodes if node is not None and node.userData(mark)]


def _cloths(hou, world: World) -> tuple:
    from synapse.sims.cloth_guide import MARK
    return tuple(path for path, _note in _marked(hou, world, MARK))


def _smokes(hou, world: World, mark: str = "synapse_smoke") -> dict:
    from synapse.sims.pyro_guide import notes
    return {path: str(notes(note).get("source") or "") for path, note in _marked(hou, world, mark)}


def _fires(hou, world: World) -> dict:
    return _smokes(hou, world, "synapse_fire")


#: What makes something new, or starts work. Stopping, showing and Local only answer as ever.
_NEW_WORK = frozenset((*reader._BUILDS, "render", "cache_start"))


def _no_setup_for(panel, line: str, world: World) -> bool:
    """The line names a setup, but it corrects the last edit or states a decision. The model reads it."""
    if reader.orders_a_render(line):
        return False                                # "at most 20 gb" there limits that one render
    edited = getattr(panel, "_after_an_edit", False)
    if not decisions.no_new_setup(line, edited, unused=True):
        return False                                # whatever the reading leaves out
    got = reader.read(line, world)
    full = bool(got.values) and not got.asks
    return got.action in _NEW_WORK and decisions.no_new_setup(line, edited, full, bool(got.left), bool(got.values))


def _a_setup_was_not_asked_for(panel, line: str) -> bool:
    """"Purple bounce on that side, good or gross?" asks for an opinion. It opens no setup; the model answers."""
    from synapse.prompts import opinion
    if not opinion.asks(line) or opinion.both_ways(line):
        return False
    got = reader.read(line, _world(panel, line))
    return got.route != reader.PASS and ACTIONS[got.action].recipe


def take(panel, line: str) -> "bool | None":
    if not enabled() or _SLASH.match(line) or getattr(panel, "_pending_context", None):
        return None                                 # a slash command, or files meant for the model
    conversation = talk(panel)
    if conversation.waiting is not None and panel._prompt_hip != _hip():
        gone = conversation.drop()
        if gone.action == "held_edit":
            _settle(panel, gone)
        say(panel, MOVED)
    if panel._prompt_hip != _hip():
        panel._prompt_declined = None
    if conversation.waiting is None:
        left = _reopened(panel, line)
        if left is not None:
            panel._hide_turn_receipt()
            _heard(panel, line)
            if isinstance(left, str):
                say(panel, left)
                return True
            say(panel, ASKED_AGAIN)
            return _show(panel, left)
    waiting = conversation.waiting
    if waiting is None and commands.is_stop(line):
        return _stop_idle(panel, line)
    again = _held_again(panel, line) if waiting is None else None
    if again is not None:
        panel._hide_turn_receipt()
        _heard(panel, line)
        return _show(panel, again)
    if waiting is None and not reader.might(line) and not bare_answer(line):
        return None
    if waiting is None and not bare_answer(line):
        from synapse.panel import worked_on
        if worked_on.opens_a_second(panel, line):
            return None                             # "roughness 0.45", right after a material: no second one
    if waiting is None and _a_setup_was_not_asked_for(panel, line):
        return None
    from synapse.panel import dive_action
    answered = dive_action.answered(panel, line)
    if answered is None:
        from synapse.panel import shot_action
        answered = shot_action.answered(panel, line)
    if answered is not None:
        return answered
    declined, panel._prompt_no_setup = getattr(panel, "_prompt_no_setup", None), None
    if waiting is None and declined == (line.strip().lower(), _hip()):
        return None                                 # said no to that card, and typed it again: the model's
    world = _world(panel, line)
    if waiting is None and _no_setup_for(panel, line, world):
        return None
    step = conversation.confirm(waiting.id) if ordered_again(panel, line) else conversation.take(line, world, model_asked=_model_asked(panel))
    if step.dropped is not None and step.dropped.action == "held_edit":
        _settle(panel, step.dropped)
        panel._prompt_declined = (dict(step.dropped.values), _last_message(panel))
    if step.kind not in (RUN, SHOW, SAY):
        if step.dropped is not None:
            _say_aside(panel, step.dropped)
            _pass_on(panel, step.dropped, line)
        return None
    panel._hide_turn_receipt()                      # it speaks for the turn before this line
    _heard(panel, line)
    if step.kind == SAY:
        no = step.dropped
        if no is not None and no.action == "decision_save" and step.text == DROPPED:
            from synapse.panel import decision_action
            return decision_action.not_saved(panel, no.line)
        if no is not None and no.action == "decisions_along" and step.text == DROPPED:
            from synapse.panel import decision_action
            return decision_action.dropped_here(panel, no.values["ids"])
        if no is not None and no.action == "decisions_merged" and step.text == DROPPED:
            say(panel, "Nothing was taken over. The other scene keeps its decisions.")
            return True
        if no is not None and step.text == DROPPED and ACTIONS[no.action].recipe:
            panel._prompt_no_setup = (no.line.strip().lower(), _hip())
        if no is not None and no.action == "render_start" and step.text == DROPPED:
            _render(panel).said_no(no.values)
        say(panel, step.text)
        return True
    prepared = _prepared_render(panel, step.question) if step.kind == SHOW else None
    if prepared is not None:                        # takes the place of a question that was never on screen
        conversation.waiting = prepared
        step = replace(step, question=prepared)
    if step.dropped is not None and step.dropped.action != (step.action or step.question.action):
        _say_aside(panel, step.dropped)
    if step.kind == SHOW:
        return _show(panel, step.question)
    panel._prompt_asked = step.confirmed.line if step.confirmed is not None else ""     # the line may be only a yes
    try:
        done = _run(panel, step.action, dict(step.values), line)
    finally:
        panel._prompt_asked = ""
    from synapse.panel import file_yes
    if step.question is not None and talk(panel) is conversation and conversation.waiting is step.question \
            and not file_yes.guards(step.question) \
            and not (step.question.action == "take_back" and step.question.asks):    # it lists nothing yet, and a name still answers it
        _show(panel, step.question)                 # a look answered; the same question still waits in this chat
    return done


def _pass_on(panel, gone: Question, line: str) -> None:
    """``line`` goes to the model and ended this question: the model gets the request and the question too."""
    if gone.action == "local_only":
        return                                  # no model has a say in it
    number, words = getattr(panel, "_prompt_words", None) or (None, "")
    panel._prompt_left = (gone.line, line, gone.action, words if number == gone.id else "", gone.asks, gone.asks is None and gone.consent)
    from synapse.panel import exposure_offer
    if gone.action == exposure_offer.ACTION and exposure_offer.by_its_look(line, gone):
        panel._offer_after = replace(gone, values={**gone.values, "after": False})        # it comes again under the answer


def answered_request(panel, line: str) -> str:
    """The request ``line`` answers, whose limits on a light's Exposure go on: "a bit less", then "the one
    behind her", states no value. A line with a value of its own stands by itself."""
    from synapse.panel import exposure_hold
    request, _line, *more = getattr(panel, "_prompt_left", None) or ("", "")
    own = more and more[0] == "light_exposure" and exposure_hold._stated_value(exposure_hold._text(line))
    return "" if own else request


#: For the model, after a question that only a yes answers.
NO_YES = ("The artist did not say yes to that, so do not do that request, also not in part. If the line below asks about it, answer that. "
          "If it is about something else, leave that request")
#: As much of a question as the model needs. A long list ends in "...".
_QUESTION_LENGTH = 700


def left_waiting(panel, line: str) -> str:
    """For the model, when ``line`` came instead of an answer SYNAPSE could read: the request the question
    was for, and the question. The answer alone ("the one behind her") says nothing about what it answers."""
    from synapse.panel import exposure_offer
    left = getattr(panel, "_prompt_left", None) or ("", "")
    request, answer = left[:2]
    action, asked, slot, consent = left[2:] if len(left) > 2 else ("", "", None, False)
    request = re.sub(r"[\[\]\s\"]+", " ", request).strip()
    asked = re.sub(r"\s*\n+\s*", " / ", asked.replace("[", "(").replace("]", ")").replace("\"", "'")).strip()
    if len(asked) > _QUESTION_LENGTH:
        asked = asked[:_QUESTION_LENGTH].rstrip() + "..."
    if answer != line or not (request or asked) or request.lower() == line.strip().lower():
        return ""
    if request and slot is None and (not action or ACTIONS[action].recipe):
        return ("the artist asked \"%s\" just before. SYNAPSE offered a ready-made setup for it and asked yes or no%s. "
                "The line below came instead, so nothing was built. If it adds to that request, do both together, "
                "with every new node wired in; if it is about something else, leave that request" % (request, ": \"%s\"" % asked if asked else ""))
    said = "the artist asked \"%s\" just before. " % request if request else ""
    said += "SYNAPSE %s, and did nothing yet. The line below came next. " % ("asked: \"%s\"" % asked if asked else "asked a question back")
    if action == exposure_offer.ACTION:
        return said + (exposure_offer.WHICH if getattr(panel, "_offer_after", None) is not None else exposure_offer.NOT_SET)
    if consent:
        return said + NO_YES
    return said + ("If it answers that question, do the request with that answer%s. If it is about something else, leave that request"
                   % (", with every new node wired in" if ACTIONS[action].recipe else ""))


def about_undo(panel, line: str) -> bool:
    """Answer a question about undo from what is true of every SYNAPSE edit. A question that
    waited for a yes ends with it. False: the line asks something else, or needs the scene."""
    from synapse.core import manual_history
    if not enabled() or not manual_history.answers(line):
        return False
    panel._hide_turn_receipt()
    _heard(panel, line)
    panel._chat.append_synapse_message(manual_history.ANSWER, signed=T.SIGNED)
    return True


def _stop_idle(panel, line: str) -> bool:
    panel._hide_turn_receipt()
    _heard(panel, line)
    world = _world(panel, line)
    if world.running:
        one = len(world.running) == 1
        ask(panel, Question("cache_stop", {"node": world.running[0]} if one else {},
                            None if one else "node", () if one else world.running))
    else:
        say(panel, IDLE)
    return True


OTHER_RENDER = ("Another render is selected now, so that question is gone and nothing was started. "
                "Ask for the render again.")


def _prepared_render(panel, q: Question) -> "Question | None":
    """"Start the render" means the prepared one, where there is one. That is a copy of the scene from then, so
    only its own name offers it."""
    if q.action != "render" or q.values or not re.search(r"\bstart the render\b", q.line, re.I):
        return None
    ready = _render(panel).ready_question()
    return None if ready is None else ready[0]


def _show(panel, q: Question) -> bool:
    """Show a question. Some know their own plan, and some turn out not to need asking."""
    plan = ""
    if q.action.startswith("dive_"):
        from synapse.panel import dive_action
        return dive_action.show(panel, q)
    if q.action.startswith("shot_"):
        from synapse.panel import shot_action
        return shot_action.show(panel, q)
    if q.asks is None and q.action == "cache_start":
        from synapse.sims import cache_control
        reply = cache_control.run_automatic(q.values["node"])
        _started(reply, q.values["node"])
        if reply["state"] != "needs_yes":           # set to automatic, already running, or refused
            talk(panel).drop()
            say(panel, reply["says"])
            return True
        plan = reply["says"]
    elif q.action == "local_only":
        is_on, can_change, why = panel._local_only_state()
        if not can_change or is_on == q.values["on"]:
            talk(panel).drop()
            say(panel, why if not can_change else "Local only is already %s." % ("on" if is_on else "off"))
            return True
        plan = T.local_only(q.values["on"])
    elif q.action == "build_hda":
        from synapse.panel.worker_policy import is_tool_advertised_for_worker
        if not is_tool_advertised_for_worker("houdini_hda_package"):
            talk(panel).drop()
            say(panel, NO_HDA)
            return True
    elif q.asks is None and q.action == "cache_mode":
        where = q.values.get("node") or "every File Cache node in the scene"
        plan = "Set %s to %s?" % (where, "automatic. SYNAPSE can then start it without asking"
                                  if q.values["mode"] == "auto" else "manual. SYNAPSE then asks before each cache")
    elif q.action in ("network_save", "network_insert"):
        from synapse.panel import prompt_saved
        plan, refused = prompt_saved.plan(panel, q)
        if refused:
            talk(panel).drop()
            say(panel, refused)
            return True
    elif q.asks is None and q.action in ("take_back", "records_strip", "usd_history", "own_layer"):
        from synapse.panel import record_action
        plan, values, nothing = record_action.plan(q, _hou())
        if nothing:
            talk(panel).drop()
            say(panel, nothing)
            return True
        q = replace(q, values=values)
    elif q.asks is None and q.action == "scene_save":
        from synapse.panel import scene_save
        plan, values, nothing = scene_save.plan(q.values, _hou())
        if nothing == scene_save.NEEDS_NAME:
            q = replace(q, values={"how": "as"}, asks="name")
        elif nothing:
            talk(panel).drop()
            say(panel, nothing)
            return True
        else:
            q = replace(q, values=values)
    elif q.action == "held_edit":
        from synapse.panel import decision_hold
        plan = decision_hold.plan(q.values["found"])
    elif q.action == "decision_save":
        from synapse.panel import decision_action
        plan = decision_action.QUESTION % decision_action.spoken(q.line)
    elif q.action == "decision_apply":
        from synapse.panel import decision_used
        if decision_used.moved_since(q.values):         # it names values that aren't there any more
            talk(panel).drop()
            say(panel, "The scene changed since I asked about the decided value, so that question is closed.")
            return True
        plan = decision_used.words(q.values["sets"])
    elif q.action == "decisions_along":
        from synapse.panel import decision_action
        plan = decision_action.along(q.values)
        if not plan:
            talk(panel).drop()
            return True
    elif q.action == "decisions_merged":
        from synapse.panel import decision_action
        plan = decision_action.merged(q.values)
    elif q.action == "render":
        plan = _render(panel).plan(q.values)
    elif q.action == "render_start":
        ready = _render(panel).ready_question(q.values)
        if ready is None:                           # the text would be another render's than a yes starts
            talk(panel).drop()
            say(panel, OTHER_RENDER)
            return True
        plan = ready[1]
    ask(panel, q, plan)
    return True


# -- doing it ----------------------------------------------------------------------------

def _overlay_clear(panel):
    from synapse.identify import overlay
    overlay.clear()


def _policy(**changes):
    def change(panel):
        controller = getattr(panel, "_notification_controller", None)
        if controller is None:
            return "Local updates are unavailable in this host."
        if not controller.change_policy(changes):
            return "That could not be saved. Your previous alert settings are still active."
        return "Updates are quiet now." if changes["quiet"] else "Updates can alert you again."
    return change


def _journal(method: str, words: str):
    def change(panel):
        controller = getattr(panel, "_notification_controller", None)
        if controller is None:
            return "Local updates are unavailable in this host."
        getattr(controller.journal, method)()
        controller.refresh()
        return words
    return change


def _watch(panel):
    controller = getattr(panel, "_notification_controller", None)
    if controller is None:
        return "Local updates are unavailable in this host."
    try:
        got = controller.watch_selected()
    except Exception:  # noqa: BLE001 -- the Updates window words it the same way
        logger.warning("selection not watched", exc_info=True)
        got = {}
    lines = ["Watching %s." % item["path"] for item in got.get("watched", ())]
    lines += ["%s: %s" % (item.get("path", "Selection"), item["reason"]) for item in got.get("unavailable", ())]
    return "\n".join(lines) or "Select a render or cache output, or a TOP network, first."


def _unwatch(panel):
    controller = getattr(panel, "_notification_controller", None)
    if controller is not None:
        controller.stop_watching()
    return "Stopped watching. Running jobs continue."


def _organize(on: bool):
    def change(panel):
        panel._set_organise_builds(on)
        return ("Nodes are organized after each build from now on. That adds an undo step "
                "only when it draws or changes a box or a note."
                if on else "Nodes stay where they are built from now on.")
    return change


def _scale(larger: bool):
    def change(panel):
        from synapse.panel.designsystem import tokens as t
        now = getattr(panel, "_font_scale", t.FONT_SCALE_DEFAULT)
        panel._set_scale(max(now, t.next_font_scale(now, panel._chrome_scale)) if larger else panel._chrome_scale)
        return "Text size changed." if panel._font_scale != now else "The text is already that size."
    return change


def _flow(way: str = "", compact: bool = False):
    """The Flow button's own layout. It speaks only when it stops, so the typed line gets the rest here."""
    def change(panel):
        from synapse.core.layout_direction import current_direction
        from synapse.panel.flow_button import WAYS
        got = panel._flow.choose(way) if way else panel._flow.compact() if compact else panel._flow.click()
        if got is None:
            return None                             # Flow said why
        moved = len(got["moved"])
        laid = WAYS[current_direction()]
        kept = " From now on Flow lays out %s." % laid if way else ""
        smooth = " This network's wires are now smooth." if got.get("smoothed") else ""
        if not moved:
            return ("Nothing moved: these nodes are already in place. Flow arranges the selected nodes or, "
                    "with none selected, only the nodes SYNAPSE made." + smooth + kept)
        return "Laid out %s%s: %d node%s moved, as one undo step.%s%s" % (
            laid, ", closer together" if compact else "", moved, "" if moved == 1 else "s", smooth, kept)
    return change


def _wires(smooth: bool):
    """Flow's Smooth wires choice. It speaks only when it stops."""
    def change(panel):
        got = panel._flow.wires(smooth)
        if got is None:
            return None                             # Flow said why
        style = "smooth" if smooth else "straight"
        return "The wires in %s are %s %s. From now on Flow %s." % (
            got["network"], "now" if got["status"] == "updated" else "already", style,
            "draws smooth wires" if smooth else "leaves wires as they are")
    return change


def _worldlabs(panel):
    from synapse.panel.worldlabs_dialog import open_worldlabs
    open_worldlabs(panel)


def _seen_last(panel):
    from synapse.panel import look
    return look.last()


def _coming_along(panel):
    """The answer is read off the Qt thread and said when it is ready."""
    from synapse.panel import look, recipe_action
    from synapse.panel.synapse_panel import _identify_run_on_main_default, _spatial_launch_default
    if getattr(panel, "_spatial_running", False) or getattr(panel, "_recipe_running", False):
        return recipe_action.BUSY
    on_main = scene_tie.delivering(getattr(panel, "_spatial_run_on_main", None) or _identify_run_on_main_default)

    panel._spatial_running = True                   # the one flag every panel action checks

    def done(words):
        panel._spatial_running = False
        # Headings and bullets, which a system line shows as raw marks in one paragraph.
        panel._chat.append_synapse_message(words, signed=T.SIGNED)

    def work():
        try:
            words = look.coming_along()
            on_main(lambda: done(words))
        except Exception:  # noqa: BLE001 -- the Qt thread never got it
            panel._spatial_running = False
            logger.exception("the network's progress could not be shown")
    try:
        (getattr(panel, "_spatial_launch", None) or _spatial_launch_default)(scene_tie.follow(work, scene_tie.Tie()))
    except Exception:
        panel._spatial_running = False
        raise


def _groom_check(panel):
    from synapse.groom import selected
    _read_selected(panel, "groom", selected.check_selected)


def _model_check(panel):
    from synapse.model import selected
    _read_selected(panel, "model", selected.check_selected)


def _read_selected(panel, what, read):
    """Run ``read(hou)`` on the selection, on Houdini's main thread, and say its words. It changes nothing."""
    from synapse.panel import recipe_action
    from synapse.panel.synapse_panel import _identify_run_on_main_default, _spatial_launch_default
    if getattr(panel, "_spatial_running", False) or getattr(panel, "_recipe_running", False):
        return recipe_action.BUSY
    on_main = scene_tie.delivering(getattr(panel, "_spatial_run_on_main", None) or _identify_run_on_main_default)
    panel._spatial_running = True                   # the one flag every panel action checks

    def done(words):
        panel._spatial_running = False
        panel._chat.append_synapse_message(words, signed=T.SIGNED)

    def work():
        try:
            try:
                import hou
                from synapse.server.main_thread import run_on_main
                words = run_on_main(lambda: read(hou), timeout=60.0, label=what + "_check")
            except Exception as exc:  # noqa: BLE001 -- shown in the chat
                logger.exception("the %s check did not report back", what)
                words = "The %s was not checked. %s Nothing in the scene was changed." % (
                    what, "Houdini did not answer in time." if _timed_out(exc) else
                    "%s: %s." % (type(exc).__name__, exc))
            on_main(lambda: done(words))
        except Exception:  # noqa: BLE001 -- the Qt thread never got it
            panel._spatial_running = False
            logger.exception("the %s check could not be shown", what)
    try:
        (getattr(panel, "_spatial_launch", None) or _spatial_launch_default)(scene_tie.follow(work, scene_tie.Tie()))
    except Exception:
        panel._spatial_running = False
        raise


def _sight_shown(panel):
    """The footer's Sight button follows the typed switch."""
    refresh = getattr(panel, "_refresh_sight", None)
    if refresh is not None:
        refresh()


def _sight(change: str):
    def ask_sight(panel):
        from synapse.sight import settings
        says = getattr(settings, change)()["says"]
        _sight_shown(panel)
        return says
    return ask_sight


def _setups(panel):
    from synapse.scene_recipes import surface
    if not surface.enabled():
        return "The setup list is switched off in this install."
    panel._open_recipes()


#: Windows and lists. Safe to open while a task runs.
_WINDOWS = {
    "open_render_workspace": lambda p: p._open_render_workspace(),
    "open_saved_networks": lambda p: p._open_saved_recipes(),
    "open_updates": lambda p: p._open_notifications(),
    "open_commands": lambda p: p._open_palette(),
    "run_doctor": lambda p: p._open_doctor(),
    "open_model_picker": lambda p: p._open_author_menu(),
    "open_connect_models": lambda p: p._open_connections(),
    "see_connection_details": lambda p: p._open_connection_details(),
    "open_help": lambda p: p._on_help(),
    "open_worldlabs": _worldlabs,
    "text_larger": _scale(True),
    "text_default": _scale(False),
    "copy_conversation": lambda p: p._copy_conversation(),
    "clear_bubbles": _overlay_clear,
    "mark_updates_read": _journal("mark_read", "Every update is marked as read."),
    "sight_off": _sight("turn_off"),
    "sight_status": _sight("status"),
    "sight_last": _seen_last,
    "alerts_quiet": _policy(quiet=True),
    "alerts_normal": _policy(quiet=False),
}
def _hda_form(panel):
    """The Build HDA form, only where the model may use the tool it asks for."""
    from synapse.panel.worker_policy import is_tool_advertised_for_worker
    if not is_tool_advertised_for_worker("houdini_hda_package"):
        return NO_HDA
    panel._set_direct_view("hda")


#: The rest, each the function its button calls. A returned text is shown.
_DO = {
    **_WINDOWS,
    "network_progress": _coming_along,
    "groom_check": _groom_check,
    "model_check": _model_check,
    "open_setup_list": _setups,
    "open_hda_form": _hda_form,
    "open_selected_network": lambda p: p._open_selection_inspector(),
    "open_lookdev_suggestion": lambda p: p._open_lookdev_suggestion(),
    "restore_session": lambda p: p._restore_previous_session(),
    "new_conversation": lambda p: p._new_conversation(),
    "identify_selected": lambda p: p._run_identify("toggle"),
    "connect_bridge": lambda p: p._on_connect(),
    "clear_updates": _journal("clear_finished", "Finished updates are cleared."),
    "revoke_models": lambda p: p._revoke_session_approvals(),
    "organize_on": _organize(True),
    "organize_off": _organize(False),
    "flow": _flow(),
    "flow_across": _flow("horizontal"),
    "flow_down": _flow("vertical"),
    "flow_compact": _flow(compact=True),
    "wires_smooth": _wires(True),
    "wires_straight": _wires(False),
    "watch_selected": _watch,
    "stop_watching": _unwatch,
}


def _run(panel, action: str, values: dict, line: str) -> bool:
    try:
        return _start(panel, action, values, line)
    except Exception as exc:  # noqa: BLE001 -- shown in the chat, never swallowed
        logger.exception("prompt action %s failed", action)
        say(panel, "%s did not finish: %s: %s" % (ACTIONS[action].title, type(exc).__name__, exc))
        return True


def _start(panel, action: str, values: dict, line: str) -> bool:
    if ACTIONS[action].recipe:
        return _build(panel, action, values)
    if action in _DO:
        words = _DO[action](panel)
        if isinstance(words, str):
            say(panel, words)
        elif action in _WINDOWS and action.startswith(("open", "see", "run")):
            say(panel, "Opened %s." % ACTIONS[action].title)
        return True
    if action == "scene_report":
        return bool(panel._run_report())
    if action == "spatial_read":
        return bool(panel._run_spatial())
    if action == "local_only":
        is_on, can_change, why = panel._local_only_state()
        if not can_change or is_on == values["on"]:
            say(panel, why if not can_change else "Local only is already %s." % ("on" if is_on else "off"))
        else:
            panel._set_local_only(values["on"])
        return True
    if action == "pick_model":
        pid, mid = _models(panel)[values["model"]]
        panel._pick_engine_model(pid, mid)
        return True
    if action == "repair_shader":
        return repair(panel, values["node"], line)
    if action.startswith("dive_"):
        from synapse.panel import dive_action
        return dive_action.run(panel, action, values, line)
    if action.startswith("shot_"):
        from synapse.panel import shot_action
        return shot_action.run(panel, action, values, line)
    if action.startswith("cache"):
        return _cache(panel, action, values, line)
    if action == "restore_approved":
        from synapse.panel import restore
        return restore.run(panel, values, line)
    if action == "undo_all":
        from synapse.panel import undo_all
        return undo_all.run(panel, values, line)
    if action == "light_exposure":
        from synapse.panel import exposure_offer
        return exposure_offer.run(panel, values, line)
    if action == "held_edit":
        return held(panel, values)
    if action == "decision_apply":
        from synapse.panel import decision_used
        return decision_used.apply(panel, values)
    if action == "decision_save":
        from synapse.panel import decision_action
        return decision_action.save(panel, values["line"], heard=True)
    if action == "decision_replaces":
        from synapse.panel import decision_action
        return decision_action.settle(panel, line, values, [r["id"] for r in values["rows"]])
    if action == "decision_setting":
        from synapse.panel import decision_action
        return decision_action.set_setting(panel, values, next((r for r in values["rows"] if r["name"] == values.get("which")), None))
    if action == "decisions_along":
        say(panel, "They stay, and they are this scene's own now.")
        return True
    if action == "decisions_merged":
        from synapse.panel import decision_action
        return decision_action.taken_in(panel, values["records"])
    if action == "subnet":
        return subnet(panel, values, line)
    if action == "sim_setup":
        return simulation(panel, values["which"], line)
    if action == "fur_setup":
        return fur(panel, line)
    if action == "sim_untested":
        from synapse.prompts import untested
        panel._prompt_no_setup = (line.strip().lower(), _hip())     # typed again, it is the model's
        panel._chat.append_synapse_message(untested.words(values["name"]), signed=T.SIGNED)
        return True
    if action == "cloth_make":
        return cloth_make(panel, values, line)
    if action in ("cloth_check", "cloth_explain"):
        return cloth_read(panel, action, values, line)
    if action.startswith(("smoke_", "fire_")):
        return burns_or_smokes(panel, action, values, line)
    if action in ("vessel", "cut_and_bevel"):
        return modeling(panel, action, values, line)
    if action == "sight_on":
        return _sight_on(panel, values.get("python", ""))
    if action == "scene_save":
        from synapse.panel import scene_save
        if "target" not in values:                  # "save the scene": the order is the yes for the open file, and for no other
            _says, kept, nothing = scene_save.plan(values, _hou())
            if nothing or not kept["itself"]:
                return _show(panel, Question(action, {**values, "sure": False}, line=line))
            values = kept
        say(panel, scene_save.do(values, _hou()))
        return True
    if action.startswith("network"):
        from synapse.panel import prompt_saved
        if action != "network_insert":
            say(panel, prompt_saved.do(panel, action, values))
            return True
        return _at_once(panel, line, lambda: prompt_saved.do(panel, action, values))
    if action == "take_back_mine":
        from synapse.panel import undo_all
        return undo_all.put_one_back(panel, values, line)
    if action in ("take_back", "records_strip") or action.startswith(("usd_history", "own_layer")):
        from synapse.panel import record_action
        from synapse.core import undo_record
        undo_record.begin(record_action.NAMES[action], panel)       # the line is only the yes
        then = record_action.edited(values, _hou()) if action == "records_strip" else {}
        say(panel, record_action.do(action, values, _hou()))
        if action == "take_back" and values["plan"].mine:
            from synapse.panel import undo_all
            undo_all.ask_mine(panel, line)
        if then:                                    # notes the artist changed need a yes of their own
            _show(panel, Question(action, then, line=line))
        return True
    if action == "build_hda":
        from synapse.panel.worker_policy import is_tool_advertised_for_worker
        if not is_tool_advertised_for_worker("houdini_hda_package"):
            say(panel, NO_HDA)
            return True
        return bool(panel._send("Build an HDA%s: %s. Use the houdini_hda_package tool, then show me the node path and "
                                "the promoted parameters." % (" named " + values["name"] if values.get("name") else "",
                                                              values.get("description") or line), to_model=True))
    render = _render(panel)
    return {"render": render.prepare, "render_start": render.start,
            "render_cancel": render.cancel, "render_status": render.status}[action](values)


def _sight_on(panel, python: str) -> bool:
    """Off the Qt thread: a Python that was not checked before is started once first."""
    from synapse.panel.synapse_panel import _identify_run_on_main_default, _spatial_launch_default
    from synapse.sight import settings
    on_main = scene_tie.delivering(getattr(panel, "_spatial_run_on_main", None) or _identify_run_on_main_default)

    def work():
        try:
            says = settings.turn_on(python)["says"]
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("the picture check could not be turned on")
            says = "The picture check was not turned on. %s: %s" % (type(exc).__name__, exc)
        on_main(lambda: (say(panel, says), _sight_shown(panel)))
    if python:
        say(panel, "Checking that Python.")
    (getattr(panel, "_spatial_launch", None) or _spatial_launch_default)(work)
    return True


def _build(panel, recipe_id: str, values: dict) -> bool:
    from synapse.panel import recipe_action
    from synapse.panel.recipe_picker import PARENT
    from synapse.scene_recipes.contract import Refusal
    given = recipe_action.typed(recipe_id, {k: list(v) if isinstance(v, tuple) else v for k, v in values.items()})
    if isinstance(given, Refusal):
        say(panel, " ".join(part for part in ("Not built.", given.why, given.next_step) if part))
        return True
    return bool(panel._run_recipe(recipe_id, given, PARENT, prompted=True))


#: Said when the scene was not read whole, so another cache may be there.
PARTLY = "SYNAPSE did not read the whole scene, so there may be other File Cache nodes."


#: "cache the sim" where nothing is there to cache.
NO_CACHE = ("There is no File Cache node in this scene yet, and SYNAPSE found no simulation node it could add one after. "
            "Add a File Cache after the node you want on disk, then say \u201ccache the sim\u201d. Nothing was written.")


def _started(reply: dict, node: str) -> None:
    """A cache the artist started here sets the version and adds a TOP network. The model's own
    start goes through the command handler, which counts it."""
    if reply.get("state") == "running":
        from synapse.touched import capture
        capture.step("sim_cache", [node], _hou())


def _begin(panel, line: str) -> None:
    """A new request for "undo that", under the words that asked for it. Only while the shared slot is held."""
    from synapse.core import undo_record
    undo_record.begin(getattr(panel, "_prompt_asked", "") or line, panel)


def _at_once(panel, line: str, edit) -> bool:
    """An edit the panel makes here and now, as a request of its own. ``edit`` returns what to say."""
    from synapse.core import undo_record
    from synapse.host.panel_workers import active_workers
    from synapse.panel import recipe_action
    admission = active_workers.reserve()
    if admission is None:
        say(panel, recipe_action.BUSY)
        return False
    try:
        _begin(panel, line)
        with undo_record.panel_call():
            says = edit()
    finally:
        active_workers.release_reservation(admission)
    say(panel, says)
    return True


def _cache(panel, action: str, values: dict, line: str) -> bool:
    from synapse.sims import cache_control
    node = values.get("node")
    if action == "cache_none":
        say(panel, NO_CACHE)
        return True
    if action == "cache_add":
        import hou
        from synapse.sims import first_cache
        return _at_once(panel, line, lambda: first_cache.words(first_cache.add(node, hou)))
    if action == "cache_status":
        say(panel, cache_control.status(node)["says"])
    elif action == "cache_check":
        says = cache_control.check_each(values["nodes"])["says"]
        say(panel, says + "\n" + PARTLY if values.get("partly") else says)
    elif action == "cache_stop":
        say(panel, cache_control.stop(node)["says"])
    elif action == "cache_start":
        reply = cache_control.start(node, confirmed=True)
        _started(reply, node)
        if reply["state"] == "needs_yes":           # what it would write changed since the question
            ask(panel, Question("cache_start", {"node": node}), reply["says"])
        else:
            say(panel, reply["says"])
    else:
        nodes = (node,) if node else _world(panel, "").caches
        mode = "auto" if values["mode"] == "auto" else "manual"
        return _at_once(panel, line, lambda: "\n".join(cache_control.set_mode(path, mode)["says"] for path in nodes)
                        or "There is no File Cache node in this scene.")
    return True


def _render(panel):
    if getattr(panel, "_prompt_render", None) is None:
        from synapse.panel.prompt_render import PromptedRender
        panel._prompt_render = PromptedRender(panel)
    return panel._prompt_render


# -- the shader repair ---------------------------------------------------------------------

#: What a typed edit says when Houdini did not answer in time.
LOST = ("SYNAPSE lost track of this: Houdini did not answer in time, so it may still finish. "
        "A Houdini message may be waiting for an answer. Check the network before asking again.")
TOO_BUSY = ("Houdini was busy, so nothing was changed. It may be cooking, or a Houdini "
            "message may be waiting for an answer. Ask again when it is free.")
#: Times the finished edit's reply is offered to a busy Qt thread, 10 s each.
_DELIVERIES = 30


def _timed_out(exc) -> "str | None":
    """``LOST`` or ``TOO_BUSY`` for a main-thread timeout, else None."""
    from synapse.server.main_thread import MainThreadTimeout
    if not isinstance(exc, MainThreadTimeout):
        return None
    return TOO_BUSY if exc.started is False else LOST


def _call_tool(name: str, given: dict):
    from synapse.panel.tool_executor import ToolExecutor, ToolRequest
    request = ToolRequest(tool_use_id="panel-prompt", tool_name=name, tool_input=given)
    ToolExecutor().execute_tool_off_main(request)
    error = str(request.error) if request.error else None
    return request.result, error and (_timed_out(getattr(request, "failure", None)) or error)


def _call_repair(node: str):
    return _call_tool("houdini_set_parm", {"node": node, "repair": True})


def repair(panel, node: str, line: str) -> bool:
    """One repair, as one undo step. The same tool the model has."""
    def words(result, error):
        note = result.get("repair_note") if isinstance(result, dict) else None
        if error or not note:
            return "", "%s was not repaired. %s" % (node, error or "SYNAPSE could not confirm what changed. Check the node.")
        return "%s: %s.\n\n%s" % (node, str(result.get("fault") or "repaired").rstrip("."), note), ""
    call = getattr(panel, "_repair_call", None) or _call_repair
    return _edit(panel, lambda: call(node), words, line, {"changed": [node]})


def held(panel, values: dict) -> bool:
    """The very call the question was about, after the artist's yes."""
    tool, given = values["tool"], dict(values["input"])
    panel._prompt_declined = None
    if not _settle(panel, Question("held_edit", values)):
        say(panel, ANSWERED)
        return True

    def words(result, error):
        if error:
            return "", "The change was not made. %s" % error
        from synapse.panel.decision_hold import edits, node_of
        panel._last_edits = [e for e in edits(tool, given) if e["node"]]      # "remember 35mm" is about this one
        text = "Changed %s, as you asked. The saved decision still says the old value." % (node_of(given) or "it")
        text += " To replace it, say what you decided and why."
        if values.get("more"):
            text += "\n\nThe rest of your request has not run: %d more step%s. Ask for it again." % (
                values["more"], "" if values["more"] == 1 else "s")
        return text, ""
    from synapse.panel import decision_hold
    call = getattr(panel, "_held_tool_call", None) or _call_tool
    where = "removed" if tool == "houdini_delete_node" else "changed"
    return _edit(panel, lambda: call(tool, given), words, "Yes, change it anyway: %s" % values["line"],
                 {where: [decision_hold.node_of(given)]})


def simulation(panel, which: str, line: str) -> bool:
    """Build one of the small simulations. It writes nothing; caching it asks first."""
    from synapse.sims import setups

    def words(made, error):
        if error:
            return "", "The simulation was not built. %s" % error
        return setups.words(which, made), ""

    def build():
        import hou
        from synapse.server.main_thread import run_on_main
        try:
            return run_on_main(lambda: setups.make(which, hou), timeout=60.0, label="sim_setup:" + which), None
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("the simulation %s did not report back", which)
            return None, _timed_out(exc) or str(exc) or type(exc).__name__
    return _edit(panel, build, words, line, lambda made: {"added": [made["home"]]} if made else None)


def fur(panel, line: str) -> bool:
    """Fur on the selected mesh, as one undo step."""
    from synapse.groom import setups
    return _own_setup(panel, line, setups, "fur_on_mesh", "fur", lambda hou: setups.make("fur_on_mesh", hou))


def modeling(panel, which: str, values: dict, line: str) -> bool:
    """A vessel, or the selected objects cut and beveled, as one undo step."""
    from synapse.model import setups
    name = values.get("shape") or "cut"
    return _own_setup(panel, line, setups, which, name, lambda hou: setups.make(which, hou, **values))


def _own_setup(panel, line: str, setups, which: str, name: str, make) -> bool:
    """Build one of SYNAPSE's own setups on the selection. A refusal is said as the setup wrote it."""
    refused = []

    def words(made, error):
        if error:
            return "", error if refused else "The %s was not built. %s" % (name, error)
        return setups.words(which, made), ""

    def build():
        import hou
        from synapse.server.main_thread import run_on_main
        try:
            return run_on_main(lambda: make(hou), timeout=60.0, label=which), None
        except setups.Refused as exc:
            logger.info("%s refused: %s", name, exc)
            refused.append(True)
            return None, str(exc)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("the %s did not report back", name)
            return None, _timed_out(exc) or str(exc) or type(exc).__name__
    return _edit(panel, build, words, line, lambda made: {"added": [made["home"]]} if made else None)


def cloth_make(panel, values: dict, line: str) -> bool:
    """Make a cloth of the node that was meant, or the small test scene when none was."""
    if values.get("nothing"):
        say(panel, NO_CLOTH_SELECTION)
        return True

    def words(made, error):
        from synapse.sims import cloth
        if error:
            return "", error
        return cloth.words(made), ""

    def build():
        import hou
        from synapse.server.main_thread import run_on_main
        from synapse.sims import cloth
        try:
            return run_on_main(lambda: cloth.make(hou, values.get("node", ""), values.get("collider", ""), values.get("pin", "")),
                               timeout=120.0, label="cloth_make"), None
        except cloth.ClothRefusal as exc:           # written for the artist, so it is said as it is
            return None, str(exc)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("the cloth did not report back")
            return None, _timed_out(exc) or "The cloth was not built. %s" % (str(exc) or type(exc).__name__)
    return _edit(panel, build, words, line, lambda made: {"added": [made["home"]]} if made else None)


def cloth_read(panel, action: str, values: dict, line: str) -> bool:
    """Check a cloth on the frame that is there, or explain its controls. Changes nothing."""
    hou, home = _hou(), None
    if values.get("node"):
        from synapse.sims import cloth
        home = cloth.find(hou, values["node"]) if hou is not None else None
        if home is None or home.path() != values["node"]:       # the only other cloth isn't the one meant
            say(panel, CLOTH_GONE)
            return True
    if action == "cloth_check":
        from synapse.sims import cloth_check
        first, *rows = cloth_check.check(home, hou)["says"].splitlines()
        text = "\n\n".join([first, "\n".join("- " + row for row in rows)]) if rows else first      # one row per line in the chat
    else:
        from synapse.sims import cloth_guide
        text = cloth_guide.explain(home, hou, values.get("asked", ""))
    panel._chat.append_synapse_message(text, signed=T.SIGNED)
    panel._spatial_remember(text, ask=line)         # so "and what should I set it to?" has something to go on
    return True


def burns_or_smokes(panel, action: str, values: dict, line: str) -> bool:
    """Build a smoke or a fire, move one of its controls a step, check it, or explain its controls."""
    from synapse.sims import pyro_check
    name, _, does = action.partition("_")
    if values.get("nothing"):
        say(panel, NO_PYRO_SELECTION[name])
        return True
    if does in ("make", "step"):
        return _pyro_edit(panel, name, does == "make", values, line)
    hou, home = _hou(), None
    if values.get("node"):
        home = _pyro_home(hou, name, values["node"])
        if home is None:
            say(panel, PYRO_GONE % name)
            return True
    if does == "check":
        first, *rows = pyro_check.check(home, hou, pyro_check.FIRE if name == "fire" else pyro_check.SMOKE)["says"].splitlines()
        text = "\n\n".join([first, "\n".join("- " + row for row in rows)]) if rows else first
    else:
        text = _pyro(name)[1].explain(home, values.get("asked", ""))
    panel._chat.append_synapse_message(text, signed=T.SIGNED)
    panel._spatial_remember(text, ask=line)
    return True


def _pyro(name: str) -> tuple:
    """What builds and finds it, and what explains and steps it."""
    if name == "fire":
        from synapse.sims import fire, fire_guide
        return fire, fire_guide
    from synapse.sims import pyro, pyro_guide
    return pyro, pyro_guide


def _pyro_home(hou, name: str, path: str):
    """The smoke or fire at ``path``, and not another one that happens to be the only one left."""
    home = _pyro(name)[0].find(hou, path) if hou is not None else None
    return home if home is not None and home.path() == path else None


def _pyro_edit(panel, name: str, new: bool, values: dict, line: str) -> bool:
    def work(hou):
        from synapse.sims.pyro import SmokeRefusal
        build, guide = _pyro(name)
        if new:
            try:
                made = build.make(hou, values.get("node", ""))
            except SmokeRefusal as exc:        # written for the artist, so it is said as it is
                return None, str(exc)
            return {"says": build.words(made), "home": made["home"]}, None
        home = _pyro_home(hou, name, values["node"])
        if home is None:
            return None, PYRO_GONE % name
        done = guide.step(home, hou, values["control"], values["up"])
        return (done, None) if done["changed"] else (None, done["says"])

    def call():
        import hou
        from synapse.server.main_thread import run_on_main
        try:
            return run_on_main(lambda: work(hou), timeout=120.0, label=name)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("the %s did not report back", name)
            return None, _timed_out(exc) or "The %s was not %s. %s" % (name, "built" if new else "changed", str(exc) or type(exc).__name__)
    # A changed control isn't looked at: a picture now would show it as it was before.
    return _edit(panel, call, lambda done, error: ("", error) if error else (done["says"], ""), line,
                 lambda done: {"added": [done["home"]]} if new and done else None)


def subnet(panel, values: dict, line: str) -> bool:
    """Put the selected or named nodes in a new subnet. The model has the same tool and doesn't always use it."""
    from synapse.server.collapse import PARTLY
    nodes = list(values.get("nodes") or ())
    if not nodes:
        say(panel, NO_SELECTION)
        return True
    given = {"parent": nodes[0].rpartition("/")[0] or "/", "type": "subnet", "contents": nodes}
    if values.get("name"):
        given["name"] = values["name"]

    def words(result, error):
        made = result.get("subnet") if isinstance(result, dict) else None
        if error and PARTLY in error:
            return "", error[error.index(PARTLY):]
        if error or not made:
            return "", "The subnet was not made. %s" % (error or "SYNAPSE could not confirm it. Look at the network.")
        inside = result.get("contains") or ()
        text = "Put %d node%s in %s, as one undo step: %s." % (len(inside), "" if len(inside) == 1 else "s", made, ", ".join(inside))
        lost = result.get("wire_errors") or ()
        if lost:
            text += "\n\n**Check the wires.** These no longer arrive: %s. One Ctrl+Z in Houdini puts the network back." % "; ".join(lost)
        elif result.get("note"):
            text += "\n\n%s" % result["note"]
        elif result.get("wires_checked"):
            text += " Every wire still arrives where it did."
        if result.get("display_kept") is False:
            text += "\n\nThe display flag did not move to the subnet. Set it by hand."
        return text, ""
    call = getattr(panel, "_subnet_call", None) or (lambda given: _call_tool("houdini_create_node", given))
    return _edit(panel, lambda: call(given), words, line, lambda result: {"added": [result["subnet"]]} if result.get("subnet") else None)


def _edit(panel, call, words, line: str, touched) -> bool:
    """One tool call off the Qt thread, with the panel's receipt. ``words`` gives what to say
    from ``(result, error)``: a reply to keep in the history, or a refusal. ``touched`` is the
    nodes it changes, or a function that reads them from the result."""
    from synapse.host.panel_workers import active_workers
    from synapse.panel import look, recipe_action, turn_revert
    from synapse.panel.synapse_panel import _identify_run_on_main_default, _spatial_launch_default
    if getattr(panel, "_spatial_running", False) or getattr(panel, "_recipe_running", False):
        say(panel, recipe_action.BUSY)
        return False
    admission = active_workers.reserve()            # the one slot all panels share, as a model turn takes
    if admission is None:
        say(panel, recipe_action.BUSY)
        return False
    panel._hide_turn_receipt()
    panel._turn_undo_before = turn_revert.snapshot(turn_revert.hou_undos())
    _begin(panel, line)
    panel._turn_undo_after, panel._turn_revert_held = None, False
    panel._spatial_running = True                   # the one flag every panel action checks
    on_main = scene_tie.delivering(getattr(panel, "_spatial_run_on_main", None) or _identify_run_on_main_default)
    file, messages = getattr(panel, "_conversation_path", None), getattr(panel, "_messages", None)

    tie = scene_tie.Tie()

    def done(result, error, picture=""):
        panel._spatial_running = False
        active_workers.release_reservation(admission)
        _sight_shown(panel)                 # this edit's look can pause Sight
        panel._turn_undo_after = turn_revert.snapshot(turn_revert.hou_undos())
        # A timeout speaks for itself: "was not made" would not be known.
        before = getattr(panel, "_last_edits", None)
        if tie.cut and (error or result is None):   # stopped on the way, and nothing of it is in this scene
            from synapse.panel.history_view import left_said
            say(panel, left_said(line))
            return
        text, refused = ("", error) if error in (LOST, TOO_BUSY) else words(result, error)
        if refused:
            say(panel, refused)
            return
        panel._chat.append_synapse_message("\n\n".join(p for p in (text, picture) if p), signed=recipe_action.SIGNED)
        # File > Open swaps both, as in _recipe_done. Save As moves only the file.
        if tie.cut or getattr(panel, "_messages", None) is not messages and getattr(panel, "_conversation_path", None) != file:
            panel._chat.append_system_message(recipe_action.OTHER_SCENE_EDIT)
            return
        panel._show_turn_receipt(1)
        panel._spatial_remember(text, ask=line, line=picture)
        from synapse.panel import worked_on
        fresh = getattr(panel, "_last_edits", None) is not before
        worked_on.edited(panel, None if fresh else tuple(touched.get("changed") or ()) if isinstance(touched, dict) else ())

    def work():
        try:
            result, error, picture = look.around(call, touched if callable(touched) else lambda result: touched)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("a prompted edit raised")
            result, error, picture = None, "%s: %s" % (type(exc).__name__, exc), ""
        for left in reversed(range(_DELIVERIES)):
            try:
                on_main(lambda: done(result, error, picture))
                return
            except Exception as exc:  # noqa: BLE001 -- the Qt thread never got the result
                # Only a reply that never began is offered again: still cooking.
                if left and getattr(exc, "started", None) is False:
                    continue
                logger.exception("a prompted edit: the result could not be shown")
                panel._spatial_running = False
                active_workers.release_reservation(admission)
                return

    try:
        (getattr(panel, "_spatial_launch", None) or _spatial_launch_default)(scene_tie.follow(work, tie))
    except BaseException:                           # no thread: nobody else would free the slot
        panel._spatial_running = False
        active_workers.release_reservation(admission)
        raise
    return True
