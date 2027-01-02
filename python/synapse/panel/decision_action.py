"""A decision said in words: saved, shown, listed and taken back by the panel, with no model turn.

"The key stays at 5.5" used to be read as an edit, or went to a model that said "noted". Here
the panel saves it (session/tracker.py), and the reply is read from what was saved: the words,
how far it reaches, the setting it guards, or that it is only a note. A line that may be one is
asked about. A line that also wants work goes on to the model, which is told that it is saved.

The words go where decisions are kept, beside the scene. None go into the scene or the USD.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from synapse.core import undo_record, undo_words
from synapse.panel import decision_used, prompt_drive
from synapse.prompts import decision_nearby as N
from synapse.prompts import decision_questions as Q
from synapse.prompts import decisions as D
from synapse.prompts import reader, reply, scene_file, there_already
from synapse.prompts.conversation import Question, bare_answer
from synapse.prompts.world import World

logger = logging.getLogger(__name__)

GO_ON = "go on"                 # the decision is dealt with; the rest of the line is the model's
TOLD = "SYNAPSE already saved the decision in this line, so don't save it again and only do the work it asks for"
HINT = ("saved decisions that this line may be about: %s. They say what was decided, not what the scene holds now. "
        "If the line asks what was decided, answer from them; otherwise leave them out")
LIST = ("%s: %s. If the line asks what was decided, give the one that is meant in its own words with its date, or %s, and never "
        "that nothing was decided; if it asks something else, leave them out. They are not what the scene holds now")
#: A trial, off by default. "0": as in 5.115.0. SYNAPSE answers a question from the saved decisions, or the chat model gets
#: up to three that share words with the line. "1": more ways to name a thing are known, and an order gets those that share
#: a thing or a setting. "all": every standing one goes along, up to ALL_OF_THEM. Off since the model got the artist's
#: sentence and not their answer to "Which setting?": with "the key stays at 5.5" meant as exposure, it set the intensity.
#: The answer stands beside the decision now (server/decided_settings.about). It stays off until the local model ran on that.
NEARBY = os.environ.get("SYNAPSE_DECISIONS_NEARBY", "0")
ALL_OF_THEM = 12
NEAR = "what the artist decided earlier for this scene, newest first: %s"
_NO_ONE = "say that no saved decision covers it"
_LOOK = "if none of these is, look with synapse_recall before you " + _NO_ONE
_LIST_CHARS = 2400              # of decisions in one list; over it they are shortened, then cut
_FIRST = 90                     # characters of a shortened one
OWN_EDIT = ("if this asks why you made your last change%s, answer from the request before it and what you did, not from saved "
            "decisions, and if there was no special reason, say so")
TAKEN = "SYNAPSE already took back the saved decision that this line ends, so only do the work it asks for"
QUESTION = ("\u201c%s\u201d\n\nThis could be a decision to keep, or something to do now. "
            "Yes saves it. No sends it to the model as a request.")
NOT_SAVED = "This was not saved: %s"
NOT_KEPT = "Not saved as a decision: \u201c%s\u201d. To keep it, press Save it, or type \u201csave that\u201d."
NOT_NOW = "That offer to save is over. Say the decision again, and it is saved."
NONE_YET = ("Nothing has been decided yet, as far as SYNAPSE's records for this scene and its project go. "
            "Say it in plain words, for example \u201cthe key stays at 5.5\u201d, and it is saved.")
NO_MATCH = "No saved decision fits that, so nothing was taken back. Ask \u201cwhat have we decided so far?\u201d to see them."
_SHOWN = 20
_SIGNED = "SYNAPSE decisions"

_LEAD = re.compile(r"^\W*(?:(?:ok|okay|so|hey|and|also|please|pls)\b[\s,]*)*(?:remember|note|for the record|keep in mind|make a note)\b(?: that\b| this\b|:|,)*\s*(?=\w+\W+\w)", re.I)
_BECAUSE = re.compile(r"[\s,.;(]+(?:because|bc|cause|since)\s+(?=\w)", re.I)
_PROJECT = re.compile(
    r"\b(?:for|on|across|in|of|through(?:out)?|over)(?: (?:the|this|our|whole|entire|rest|of|all))* (?:show|project|job|film|movie|series|season|production|campaign|commercial)\b|"
    r"\b(?:show|project|house|studio|pipeline|show-wide|project-wide) (?:rule|standard|policy|convention|decision)\b|\b(?:every|all|any|each) (?:the )?(?:shots?|scenes?|sequences?)\b|"
    r"\b(?:the|this|our) (?:show|project|film|job) (?:is|uses|runs|delivers|renders|stays)\b", re.I)
_A_DECISION = re.compile(r"\b(?:decision|rule|agreement|convention|policy|approval)s?\b|\b(?:the|that|this|our|my|a|all|any) (?:\w+ ){0,3}?(?:lock|cap|limit|ceiling|floor|freeze|ban)s?\b|"
                         r"(?<!sticky )\bnotes? (?:about|on|that|saying)\b|^\W*\w+ (?:that|the|this) note\b", re.I)
_ENDS = re.compile(r"\b(?:no longer|not|isnt|arent|isn't|aren't) (?:\w+ ){0,2}?(?:locked|final|approved|frozen|fixed|banned|off limits)\b|\bun-?(?:lock|free?z|froz|approv)\w*", re.I)
_TAKES_BACK = re.compile(r"\b(?:forget|scrap|disregard|never ?mind|scratch|no longer|any ?more|any longer|after all|un-?(?:lock|free?z|froz|approv)\w*|"
                         r"lifted|overruled|overturned|reversed|rescinded|revoked|withdrawn|changed (?:his|her|their|our|my|its) minds?)\b", re.I)
_WHY_NOT = {
    "two": "more than one thing in this scene fits, so say which one to have it guarded",
    "subject": "nothing in this scene goes by that name",
    "value": "it gives no value that a change could be compared with",
    "exception": "it has an exception that SYNAPSE can't compare a change with",
    "large": "this scene has more nodes than SYNAPSE looks through",
}
_NOTE = "it isn't about one setting in this scene"


def spoken(line: str) -> str:
    text = " ".join((line or "").split())
    return text if len(text) <= 300 else text[:299] + "\u2026"


def take(panel, line: str):
    """True or False: dealt with. ``GO_ON``: the model gets the line too. None: not a decision."""
    just_saved, panel._decision_just_saved = getattr(panel, "_decision_just_saved", None), None
    panel._order_used = panel._decision_hint = None                 # of the line before
    if not prompt_drive.enabled() or (line or "").lstrip().startswith("/"):
        return None
    if getattr(panel, "_pending_context", None):
        decision_used.heard(panel, line)
        return None
    undoes = undo_words.read(line, [])
    if undoes is not None and undoes.limited:       # "undo everything, the camera stays" is no note to keep
        return None
    just_offered, panel._just_offered = getattr(panel, "_just_offered", None), None
    if just_offered and _SAVE_THAT.match(line) and just_offered in [o[0] for o in _offered(panel)]:
        prompt_drive._heard(panel, line)
        return save_offered(panel, just_offered)
    asked = prompt_drive.talk(panel).waiting
    if asked is not None and asked.action == "decision_replaces":
        ended = _which(line, asked)
        if ended is not None:
            prompt_drive._heard(panel, line)
            prompt_drive.talk(panel).drop()
            return settle(panel, line, asked.values, ended)
        said = reply.read(line, asked, World(read=False))
        if said.kind in (reply.CONFIRM, reply.ANSWER):
            prompt_drive._heard(panel, line)
            prompt_drive.ask_again(panel, asked)        # "ok" can be said to anything, "go with 2" too, and the yes is for good
            return True
    if asked is not None and asked.action == "decision_setting" and panel._prompt_hip == prompt_drive._hip():
        picked = _picked(line, asked)
        if picked is not None:
            prompt_drive._heard(panel, line)
            prompt_drive.talk(panel).drop()
            return set_setting(panel, asked.values, picked)
        if bare_answer(line):
            prompt_drive._heard(panel, line)
            prompt_drive.ask_again(panel, asked)        # "ok" names none of them
            return True
    if scene_file.read(line):
        decision_used.heard(panel, line)        # "save the scene, the client killed the approved level"
        return None                     # "remember to save the scene" is about the file, and no rule
    panel._decision_card = panel._decision_open = panel._line_shown = panel._decision_taken = None      # of a line that never got to the model
    edited = panel._after_an_edit = not just_saved and _just_edited(panel)       # prompt_drive asks for it too
    said = D.read(line, after_edit=edited)
    if _answers_a_question(panel, line):
        decision_used.heard(panel, line)
        return None
    decision_used.heard(panel, line, unclear=said.kind == D.UNDO or said.kind == D.SAVE and not said.sure)
    panel._decision_hint, panel._asks_own_edit = None, Q.own_edit(line) if edited else ""
    if panel._asks_own_edit == Q.SURE:
        return None                     # the chat has the answer, and no record does
    if said.kind != D.LIST and reader.orders_a_render(line):
        return None                     # "at most 20 gb" there limits that one render
    if just_saved:
        done = _take_back_that(panel, line, just_saved)
        if done is not None:
            return done
    if not said.kind or (said.kind != D.LIST and (Q.asks(line) or (Q if NEARBY == "0" else N).leans(line))):
        return _looked(panel, about(panel, line))       # a question states nothing and takes nothing back, however it is put
    if said.kind == D.LIST:
        return _looked(panel, listed(panel, line))
    if said.kind == D.UNDO:
        waited = prompt_drive.talk(panel).waiting
        done = take_back(panel, line)
        if done is not None:
            if waited is not None and prompt_drive.talk(panel).waiting is waited:
                if waited.action in _ABOUT_DECISIONS:
                    prompt_drive.ask_again(panel, waited)       # it said to drop single ones this way, and the rest are still asked about
                else:
                    prompt_drive.went_on(panel)         # what it was about may just have been taken back
            return done
        said = D.read(line, taken_back=False, after_edit=edited)
        if said.kind not in (D.SAVE, D.BOTH):
            return None
    if NEARBY != "0" and said.kind in (D.SAVE, D.BOTH) and decision_used.U.orders_back(line):     # nothing new to save
        return _looked(panel, about(panel, line))
    asked = prompt_drive._model_asked(panel)        # "What lens?" "35mm, and it stays that way"
    if (said.kind == D.SAVE and not said.sure) or (said.kind in (D.SAVE, D.BOTH) and Q.may_ask(line)):
        open_question = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
        if asked or (said.guess and _a_request(panel, line)) or (open_question is not None and open_question.asks):
            return None
        prompt_drive._heard(panel, line)
        return prompt_drive._show(panel, Question("decision_save", {"line": line}, line=line))
    goes_on = said.kind == D.BOTH or asked
    prompt_drive.went_on(panel)         # a yes after it must not make the change it was typed against
    done = save(panel, line, heard=False, work=goes_on)
    return GO_ON if goes_on else done


#: Questions about a list of decisions, from which one can go without answering for the others.
_ABOUT_DECISIONS = ("decisions_along", "decisions_merged")


def _looked(panel, done):
    """A look at the decisions leaves a question waiting, so it is shown again under the answer: a yes is for what is on screen."""
    waiting = prompt_drive.talk(panel).waiting
    if done and waiting is not None:
        prompt_drive.ask_again(panel, waiting)
    return done


def _just_edited(panel) -> bool:
    """The line before this one changed the scene."""
    if getattr(panel, "_last_edits", None):
        return True
    from synapse.panel import undo_request
    known = undo_record.requests(getattr(undo_request._hou(), "undos", None))
    return bool(known) and undo_record.just_now(known[-1])


def _a_request(panel, line: str) -> bool:
    """The prompt reader knows this line as something to do: "lamps on the table, x25"."""
    if not reader.might(line):
        return False
    got = reader.read(line, prompt_drive._world(panel, line))
    return got.action is not None or got.why in there_already.WHYS     # a change to what the scene has: the model does it


def _answers_a_question(panel, line: str) -> bool:
    waiting = getattr(getattr(panel, "_prompt_talk", None), "waiting", None)
    return waiting is not None and reply.read(line, waiting, World(read=False)).kind != reply.OTHER


# -- the store -----------------------------------------------------------------------------

def _bridge(call):
    """``call(bridge)`` with this scene's memory, on Houdini's main thread."""
    from synapse.server.main_thread import run_on_main
    from synapse.session.tracker import get_bridge

    def on_main():
        bridge = get_bridge()
        refresh = getattr(bridge, "refresh_memory_owner", None)
        if callable(refresh):
            refresh()
        return call(bridge)
    return run_on_main(on_main, label="memory:decision") or {}


def _asked(call) -> dict:
    try:
        return _bridge(call)
    except Exception as exc:  # noqa: BLE001 -- the artist is told that it was not saved
        logger.warning("the decision store did not answer", exc_info=True)
        return {"error": "%s: %s" % (type(exc).__name__, exc)}


def _show(panel, line: str, text: str, heard: bool = True) -> None:
    """The line, SYNAPSE's answer, and both in the chat that is stored. The model is sent the
    artist's own words and no "saved" of ours, which it would copy without saving anything."""
    if heard:
        panel._hide_turn_receipt()
        prompt_drive._heard(panel, line)
    panel._chat.append_synapse_message(text, signed=_SIGNED)
    remember = getattr(panel, "_spatial_remember", None)
    if callable(remember):
        remember("OK.", ask=line, line=text)
    count = getattr(panel, "_count_decisions", None)
    if callable(count):
        count()                                 # saved, taken back or read again


# -- saving --------------------------------------------------------------------------------

def _parts(line: str) -> tuple:
    text = _LEAD.sub("", " ".join(line.split())) or line.strip()
    cut = _BECAUSE.split(text, maxsplit=1)
    decision, reason = (cut[0], cut[1].rstrip(") ")) if len(cut) == 2 and len(cut[0].split()) > 2 else (text, "")
    return decision[:1].upper() + decision[1:], reason


def _fold(text: str) -> str:
    return re.sub(r"[^\w.]+", " ", D.fold(text)).strip(" .")


def save(panel, line: str, *, heard: bool = False, work: bool = False) -> bool:
    """Save what the artist typed, and show what the record holds. ``heard``: the line is on
    screen already. ``work``: the model does the rest of the line now."""
    decision, reason = _parts(line)
    scope = "project" if _PROJECT.search(line) else "scene"

    def store(bridge):
        standing = bridge.handle_decisions_standing({})
        same = next((d for d in standing.get("decisions") or () if d["scope"] == scope and _fold(d["decision"]) == _fold(decision)), None)
        now = bridge.settings_said(decision) if same is not None and not (same["guards"] and same["typed"]) and not work else None
        if now is not None and now.targets:         # said again, and now there is a setting to guard, or it was a model's
            return bridge.handle_memory_decide({"decision": decision, "reasoning": reason or same["reasoning"], "scope": scope,
                                                "source": "user", "replaces": same["id"], "mirror": False})
        if same is not None:
            could_be = list(now.could_be) if now is not None and not same["guards"] else []
            return {"recorded": True, "already": same, "guards": same["guards"], "storage_dir": standing.get("storage_dir"),
                    **({"not_guarded": now.why, "could_be": could_be} if could_be else {})}
        note = next((d for d in standing.get("decisions") or () if d["scope"] == scope and d["typed"] and not d["guards"] and _same_but(decision, d["decision"])), None)
        return bridge.handle_memory_decide({"decision": decision, "reasoning": reason or (note or {}).get("reasoning") or "", "scope": scope, "source": "user",
                                            **({"replaces": note["id"], "picked": True} if note else {}), **({"work": "before"} if work else {})})
    saved = _asked(store)
    ok = saved.get("recorded") is True
    if ok:
        text = _card(decision, reason, scope, saved, work)
        panel._last_decision = saved.get("id") or (saved.get("already") or {}).get("id")
        decision_used.said_again(panel, line, panel._last_decision)
        panel._decision_turn = undo_record.typed()
        panel._decision_just_saved = None if work else saved.get("id")
        panel._decision_beside_work = saved.get("id") if work else None
    else:
        text = NOT_SAVED % (saved.get("error") or "the decision store gave no answer")
    panel._decision_told = work and ok
    may = saved.get("may_replace") or [d for d in (saved.get("already") or {}).get("unsettled") or () if not d["newer"]]
    panel._ask_replaces = panel._last_decision if ok and may and work else None
    panel._decision_open = {"id": saved["id"], "decision": decision, "reasoning": reason, "scope": scope,
                            "where": saved.get("storage_dir")} if (
        work and ok and saved.get("id") and not saved.get("guards")) else None
    if work:                                        # the send that follows stores the line itself
        panel._hide_turn_receipt()
        prompt_drive._heard(panel, line)
        panel._line_shown = line
        panel._chat.append_synapse_message(text, signed=_SIGNED)
        panel._decision_card = text
    else:
        _show(panel, line, text, heard=not heard)
        if ok and saved.get("could_be") and not saved.get("guards"):
            ask_setting(panel, panel._last_decision, decision, saved["could_be"], line)     # what it replaces is asked after that
        elif ok and may:
            ask_replaces(panel, panel._last_decision, line)
    return True


# -- which setting is it about? --------------------------------------------------------------

def ask_setting(panel, decision_id, decision: str, could_be, line: str = "") -> None:
    """"The key stays at 5.5", and no setting of the key is at 5.5 now: ask which one is meant."""
    waiting = prompt_drive.talk(panel).waiting
    if waiting is not None and waiting.action != "decision_setting":
        return                                  # it never takes the place of another question
    prompt_drive.went_on(panel)                 # the same question about an earlier decision is said to be left open
    prompt_drive.ask(panel, Question("decision_setting", {"id": decision_id, "decision": decision, "rows": tuple(could_be)}, asks="which",
                                     options=tuple(r["name"] for r in could_be), line=line))


_FILLS = frozenset("""yes yeah no nope the a its it is s i im mean meant what that this one ones setting settings value use guard take please pls thanks thank you
    on of for about light lights just only as sorry actually""".split())
_NAMED = {"temperature": "color temperature", "kelvin": "color temperature"}


def _picked(line: str, asked):
    """The row that the artist means, False for none of them, or None: this line is no answer."""
    rows, said = asked.values["rows"], _fold(line.lower()).split()
    if "?" in line:
        return None                             # "is it the exposure?" picks nothing
    if _NONE_OF.fullmatch(line) or _NO_SETTING_OF.fullmatch(line) or "note" in said and not set(said) - _FILLS - {"note", "keep", "leave"}:
        return False
    # "The exposure", "I mean the key's exposure", "the key exposure stays at 5.5": a name, and no other light or number.
    left = set(said) - _FILLS - set(_fold(asked.values["decision"].lower()).split())
    named = [r for r in rows if set(r["name"].split()) & set(said) or any(r["name"] == full and word in said for word, full in _NAMED.items())]
    if named:
        return named[0] if len(named) == 1 and not left - set(named[0]["name"].split()) - set(_NAMED) else None
    if len(rows) == 1 and (_A_YES.fullmatch(line.strip(" .!")) or _IT_DOES.fullmatch(line)):
        return rows[0]
    number, nth = _ONE_NUMBER.fullmatch(line), _NTH_OF.fullmatch(line)
    if number or nth:
        at = int(number.group(1)) - 1 if number else ("first", "second", "third", "fourth", "fifth").index(nth.group(1).lower())
        return rows[at] if 0 <= at < len(rows) else None
    if len(rows) == 2 and re.fullmatch(r"\W*(?:the )?(?:former|latter)\W*", line, re.I):
        return rows["latter" in line.lower()]
    which = reply.read(line, asked, World(read=False))          # "the last one"
    return next((r for r in rows if r["name"] == which.values.get("which")), None) if which.kind == reply.ANSWER else None


_NO_SETTING_OF = re.compile(r"\W*(?:leave it|something else|not a setting|cancel|skip(?: it)?)\W*", re.I)
_ONE_NUMBER = re.compile(r"\W*(?:(?:yes|number|no\.|option)\W*)?(\d)\W*", re.I)
_SETTING_NAMES = ("exposure", "intensity", "color temperature")


def _same_but(line: str, decision: str) -> bool:
    """The same decision, now with the setting's name: "the key exposure stays at 5.5" after "the key stays at 5.5"."""
    told = lambda text: [w for w in _fold(_parts(text)[0].lower()).split() if w not in ("the", "s", "on", "of", "its")]  # noqa: E731
    new, old = told(line), told(decision)
    return any([w for w in new if w not in name.split()] == old and new != old for name in _SETTING_NAMES)


def set_setting(panel, values: dict, row) -> bool:
    if not row:
        text = "It stays a note, and nothing is guarded."
    else:
        done = _asked(lambda bridge: bridge.handle_decision_setting({"id": values["id"], "targets": row["targets"]}))
        if done.get("recorded") is not True:
            prompt_drive.say(panel, "Nothing is guarded: %s. The decision stays saved as a note." % str(done.get("error") or "the decision store gave no answer").rstrip("."))
            return True
        panel._last_decision = done.get("id")
        text = guard_line(done["guards"])
    panel._chat.append_synapse_message(text, signed=_SIGNED)
    if callable(getattr(panel, "_keep_panel_line", None)):
        panel._keep_panel_line(text)
    if callable(getattr(panel, "_count_decisions", None)):
        panel._count_decisions()
    ask_replaces(panel, panel._last_decision if row else values["id"])
    return True


# -- does it replace an older one? ----------------------------------------------------------

def _older(decision_id) -> tuple:
    """This decision's row and the older ones that it may replace, as they stand now."""
    rows = _asked(lambda bridge: bridge.handle_decisions_standing({})).get("decisions") or ()
    row = next((d for d in rows if d["id"] == decision_id), None)
    return row, [d for d in (row or {}).get("unsettled") or () if not d["newer"]]


def still_open(q) -> bool:
    row, older = _older(q.values["id"])
    return bool(older) if q.action == "decision_replaces" else row is not None


def may_end(q) -> bool:
    """This decision may also replace an older one, and nobody was asked yet."""
    return bool(_older(q.values["id"])[1])


def ask_replaces(panel, decision_id, line: str = "") -> None:
    """One question about the older decisions that this one may replace. It never takes the place of another question,
    and without an answer neither is given to the model."""
    if prompt_drive.talk(panel).waiting is not None:
        return
    row, older = _older(decision_id)
    if not older:
        return
    several = len(older) > 1
    prompt_drive.ask(panel, Question("decision_replaces", {"id": decision_id, "decision": row["decision"], "rows": tuple(older)}, asks="which" if several else None,
                                     options=tuple(d["decision"] for d in older) if several else (), line=line))


def question(q) -> str:
    if q.action == "decision_setting":
        from synapse.memory.decision_links import in_words
        rows = q.values["rows"]
        return "\n\n".join(["**Which setting does \u201c%s\u201d mean?**" % spoken(q.values["decision"]),
                            "\n".join("%d. %s: %s%s" % (i, r["name"], in_words(r["targets"][0]), "" if r["now"] is None else " (%g now)" % r["now"]) for i, r in enumerate(rows, 1)),
                            "Type its number or its name, or \u201cnone\u201d to keep the decision as a note. Until you answer, nothing is guarded."])
    if q.action != "decision_replaces":
        return ""
    rows, new = q.values["rows"], spoken(q.values["decision"])
    if q.asks is None:
        return "**Does \u201c%s\u201d replace this: \u201c%s\u201d?**\n\nYes ends the older one. No keeps both. Until you answer, a model that gets them is told that it isn't settled." % (
            new, spoken(rows[0]["decision"]))
    return "\n\n".join(["**Does \u201c%s\u201d replace one of these?**" % new,
                        "\n".join("%d. \u201c%s\u201d" % (i, spoken(d["decision"])) for i, d in enumerate(rows, 1)),
                        "Type its number, \u201call\u201d, or \u201cno\u201d to keep every one. Until you answer, a model that gets them is told that it isn't settled."])


_NONE_OF = re.compile(r"\W*(?:no,? )?(?:no|nope|nah|none|neither|no thanks|keep (?:both|them all|all of them)|both (?:stand|stay|hold))(?: of (?:them|these|those))?\W*", re.I)
_ALL_OF = re.compile(r"\W*(?:yes,? )?(?:all|both|every one)(?: of (?:them|these|those))?\W*", re.I)
_SOME_OF = re.compile(r"\W*(?:(?:yes|number|no\.|#|(?:(?:use|take|pick|i mean) )?(?:option|number))\W*)?(\d)(?:(?:\s*(?:,|and|&|\+))+\s*(\d))*(?:\W+please)?\W*", re.I)

_A_YES = re.compile(r"\b(?:y|yes|yeah|yep|yup|yea|sure|correct|right|exactly|confirm(?:ed)?|absolutely|definitely|replaces?|it does)\b", re.I)
_IT_DOES = re.compile(r"\W*(?:(?:yes|yeah|yep|yup|sure)\W+)?(?:it|that) (?:does|replaces (?:it|that|this))\W*", re.I)
_NTH_OF = re.compile(r"\W*(?:yes,? )?(?:(?:use|take|pick|i mean) )?(?:the )?(first|second|third|fourth|fifth)(?: one)?\W*", re.I)


def _which(line: str, asked):
    """The ids that the artist says are replaced, none of them (an empty list), or None: this line is no clear answer."""
    rows = asked.values["rows"]
    if asked.asks is None:
        said = reply.read(line, asked, World(read=False))
        if said.kind == reply.CONFIRM and _A_YES.search(line) or _IT_DOES.fullmatch(line):
            return [rows[0]["id"]]
        return [] if _NONE_OF.fullmatch(line) or said.kind == reply.CANCEL and re.match(r"\W*(?:no|nope|nah)\b(?! idea)", line, re.I) else None
    if _NONE_OF.fullmatch(line):
        return []
    if _ALL_OF.fullmatch(line) and not (len(rows) > 2 and "both" in line.lower()):
        return [d["id"] for d in rows]
    if _SOME_OF.fullmatch(line):
        picked = {int(n) for n in re.findall(r"\d", line)}
        return [rows[n - 1]["id"] for n in sorted(picked)] if all(1 <= n <= len(rows) for n in picked) else None
    # Only by its place: an older decision's own words, typed again, say that it holds.
    nth = _NTH_OF.fullmatch(line)
    if re.fullmatch(r"\W*(?:the )?last(?: one)?\W*", line, re.I):
        return [rows[-1]["id"]]
    place = ("first", "second", "third", "fourth", "fifth").index(nth.group(1).lower()) if nth else len(rows)
    return [rows[place]["id"]] if place < len(rows) else None


def settle(panel, line: str, values: dict, ended) -> bool:
    done = _asked(lambda bridge: bridge.handle_decision_settle({"id": values["id"], "replaces": list(ended)}))
    if done.get("recorded") is not True:
        prompt_drive.say(panel, NOT_SAVED % (done.get("error") or "the decision store gave no answer"))
        return True
    panel._last_decision = done.get("id")
    if ended:
        text = "**Replaced**\n\n%s\n\nWhat holds now: \u201c%s\u201d. The older words stay in the record." % (
            "\n".join("\u201c%s\u201d" % spoken(d) for d in done["ended"]), spoken(values["decision"]))
        if done.get("guards"):
            text += "\n\n" + guard_line(done["guards"])
    else:
        text = "Both stand." if len(values["rows"]) == 1 else "They all stand."
    panel._chat.append_synapse_message(text, signed=_SIGNED)
    if callable(getattr(panel, "_keep_panel_line", None)):
        panel._keep_panel_line(text)
    if callable(getattr(panel, "_count_decisions", None)):
        panel._count_decisions()
    return True


def after_the_turn(panel, worker) -> None:
    """A decision saved beside work, or by the model in this turn, is asked about when the turn is over."""
    from synapse.panel.claim_check import request_calls
    mine, panel._ask_replaces = getattr(panel, "_ask_replaces", None), None
    mine = mine if isinstance(mine, str) else None
    try:
        saved = [c["result"]["id"] for c in request_calls(getattr(worker, "_messages", None))
                 if isinstance(c.get("result"), dict) and c["result"].get("may_replace") and c["result"].get("id")]
    except Exception:  # noqa: BLE001 -- only the question is left out, and neither value is handed over
        logger.warning("the turn's saved decisions were not looked at", exc_info=True)
        saved = []
    if (mine or saved) and not prompt_drive.model_asked(panel):
        ask_replaces(panel, mine or saved[-1])


def _card(decision: str, reason: str, scope: str, saved: dict, work: bool) -> str:
    old, owed = saved.get("already"), any("not on disk yet" in w for w in saved.get("warnings") or ())
    out = ["**Already decided%s**" % (" on %s" % old["date"] if old.get("date") else "") if old else "**Decision kept for now, not on disk yet**" if owed else "**Decision saved**",
           "\u201c%s\u201d" % spoken(decision)]
    if reason:
        out.append("Why: %s" % spoken(reason))
    if saved.get("replaces"):
        out.append("It replaces: \u201c%s\u201d" % spoken(saved["replaces"].get("summary")))
    root = Path(saved["storage_dir"]).parent if saved.get("storage_dir") else None
    # Houdini's project folder is the one it was started in when nobody set one, so the folder is named.
    whole = "the whole project" + (": every scene under `%s`" % root if root else "")
    out.append("Holds for %s." % (whole if scope == "project" else "this scene, its Save As copies and its later versions"))
    if scope != "project" and not _in_file():
        out.append("Save the scene once, so that a copy made outside SYNAPSE has it too.")
    out.append(_guard_words(saved, work))
    if work and saved.get("may_replace"):
        out.append("It may replace %s. SYNAPSE asks when the work is done." % " or ".join("\u201c%s\u201d" % spoken(d["decision"]) for d in saved["may_replace"]))
    if saved.get("storage_dir") and not owed:
        out.append("Kept in `%s`, beside your scene. SYNAPSE puts none of these words in the scene file or the USD." % saved["storage_dir"])
    out += ["Note: %s" % w for w in saved.get("warnings") or ()]
    out.append("To take it back, say \u201cforget that decision\u201d.")
    return "\n\n".join(out)


def made_in(d: dict) -> str:
    """The scene a project's decision was made in, when that lies in another folder than the open one."""
    hou, file = prompt_drive._hou(), d.get("file") or ""
    if d.get("scope") != "project" or hou is None or not file:
        return ""
    here, there = Path(hou.hipFile.path()), Path(file)
    if there.parent == here.parent:
        return ""
    return "/".join(there.parts[-3:])


def _in_file() -> bool:
    from synapse.host import memory_lifecycle
    hou = prompt_drive._hou()
    return hou is not None and memory_lifecycle.id_is_in_file(hou)


def _guard_words(saved: dict, work: bool) -> str:
    guards = saved.get("guards") or []
    if guards:
        return guard_line(guards)
    if work:
        return "No setting is guarded yet. SYNAPSE looks again when the work is done."
    if saved.get("could_be"):
        return "Nothing is guarded yet: your words name no setting, and none is at that value now."
    return "It's only a note: %s. SYNAPSE won't stop a change because of it." % _WHY_NOT.get(saved.get("not_guarded"), _NOTE)


def _settings(guards) -> list:
    """``(node, setting, decided, entry)`` as an artist reads them: a color is one setting."""
    from synapse.memory.decision_links import in_words
    from synapse.server.decision_guard import _plain
    rows = {}
    for t in guards:
        if t.get("whole"):
            rows.setdefault((t["node"], ""), []).append(t)
            continue
        name = _plain(str(t.get("parm") or ""))
        name = re.sub(r"(?<=color)[rgb]$|(?<=resolution)[xy]$|(?<=^res)[xy12]$", "", name)
        rows.setdefault((t["node"], name), []).append(t)
    out = []
    for (node, name), those in rows.items():
        words = [in_words(t) for t in those]
        words = ["%g" % w if isinstance(w, (int, float)) and not isinstance(w, bool) else str(w) for w in words]
        out.append((node, name, (" x " if name.startswith("res") else ", ").join(words), those))
    return out


def _differs(entry: dict):
    """Today's value when it already goes against the decision, else None."""
    from synapse.memory.decision_links import stands
    hou = prompt_drive._hou()
    try:
        parm = hou.node(entry["node"]).parm(entry["parm"]) if hou is not None and entry.get("parm") else None
        now = parm.eval() if parm is not None else None
    except Exception:  # noqa: BLE001 -- only the remark is left out
        logger.debug("today's value was not read", exc_info=True)
        return None
    return None if now is None or stands(entry, now) else now


def guard_line(guards, today: bool = True) -> str:
    rows, parts, off = _settings(guards), [], []
    for node, name, decided, those in rows[:6]:
        parts.append("everything on `%s`" % node if not name else "`%s`, %s: %s" % (node, name.replace("_", " "), decided))
        off += ["%s is %s now" % (name.replace("_", " "), "%g" % v if isinstance(v, (int, float)) else v)
                for v in map(_differs, those) if today and v is not None][:1]
    more = " and %d more" % (len(rows) - 6) if len(rows) > 6 else ""
    text = "Guards %s%s. Before SYNAPSE changes that, it asks you. Your own edits are never stopped." % ("; ".join(parts), more)
    if off:
        text += "\n\nNothing was changed: %s. Ask for the change if you want it now." % "; ".join(dict.fromkeys(off))
    return text


def not_saved(panel, line: str) -> bool:
    """No to "save this?": the line was a request, so the model gets it."""
    prompt_drive.say(panel, "Not saved.")
    panel._line_shown = panel._not_to_save = line
    try:
        panel._send(line, to_model=True)
        return True
    finally:
        panel._line_shown = None


# -- a decision that went to the model and wasn't saved -------------------------------------

_SAVE_THAT = re.compile(r"^\W*(?:(?:yes|yeah|ok|okay|please|pls)\W+)*(?:save|remember|record|note) that(?: as a (?:decision|rule|note))?(?: please| pls)?\W*$", re.I)
_ASKS_TO_KEEP = re.compile(r"\b(?:remember|keep (?:that|this|it) in mind|bear (?:that|this|it) in mind|note|from now on|from here on|always|never|stays?)\b", re.I)
_CONTEXT = re.compile(r"\A\[Context: [^\n]*\]\n")


def _typed(messages) -> list:
    """What the artist typed, oldest first."""
    from synapse.panel.claim_check import _is_typed_message
    return [_CONTEXT.sub("", m["content"]).strip() for m in messages or ()
            if isinstance(m, dict) and isinstance(m.get("content"), str) and _is_typed_message(m)]


def unsaved_line(worker, findings: dict, saved: bool) -> str:
    """The artist's line to offer for saving under this reply, else "". A reply that says it will
    remember is enough. Without one the line itself has to read like a decision."""
    from synapse.panel.claim_check import request_calls
    from synapse.panel.save_claims import _kept
    messages = getattr(worker, "_messages", None)
    typed, promised = _typed(messages), findings.get("unsaved") == ["unsaved"]
    if saved or not typed or not prompt_drive.enabled() or not hasattr(worker, "_not_to_save"):     # no panel to press it in
        return ""
    line = typed[-1]
    if _SAVE_THAT.match(line):                      # "remember that": the line before it
        line = typed[-2] if len(typed) > 1 else ""
        promised = True
    if not line or len(line) > 600 or line.startswith("/") or line == getattr(worker, "_not_to_save", None) or Q.asks(line) or Q.may_ask(line):
        return ""
    if any(_kept(c) for c in request_calls(messages)) or findings.get("unsaved") == ["unconfirmed"]:
        return ""
    if D.corrects(line, bool(getattr(worker, "_earlier_edits", None))) and D.read(line, after_edit=True).kind != D.BOTH:
        return ""                                   # it put the last edit right
    if promised:
        return line if D.might_settle(line) or not D.orders(line) or _ASKS_TO_KEEP.search(line) else ""
    if D.read(line).kind in (D.SAVE, D.BOTH):
        return line
    return line if D.might_settle(line) and not getattr(worker, "_turn_edits", None) else ""


def offer(panel, line: str) -> None:
    text, panel._just_offered = NOT_KEPT % spoken(line), line
    new = (line, prompt_drive._hip())
    panel._save_offers = [o for o in getattr(panel, "_save_offers", None) or () if o != new][-9:] + [new]
    show = getattr(panel._chat, "append_save_offer", None)
    if callable(show):
        show(text, line)
    else:
        prompt_drive.say(panel, text)
    if callable(getattr(panel, "_keep_panel_line", None)):
        panel._keep_panel_line(text)


def _offered(panel) -> list:
    """The offers made for the scene that is open."""
    return [o for o in getattr(panel, "_save_offers", None) or () if o[1] == prompt_drive._hip()]


def save_offered(panel, line: str) -> bool:
    """The link was pressed. Pressed again, it shows the decision that is saved, and saves no second one."""
    if line not in [o[0] for o in _offered(panel)]:
        prompt_drive.say(panel, NOT_NOW)
        return False
    worker = getattr(panel, "_worker", None)
    if worker is not None and worker.isRunning():
        prompt_drive.say(panel, "Still working on the last task. Press it again when that is done.")
        return False
    return save(panel, line, heard=True)


# -- with work for the model ---------------------------------------------------------------

def context(panel) -> list:
    """What the model is told with this line about the saved decisions."""
    if getattr(panel, "_decision_taken", False) is True:
        return [TAKEN]
    if getattr(panel, "_decision_told", False) is True:
        return [TOLD]
    own = []
    if getattr(panel, "_asks_own_edit", "") in (Q.SURE, Q.MAYBE):
        did = ["%s %s to %s" % (e["node"], e["parm"], e["value"]) for e in getattr(panel, "_last_edits", None) or ()
               if e.get("node") and e.get("parm") and "value" in e][:4]
        own = [OWN_EDIT % (" (%s)" % "; ".join(did) if did else "")]
    hint, panel._decision_hint = getattr(panel, "_decision_hint", None), None
    return own + ([hint] if isinstance(hint, str) and hint else [])


def bind(panel, worker) -> None:
    """This turn's "that's saved" is true: the panel did it."""
    worker._saved_by_panel = getattr(panel, "_decision_told", False) is True
    worker._asks_own_edit = getattr(panel, "_asks_own_edit", "")
    worker._order_typed = getattr(panel, "_last_request_text", "") or ""
    worker._notes_asked = prompt_drive.notes_asked(panel)
    worker._not_to_save = getattr(panel, "_not_to_save", None)      # no was the answer: not asked again


def turn_ended(panel, finished: bool = True) -> None:
    """The work is done: the setting the decision is about can be there now. Not ``finished``:
    it failed or never started, so today's values are not the ones that were decided."""
    if getattr(panel, "_decision_told", False) is not True:
        return
    card, panel._decision_card = getattr(panel, "_decision_card", None), None
    left, panel._decision_open = getattr(panel, "_decision_open", None), None
    panel._decision_told = False
    panel._line_shown = None
    if card and callable(getattr(panel, "_keep_panel_line", None)):
        panel._keep_panel_line(card)
    if not left:
        return

    work = "done" if finished else "before"

    def again(bridge):
        standing = bridge.handle_decisions_standing({})
        if standing.get("error"):
            return {"error": standing["error"]}
        if standing.get("storage_dir") != left["where"] or left["id"] not in {d["id"] for d in standing["decisions"]}:
            return {"gone": True}                   # another scene, or taken back meanwhile
        found = bridge._decided_settings(left["decision"], work)
        if found is None or not found.targets:
            return {"why": found.why if found is not None else ""}
        return bridge.handle_memory_decide({**{k: left[k] for k in ("decision", "reasoning", "scope")},
                                            "source": "user", "replaces": left["id"], "mirror": False, "work": work})
    saved = _asked(again)
    if saved.get("gone"):
        return
    if saved.get("id") and getattr(panel, "_ask_replaces", None) == left["id"]:
        panel._ask_replaces = saved["id"]
    if saved.get("guards"):
        panel._last_decision = saved.get("id")
        text = "The decision you just made now has a setting to guard.\n\n" + guard_line(saved["guards"])
    elif saved.get("error"):
        text = "The decision you just made is saved, but it guards nothing: %s" % saved["error"]
    elif not finished:
        text = "The work didn't finish, so the decision you just made guards nothing yet. Say it again once the setting is right."
    else:
        text = "The decision you just made is only a note: %s." % _WHY_NOT.get(saved.get("why"), _NOTE)
    panel._chat.append_synapse_message(text, signed=_SIGNED)
    if callable(getattr(panel, "_keep_panel_line", None)):
        panel._keep_panel_line(text)


# -- the list ------------------------------------------------------------------------------

def _row(d: dict) -> str:
    head = "**%s**%s: %s" % (d["date"] or "No date", ", decided by %s" % d["decided_by"] if d["decided_by"] else "", spoken(d["decision"]))
    if d["reasoning"]:
        head += "  \nWhy: %s" % spoken(d["reasoning"])
    guards = ["everything on `%s`" % n if not name else "`%s`, %s: %s" % (n, name.replace("_", " "), value)
              for n, name, value, _ in _settings(d["guards"])]
    more = "; and %d more" % (len(guards) - 3) if len(guards) > 3 else ""
    where = "Whole project. " if d["scope"] == "project" else ""
    if made_in(d):
        where += "Decided in `%s`. " % made_in(d)
    for other in d.get("unsettled") or ():
        where += "Not settled: \u201c%s\u201d may replace %s. " % (
            (spoken(other["decision"]), "it") if other["newer"] else (spoken(d["decision"]), "\u201c%s\u201d" % spoken(other["decision"])))
    return "%s  \n%s%s" % (head, where, "Guards %s%s." % ("; ".join(guards[:3]), more) if guards else "Only a note.")


def count():
    """How many decisions stand for the open scene, or why that can't be said."""
    from synapse.host.memory_lifecycle import may_have_decisions
    if not may_have_decisions(prompt_drive._hou()):
        return 0                                    # and no memory folder is made for a scene without any
    found = _asked(lambda bridge: bridge.handle_decisions_standing({}))
    if found.get("damaged"):
        return "some can't be read: %s" % found["damaged"]
    return str(found["error"]) if found.get("error") else len(found.get("decisions") or ())


DAMAGED = ("**Some saved decisions can't be read.** The file in `%s` is damaged: %s. SYNAPSE can't check changes against what is missing, "
           "and saves no new decision until the file is repaired. decisions.md beside it may still have their words.")


def listed(panel, line: str) -> bool:
    found = _asked(lambda bridge: bridge.handle_decisions_standing({}))
    if found.get("error"):
        text = "The saved decisions could not be read: %s" % found["error"]
    elif not found["decisions"]:
        text = NONE_YET
    else:
        rows = found["decisions"]
        text = "\n\n".join(["**%d decision%s standing, newest first**" % (len(rows), "" if len(rows) == 1 else "s")] + [_row(d) for d in rows[:_SHOWN]])
        if len(rows) > _SHOWN:
            text += "\n\n%d older ones are in `%s`, in decisions.md." % (len(rows) - _SHOWN, found.get("storage_dir"))
    if found.get("damaged"):
        text = (DAMAGED % (found.get("storage_dir"), found["damaged"])) + ("\n\n" + text if found["decisions"] else "")
    _show(panel, line, text)
    return True


def denied(reply: str) -> str:
    """The decisions that stand, when a reply says that there are none, else "". Runs on the
    worker: the model can say it without having looked, or after a look for other words."""
    if not Q.denies(reply):
        return ""
    rows = _asked(lambda bridge: bridge.handle_decisions_standing({})).get("decisions") or []
    if not rows:
        return ""
    more = "\n- and %d more" % (len(rows) - 5) if len(rows) > 5 else ""
    return "\n\nNot right: SYNAPSE looked in the saved decisions, and these stand:\n%s%s" % (
        "\n".join("- \u201c%s\u201d" % spoken(d["decision"]) for d in rows[:5]), more)


def told(reply: str):
    """``(the decision, why)`` for a standing one that this reply gives, else None. A look for the
    question's words can miss it while the reply has it right."""
    said, numbers = _content(reply), set(_NUMBER.findall(reply or ""))
    best = None
    for d in _asked(lambda bridge: bridge.handle_decisions_standing({})).get("decisions") or ():
        words = {w for w in _content(d["decision"]) if not w[:1].isdigit()}
        if not words or not set(_NUMBER.findall(d["decision"])) <= numbers:
            continue
        share = len(words & said) / len(words)
        if share >= 0.6 and (best is None or share > best[0]):
            best = share, d
    return (best[1]["decision"], best[1]["reasoning"]) if best else None


_NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")


def _the_list(near: list) -> str:
    """The nearest first. When they don't all fit, each is its first sentence, and then the last are left out."""
    rows = [_told_of(d) for d in near]
    if len("; ".join(rows)) > _LIST_CHARS:
        rows, used = [], 0
        for d in near:
            first = re.split(r"(?<=[.!?])\s", spoken(d["decision"]))[0]
            row = "\u201c%s\u201d%s" % (first if len(first) <= _FIRST else first[:_FIRST - 1].rstrip() + "\u2026",
                                       " (not settled: say so, and use no value of it)" if d.get("unsettled") else "")
            row += " on %s" % d["date"] if d["date"] else ""
            used += len(row) + 2
            if used > _LIST_CHARS:
                break
            rows.append(row)
    if len(rows) == len(near):
        return LIST % ("these are all the saved decisions that stand, the nearest first", "; ".join(rows), _NO_ONE)
    head = "these are %d of the %d saved decisions, those that share words with this line first, then the newest" % (len(rows), len(near))
    return LIST % (head, "; ".join(rows), _LOOK)


def _told_of(d: dict, dated: bool = True) -> str:
    return "\u201c%s\u201d" % (spoken(d["decision"]) + (" (why: %s)" % spoken(d["reasoning"]) if d["reasoning"] else "")
                                + (" (decided by %s)" % d["decided_by"] if d["decided_by"] else "")) + "".join(
        " (not settled: %s \u201c%s\u201d, so say both)" % ("maybe replaced by" if o["newer"] else "it may replace", spoken(o["decision"]))
        for o in d.get("unsettled") or ()) + (" (%s)" % d["about"].rstrip(".") if d.get("about") else "") + (
        " on %s" % d["date"] if dated and d["date"] else "")


def beside(line: str, rows: list) -> str:
    """The decisions that go along with an order, or ""."""
    rows = [d for d in rows if not d.get("unsettled")]      # which of the two holds isn't known: neither goes along
    near = decision_used.U.touches(line, rows)
    if NEARBY == "all" and len(rows) <= ALL_OF_THEM and "?" not in line:
        near = rows
    near = [d for d in rows if any(d is n for n in near)]
    return NEAR % "; ".join(_told_of(d, dated=False) for d in near) if near else ""


def about(panel, line: str):
    """"What did we decide about the key?" Read from the saved decisions in code. A model that was
    asked to look didn't always, and then said that there were none. None: not such a question, or
    one whose answer may be in the scene. Then the model gets the line, with the decisions it touches."""
    if NEARBY != "0":
        return _about_nearby(panel, line)
    asked = Q.read(line)
    if asked is None:
        return None
    found = _asked(lambda bridge: bridge.handle_decisions_standing({"about": True}))
    rows = found.get("decisions") or []
    fit = Q.match(asked.words, [(" ".join([d["decision"], d["decided_by"], *(
        "%s %s" % (node.rsplit("/", 1)[-1], name) for node, name, _, _ in _settings(d["guards"]))]), d) for d in rows])
    good = fit.share == 1 or (fit.count >= 3 and fit.share >= 0.6)
    if not (good and asked.how != Q.OPEN) and (asked.how != Q.SURE or Q.why(line)):
        if not Q.why(line) and (fit.count >= 2 or fit.share >= 0.5):    # a why has its own look (saved_reasons.py)
            panel._decision_hint = _hinted(fit.rows[:3])
        return None
    return _answer(panel, line, found, fit, good)


def _hinted(rows: list) -> str:
    """What the model is told, or "". It is 5.115.0's, with the setting that the artist
    confirmed beside each, and it names the decisions of which it isn't settled which holds."""
    if not rows:
        return ""
    told = HINT % "; ".join("\u201c%s\u201d" % (
        spoken(d["decision"]) + (" (why: %s)" % spoken(d["reasoning"]) if d["reasoning"] else "")
        + (" (decided by %s)" % d["decided_by"] if d["decided_by"] else "")) + (" (%s)" % d["about"].rstrip(".") if d.get("about") else "") for d in rows)
    open_ = {d["id"] for d in rows if d.get("unsettled")}
    return told + (". " + _asked(lambda bridge: {"words": bridge._open_words(open_)})["words"] if open_ else "")


def _about_nearby(panel, line: str):
    """:func:`about` for the trial. A decision is given as the answer only when it has every word of the question, and
    an order takes the decisions near it along."""
    asked = N.read(line)
    found = _asked(lambda bridge: bridge.handle_decisions_standing({"about": True}))
    rows = found.get("decisions") or []
    if rows and (asked is None or decision_used.U.points_back(line)):
        near = beside(line, rows)
        if near:
            panel._decision_hint = near
            decision_used.beside(panel, line)
            return None
    if asked is None:
        return None
    called = [(" ".join([d["decision"], d["decided_by"]]), d, [(node.rsplit("/", 1)[-1], name) for node, name, _, _ in _settings(d["guards"])])
              for d in rows]
    fit = N.match(asked.words, [(" ".join([text, *("%s %s" % g for g in guards)]), d) for text, d, guards in called])
    near, clear = N.rank(line, asked.words, called)
    fit = fit._replace(rows=N.with_property(line, fit.rows, called))
    good = fit.share == 1 and N.covers(line, asked.words, [(text, guards) for text, d, guards in called if d in fit.rows])
    if clear and not good and not Q.why(line):
        fit, good = Q.Match([clear], 1.0, 1), True
    sure = asked.how == Q.SURE and not (Q.why(line) and not good)
    if not sure and (not good or asked.how == Q.OPEN):      # a word that no decision has: the model judges, not code
        if rows and not Q.why(line):                        # a why has its own look (saved_reasons.py)
            if N.takes_the_list(line, fit.share):
                panel._decision_hint = _the_list(near)
            elif N.leans(line) and (fit.count >= 2 or fit.share >= 0.5):     # work after "what we agreed"
                clear_ones = [d for d in fit.rows if not d.get("unsettled")][:3]
                panel._decision_hint = HINT % "; ".join(_told_of(d, dated=False) for d in clear_ones) if clear_ones else None
        return None
    return _answer(panel, line, found, fit, good)


def _answer(panel, line: str, found: dict, fit, good: bool) -> bool:
    """SYNAPSE's own answer to a question about the saved decisions."""
    rows = found.get("decisions") or []
    if found.get("error"):
        text = "The saved decisions could not be read: %s" % found["error"]
    elif not rows:
        text = NONE_YET
    else:
        head = ("**%d saved decision%s about that**" % (len(fit.rows), "" if len(fit.rows) == 1 else "s") if good else
                "**No saved decision names all of that. The closest:**" if fit.rows else
                "**No saved decision names that. What stands, newest first:**")
        shown = fit.rows or rows
        text = "\n\n".join([head] + [_row(d) for d in shown[:_SHOWN]])
        if len(shown) > _SHOWN:
            text += "\n\n%d older ones are in `%s`, in decisions.md." % (len(shown) - _SHOWN, found.get("storage_dir"))
    _show(panel, line, text)
    return True


# -- a scene copied for another shot ---------------------------------------------------------

def scene_opened(panel) -> None:
    """A file copied for a new shot brings the old shot's decisions. Say so once, name them, and
    ask. They hold until the artist says no."""
    from synapse.host.memory_lifecycle import may_have_decisions
    if not prompt_drive.enabled() or not may_have_decisions(prompt_drive._hou()):
        return                                      # and no memory folder is made for a scene without any
    found = _asked(lambda bridge: bridge.handle_decisions_came_along({}))
    if found.get("decisions"):
        prompt_drive._show(panel, Question("decisions_along", {
            "ids": tuple(d["id"] for d in found["decisions"]), "from": tuple(found["from"])}))


def scene_merged(panel) -> None:
    """File > Merge brought in nodes that something was decided about. Those decisions are offered."""
    if not prompt_drive.enabled():
        return
    found = _asked(lambda bridge: bridge.handle_decisions_merged_in({}))
    if found.get("decisions"):
        prompt_drive._show(panel, Question("decisions_merged", {
            "rows": tuple(found["decisions"]), "from": tuple(found["from"]), "records": tuple(found["records"])}))


def merged(values) -> str:
    rows, one = values["rows"], len(values["rows"]) == 1
    out = ["The scene you merged in, %s, has %s:" % (_files(values["from"]), "a saved decision" if one else "%d saved decisions" % len(rows))]
    out += [_row(d) for d in rows[:_SHOWN]]
    if len(rows) > _SHOWN:
        out.append("And %d older ones." % (len(rows) - _SHOWN))
    out.append("%s here yet. Yes saves %s for this scene too. No leaves %s out." % (
        *(("It doesn't hold", "it", "it") if one else ("They don't hold", "them", "them")),))
    return "\n\n".join(out)


def taken_in(panel, records) -> bool:
    done = _asked(lambda bridge: bridge.handle_decisions_take_in({"records": records}))
    if done.get("recorded") is True:
        prompt_drive.say(panel, "Saved for this scene: %d decision%s." % (len(records), "" if len(records) == 1 else "s"))
    else:
        prompt_drive.say(panel, NOT_SAVED % (done.get("error") or "the decision store gave no answer"))
    return True


def _files(paths) -> str:
    names = ["`%s`" % "/".join(re.split(r"[\\/]+", f)[-2:]) for f in paths]
    return ", ".join(names[:3]) + (" and %d more" % (len(names) - 3) if len(names) > 3 else "")


def along(values) -> str:
    """The question's words, or "" when none of them stands any more."""
    rows = _asked(lambda bridge: bridge.handle_decisions_standing({"only": values["ids"]})).get("decisions") or []
    if not rows:
        return ""
    one = len(rows) == 1
    out = ["This scene seems to be a copy of another one, and %s came along from %s:" % (
        "a decision" if one else "%d decisions" % len(rows), _files(values["from"]))] + [_row(d) for d in rows[:_SHOWN]]
    if len(rows) > _SHOWN:
        out.append("\u201cWhat have we decided so far?\u201d shows the other %d." % (len(rows) - _SHOWN))
    out.append("Yes keeps %s for this scene. No drops %s here, and the other scene keeps its own.%s" % (
        *(("it", "it") if one else ("them", "them")),
        "" if one else " To drop only one, say \u201cforget the decision about\u201d and what it is about."))
    return "\n\n".join(out)


def dropped_here(panel, ids) -> bool:
    def drop(bridge):
        left = [d["id"] for d in bridge.handle_decisions_standing({"only": ids})["decisions"]]
        for one in left:
            done = bridge.handle_decision_withdraw({"id": one, "said": "It came along with a copied scene and doesn't hold here."})
            if done.get("recorded") is not True:
                return {"error": done.get("error") or "no answer"}
        return {"dropped": len(left)}
    done = _asked(drop)
    if done.get("error"):
        text = "Not every one was dropped: %s. \u201cWhat have we decided so far?\u201d shows what still holds." % done["error"]
    else:
        text = "Dropped in this scene: %d decision%s. The other scene keeps its own." % (done["dropped"], "" if done["dropped"] == 1 else "s")
    prompt_drive.say(panel, text)
    return True


# -- taking one back -----------------------------------------------------------------------

_TAKING = frozenset("""forget scrap drop cancel remove delete strike ignore withdraw lift disregard revoke retract void nix kill ditch undo clear erase reverse rescind release
    relax lose scratch toss bin overturn reopen unlock unfreeze unlocked unlocking open again decision decisions rule rules lock locked cap limit ceiling floor ban note about mind changed
    longer anymore any more client director sup supervisor off back take taken said told we the hold holds stand stands apply applies final approved frozen agreed decided
    that this last one thing it is are was were not no isnt arent dont doesnt can you please now for from of to on in at and""".split())


def _content(text: str, names: frozenset = frozenset()) -> set:
    """The words that say which decision. ``names``: words of the scene's own nodes, which count
    also where they can mean a decision, such as a "floor"."""
    from synapse.memory.decision_links import _words
    return _words(D.fold(text)) - ((_TAKING | _words(" ".join(_TAKING))) - names)      # both: _words cuts "rule" to "rul"


def _node_words(rows: list, line: str) -> frozenset:
    """Words of a guarded node's name, where the line means the node and not a limit: "the floor
    roughness", "about the floor", but not "lift the floor on the key" or "the exposure floor"."""
    from synapse.memory.decision_links import _words
    low, found = D.fold(line), set()
    for d in rows:
        for node, name, _, _ in _settings(d["guards"]):
            called = node.rsplit("/", 1)[-1].replace("_", " ").lower()
            if re.search(r"(?<!exposure )\b%s (?:is|%s)\b|\babout (?:the |our )?%s\b(?! (?:on|of)\b)" % (
                    re.escape(called), re.escape(str(name).split("_")[-1] or "is"), re.escape(called)), low):
                found |= _words(called)
    return frozenset(found)


def _of(d: dict, names: frozenset = frozenset()) -> set:
    """What a decision can be called by: its words, and the nodes and settings it guards."""
    said = _content(d["decision"], names)
    for node, name, _, _ in _settings(d["guards"]):
        said |= _content("%s %s" % (node.rsplit("/", 1)[-1].replace("_", " "), name.replace("_", " ")), names)
    return said


def _take_back_that(panel, line: str, saved: str):
    """ "Undo that" as the first line after a decision was saved means the decision. Without this it
    would undo the build before it. None: the line says something else."""
    bare = D.without_second_thought(line)
    order = undo_words.read(bare, [])
    if (order is None or order.everything) and _fold(bare) not in ("forget that", "forget it"):
        return None
    found = _asked(lambda bridge: bridge.handle_decisions_standing({"only": [saved]}))
    row = next(iter(found.get("decisions") or ()), None)
    if row is None:
        return None
    rest = order.rest if order is not None else ""
    _withdraw(panel, line, row, "\n\nThe rest of your line is in the box. Press Send for it." if rest else "")
    if rest:
        panel._keep_in_box = rest
    return True


def still_stands(panel, request) -> str:
    """What to add when this request was undone and the same line had saved a decision, or ""."""
    saved = getattr(panel, "_decision_beside_work", None)
    if not saved or request.turn != getattr(panel, "_decision_turn", None):
        return ""
    if not _asked(lambda bridge: bridge.handle_decisions_standing({"only": [saved]})).get("decisions"):
        return ""
    return "The decision in that line still stands. To take it back, say \u201cforget that decision\u201d."


def _changed_since(panel) -> bool:
    """SYNAPSE changed the scene after the last decision was saved, so "the last thing" is that change."""
    from synapse.panel import undo_request
    known = undo_record.requests(getattr(undo_request._hou(), "undos", None))
    return bool(known) and known[-1].turn > getattr(panel, "_decision_turn", -1)


def take_back(panel, line: str):
    """True when dealt with, ``GO_ON`` when the line also asks for work, None when no saved
    decision is meant and the line can be something else."""
    bare = D.without_second_thought(line)           # its opener names no decision
    named = bool(_A_DECISION.search(bare))
    if not _TAKES_BACK.search(bare) and not named:
        return None                                 # "the slider is dead" names a setting, and no decision
    asks = named and re.match(r"\W*(?:\w+ ){0,3}(?:forget|scrap|cancel|withdraw|lift|revoke|undo)\b", bare, re.I)
    found = _asked(lambda bridge: bridge.handle_decisions_standing({}))
    if found.get("error"):
        if not asks:
            return None
        _show(panel, line, "The saved decisions could not be read, so nothing was taken back: %s" % found["error"])
        return True
    work = D.has_work(bare)
    rows = found.get("decisions") or []
    names = _node_words(rows, bare)
    words = _content(D.without_work(bare) if work else bare, names)
    if not words or words <= {"previous", "latest", "newest", "just"}:
        if not named and _changed_since(panel):
            return None
        last = getattr(panel, "_last_decision", None)
        fits = [d for d in rows if d["id"] == last] or (rows[:1] if re.search(r"\b(?:last|latest|newest|previous|recent)\b", line, re.I) else rows)
        if not fits or not (named or any(d["id"] == last for d in fits)):
            return _none(panel, line) if named else None
    else:
        scored = [(len(words & _of(d, names)), d) for d in rows]
        best = max((n for n, _ in scored), default=0)
        # Most of what the line names has to be in the decision: "drop the fill idea" isn't about the key.
        if best == 0 or best * (3 if asks else 2) < len(words):
            return _none(panel, line) if asks or (_ENDS.search(line) and not work) else None
        fits = [d for n, d in scored if n == best]
    if len(fits) > 1:
        _show(panel, line, "\n\n".join(["Which one? %d saved decisions fit, so none was taken back. Say it with the words that set it apart." % len(fits)]
                                       + [_row(d) for d in fits[:6]]))
        return True
    if not _withdraw(panel, line, fits[0]) or not work:
        return True
    panel._decision_taken, panel._line_shown = True, line
    return GO_ON


def _withdraw(panel, line: str, row: dict, more: str = "") -> bool:
    """Take this decision back and say so, with ``more`` after it. False: it still stands, and that was said."""
    done = _asked(lambda bridge: bridge.handle_decision_withdraw({"id": row["id"], "said": line}))
    if done.get("recorded") is not True:
        _show(panel, line, "The decision still stands, because taking it back was not saved: %s%s" % (done.get("error") or "no answer", more))
        return False
    if getattr(panel, "_last_decision", None) == row["id"]:
        panel._last_decision = None
    _show(panel, line, "**Decision taken back**\n\n\u201c%s\u201d%s\n\nIt no longer guards anything. The record keeps it, marked as taken back. "
          "If there is a new value, say it, for example \u201cthe key stays at 4\u201d.%s" % (
              spoken(row["decision"]), ", from %s" % row["date"] if row["date"] else "", more))
    return True


def _none(panel, line: str) -> bool:
    _show(panel, line, NO_MATCH)
    return True
