"""Hold a reply that says a change was made until a call stands behind it.

The local model answers an edit request in words. After replies that only held
text it said it had made a change it had not made 10 times in 12 (5.107.0 window
check). ``claim_check`` put a "Check:" line under each one, but the false words
were already on screen. This works before they get there:

1. An answer to a question streams as before. Any other reply is held for its
   first ``HELD_CHARS`` characters, then shown sentence by sentence up to the
   first one that claims a change no call made.
2. The model is asked again, told that nothing ran. Words that may be honest ("That node was
   removed.") are asked about once and then shown, with a line that says no edit ran. The false reply is not kept:
   a chat full of text-only "done" replies is what produces the next one. Once
   words are on screen they can't be taken back, so then it is not asked again.
3. If it says so again, SYNAPSE writes the reply from what the calls returned. It does
   that at once when a change of this request already ran: asked again, a model repeats
   the whole request, and the change would run twice.

A small-window model that describes the scene without looking, or answers an edit
request by asking for a name the scene holds, is asked once to look first. ``open_scene`` goes further for "what's broken?": SYNAPSE reads the
scene itself before the model is asked, as ``saved_reasons`` does for "why".

What counts as a claim is decided by ``claim_check``. No Qt, no hou.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Optional

from synapse.panel.history_view import WITHHELD_PREFIX

logger = logging.getLogger(__name__)

#: Times the model is asked again before SYNAPSE writes the reply.
RETRIES = 2
#: Characters of a reply to anything but a question that wait for its end.
HELD_CHARS = 600

_BOUNDARY = re.compile(r"[.!?;](?=\s)|\n")

_AGAIN = {
    "claim": ("[SYNAPSE check] Your last reply was not shown. It said something was done, but no tool "
              "call in this request did it, so the scene does not have that change. If the artist asked "
              "for a change, call the tool that makes it now. If no tool you have can make it, say in one "
              "sentence that nothing was changed and why."),
    "loose": ("[SYNAPSE check] Your last reply was not shown. No tool call in this request changed the scene. If "
              "the artist asked for a change, call the tool that makes it now. If it can't be made, or your "
              "reply already said why, say so in one or two sentences."),
    "promised": ("[SYNAPSE check] Your last reply was not shown. It said what you will do, but no tool ran. "
                 "Call the tool that makes the change now. If no tool you have can make it, say in one "
                 "sentence that nothing was changed and why."),
    "failed": ("[SYNAPSE check] Your last reply was not shown. It said the work is done, but the last "
               "change failed. Read that tool result, fix the call and send it again, or say plainly what "
               "failed."),
    "already": ("[SYNAPSE check] Your last reply was not shown. It said the value was already so, but nothing "
                "in this request read it. Read it with a tool now, then make the change if it is needed."),
    "unread": ("[SYNAPSE check] Your last reply was not shown. It described the scene, but nothing in this "
               "request read the scene. Read it with a tool now, then answer from what the tool returns."),
    "asked": ("[SYNAPSE check] Your last reply was not shown. The artist asked for a change, and the reply "
              "neither made it nor looked for the node. Read the artist's last message again and find the node "
              "with synapse_inspect_scene. If one node fits, make the change. If several fit, name them and ask which. If no tool you have can do it, say so."),
}

_AGAIN["own"] = _AGAIN["loose"]

#: What a failed edit says when part of it may still be in the scene.
_LEFT_SOMETHING = re.compile(r"\bmay (?:still )?(?:remain|be in the network)\b|\bstill in the network\b"
                             r"|\b(?:may|might|could) (?:still |have |already )*(?:be (?:running|changing|executing|mutating)|finished|completed|landed|started)\b"
                             r"|\bdo not (?:retry|send (?:it|this) again)\b|\bcheck the scene before (?:re)?try"
                             r"|['\"]write['\"]: ['\"](?:partial|unknown)"
                             r"|\bexecution outcome unknown\b", re.I)
#: SYNAPSE's own words for a call it did not send: cut off, denied, skipped or cancelled.
_NEVER_SENT = re.compile(r"(?:Not run:|Not executed because|Cancelled before execution|"
                         r"Tool '[^']*' is not permitted for the panel worker:)")
_CHANGED_NOTHING = re.compile(r"\bnothing was (?:changed|created|written|built|wired|authored|applied|inserted|left in the network)\b", re.I)
#: One write each, so a plain error means it did not happen.
_ONE_STEP = frozenset({"houdini_set_parm", "houdini_set_keyframe", "houdini_delete_node",
                       "houdini_connect_nodes", "houdini_create_node"})
#: These look the node up before they touch anything.
_LOOK_FIRST = frozenset({"houdini_assign_material", "houdini_set_usd_attribute", "houdini_layout_network"})
_WRONG_NODE = re.compile(r"\bCouldn't find a node at\b|\bisn't a LOP node\b")
#: Many steps under one error: a step's "nothing was changed" says nothing of the others.
_MANY_STEPS = ("batch", "execute")


def _left_nothing(call) -> bool:
    """A failed edit that is known to have changed nothing. Any other may have left part of
    its work: tools say so in many ways, or not at all."""
    if call.get("name") == "synapse_call_tool":     # judged as the tool it ran
        from synapse.panel.progress_watch import effective_call
        call = dict(call, name=effective_call(call)[0])
    name, result = str(call.get("name")), call.get("result")
    if isinstance(result, dict) and (result.get("outcome") == "refused" or result.get("dispatched") == "no"):
        return True
    if isinstance(result, str) and _NEVER_SENT.match(result):
        return True
    if (isinstance(result, dict) and result.get("outcome") == "unknown_outcome") or _LEFT_SOMETHING.search(str(result)):
        return False
    if name in _LOOK_FIRST and _WRONG_NODE.search(str(result)):
        return True
    return name in _ONE_STEP or (not any(part in name for part in _MANY_STEPS)
                                 and bool(_CHANGED_NOTHING.search(str(result))))


class TruthGate:
    """One turn's gate. ``emit`` shows text to the artist."""

    def __init__(self, worker, emit):
        self._worker, self._emit = worker, emit
        self.note: Optional[str] = None     # what the next request to the model carries
        self.retries = 0
        self._looked = False
        self.begin_round()

    def begin_round(self) -> None:
        self._shown = self._pending = ""
        self._held = False
        self._kind: Optional[str] = None

    @property
    def shown(self) -> str:
        """What this round has put on screen."""
        return self._shown

    # -- while the reply arrives --------------------------------------------

    def feed(self, text) -> None:
        if not isinstance(text, str) or not text:
            return
        self._pending += text
        if self._held or (not self._shown and len(self._pending) < HELD_CHARS
                          and self._request_kind() != "read"):
            return
        ends = [m.end() for m in _BOUNDARY.finditer(self._pending)]
        if not ends:
            return
        # The new sentences alone first: the whole reply is read again only when they
        # look like a claim, so a long answer does not cost more with every sentence.
        if self.problem(self._pending[:ends[-1]]) is None:
            self._show(ends[-1])
            return
        # The longest run of whole sentences that claims nothing. A later
        # sentence can excuse an earlier one ("... but it failed"), never accuse it.
        if self.problem(self._shown + self._pending[:ends[-1]]) is None:
            self._show(ends[-1])
            return
        self._held = True
        self._show_clean(ends[:-1])

    def _show_clean(self, ends) -> None:
        """Show the longest run of whole sentences that claims nothing false."""
        for end in reversed(ends[-20:]):
            if self.problem(self._shown + self._pending[:end]) is None:
                self._show(end)
                return

    def _show(self, end) -> None:
        text, self._pending = self._pending[:end], self._pending[end:]
        self._shown += text
        if text:
            self._emit(text)

    def settle(self) -> bool:
        """The round did not end the turn (it calls tools, or was stopped): show
        what is left, unless it claims a change ahead of the call that makes it.
        True when words were kept off screen."""
        if self._pending and self.problem(self._shown + self._pending) in (None, "promised", "loose"):
            self._show(len(self._pending))
        dropped, self._pending = bool(self._pending.strip()), ""
        return dropped

    # -- when the reply is whole --------------------------------------------

    def finish(self, can_retry: bool, reply: str = "") -> str:
        """``"show"``: the reply stands and is on screen. ``"again"``: ask the
        model again with ``note``. ``"replace"``: show ``replacement()``."""
        self.note = None
        whole = self._shown + self._pending or reply    # a provider may not stream
        problem = self.problem(whole)
        if problem is None:
            self._show(len(self._pending))
            return "show"
        look = problem in ("unread", "asked")
        most = 1 if look or problem in ("loose", "own") else RETRIES
        if (can_retry and not self._shown and self.retries < most and getattr(self._worker, "_tools", None)
                and not self._ran()):
            self.retries += 1
            self._looked = self._looked or look
            self.note = _AGAIN[problem]
            return "again"
        if problem in ("unread", "asked", "already", "loose", "own") or self._request_kind() == "read":
            # Labelled by _check_claimed_actions. An answer to a question may be
            # about an earlier turn, so its words stay.
            self._show(len(self._pending))
            return "show"
        if problem != "promised":
            self._show_clean([m.end() for m in _BOUNDARY.finditer(self._pending)])
        self._promised, self._pending = problem == "promised", ""
        return "replace"

    def problem(self, text) -> Optional[str]:
        """Why ``text`` can't be shown yet, a key of ``_AGAIN``, or None. An answer
        to a question may be about an earlier turn or about Houdini, so only a
        scene fact nobody read holds it; ``_check_claimed_actions`` labels the
        rest. A check that fails shows the text: ``_check_claimed_actions`` then labels it."""
        try:
            from synapse.panel import claim_check, change_claims
            messages = getattr(self._worker, "_messages", None)
            kind = self._request_kind()
            own = None
            if kind != "read" and (claim_check._claimed(text) or claim_check._DONE_RE.search(text)
                    or change_claims.change_claims(text) or change_claims.already_claims(text)
                    or _RENDERED.search(text)):
                found = claim_check.reply_findings(text, messages)
                if found.get("unbacked") and not (kind == "other" and self._changed_before(messages)):
                    if not found.get("ran") or {"change", "render"} & set(found["unbacked"]):
                        return "claim"      # "thanks" is answered with what an earlier request did
                    own = "own"     # "I added 0.5 to the radius": shown, with a line that says what ran
                if found.get("done_after_error"):
                    return "failed"
                if found.get("already_unread"):
                    return "already"
            called = claim_check.request_calls(messages)
            if kind == "edit" and claim_check.reports_work_nothing_did(text, messages):
                return "claim" if change_claims.did_the_work(text) else "loose"
            if (kind == "edit" and change_claims.only_promises(text)
                    and not any(claim_check._changes_scene(c.get("name")) for c in called)):
                return "promised"
            if getattr(self._worker, "_compact_inspect", False) is True and not self._looked:
                from synapse.panel.unread_facts import asks_instead_of_looking, lost_the_request, states_unread_facts
                seen = "%s\n%s" % (getattr(self._worker, "_system", ""),
                                   getattr(self._worker, "_scene_note", ""))
                # After an edit that ran, "How can I help next?" is a fair ending.
                edited = any(claim_check._may_have_changed(claim_check._receipt_call(c)) for c in called)
                if kind == "edit" and not edited and (
                        lost_the_request(text) if called else asks_instead_of_looking(text)):
                    return "asked"
                if not called and states_unread_facts(text, seen):
                    return "unread"
            return own
        except Exception:  # noqa: BLE001 -- the label after the reply still applies
            logger.warning("the reply could not be checked before it was shown", exc_info=True)
        return None

    def _ran(self) -> list:
        """The calls of this request that changed something, or may have: a recorded decision,
        and a failed edit unless it is known to have changed nothing."""
        from synapse.panel import claim_check
        calls = map(claim_check._receipt_call,
                    claim_check.request_calls(getattr(self._worker, "_messages", None)))
        return [c for c in calls if claim_check._may_have_changed(c)
                or (c.get("name") == "synapse_decide" and c.get("is_error") is not True)
                or (claim_check._changes_scene(c.get("name"))
                    and c.get("is_error") is True and not _left_nothing(c))]

    @staticmethod
    def _changed_before(messages) -> bool:
        from synapse.panel import claim_check
        return any(claim_check._may_have_changed(claim_check._receipt_call(c))
                   for c in claim_check._calls_in([m for m in messages or () if isinstance(m, dict)]))

    def _request_kind(self) -> str:
        if self._kind is None:
            self._kind = self._read_kind()
        return self._kind

    def _read_kind(self) -> str:
        from synapse.panel import claim_check
        from synapse.panel.change_claims import request_kind
        messages = [m for m in getattr(self._worker, "_messages", None) or () if isinstance(m, dict)]
        if not messages:
            return "other"
        start = claim_check._request_start(messages)
        before = next((claim_check._message_text(m) for m in reversed(messages[:start])
                       if m.get("role") == "assistant"), "")
        return request_kind(claim_check._message_text(messages[start]), before)

    # -- the reply SYNAPSE writes -------------------------------------------

    def replacement(self):
        """``(text, nodes)``: what the calls of this request show, in words."""
        from synapse.panel import claim_check
        from synapse.panel.turn_check import build_turn_check
        scope = getattr(self._worker, "_request_scope", None)
        made = list(scope.created()) if scope is not None else []
        record = build_turn_check(getattr(self._worker, "_messages", None) or [], made,
                                  {"outcome": "completed"}, "")
        touched = list(dict.fromkeys(record["made"] + record["changed"]))
        failed = record["failed"][-1] if record["failed"] else None
        ran, tried = [], []
        for call in self._ran():
            names = tried if call.get("is_error") is True else ran
            if call.get("name") != "synapse_decide" and call.get("name") not in names:
                names.append(call.get("name"))
        lines = []
        if touched:
            lines.append(WITHHELD_PREFIX + "it claimed more than SYNAPSE did.")
            lines.append("Nodes this request did touch: %s." % _listed(touched))
        elif ran or tried:
            lines.append(WITHHELD_PREFIX + "it claimed more than SYNAPSE can confirm.")
            if ran:
                lines.append("These did run and may have changed the scene: %s. Check it before you go on." % _listed(ran))
            if tried:
                lines.append("These did not finish and may have changed the scene: %s. Check it before you go on." % _listed(tried))
        elif getattr(self, "_promised", False):
            lines.append(WITHHELD_PREFIX + "it said it would make the change, but no edit ran. "
                         "The scene is as it was before this request.")
        else:
            lines.append(WITHHELD_PREFIX + "it claimed a change, and no edit went through. "
                         "The scene is as it was before this request.")
        if failed:
            where = " on %s" % failed["node"] if failed.get("node") else ""
            why = str(failed.get("why") or "").strip().rstrip(".")
            lines.append("The last failed step was %s%s%s." % (failed.get("tool"), where, ": " + why if why else ""))
        astray = getattr(self._worker, "_last_astray", None)
        if astray:
            lines.append("You named %s, and an edit to %s was stopped." % (astray["named"], astray["node"]))
            from synapse.panel.named_node import way_on
            lines.append(way_on(astray))
        else:
            lines.append("Send the request again. Naming the node and the value helps.")
        return "\n\n".join(lines), touched


NO_EDIT_RAN = "\n\nCheck: no edit ran in this request, so nothing in the scene changed."


def nothing_ran(worker, text) -> bool:
    """An edit was asked for, none ran, and the reply can be read as if one had."""
    from synapse.panel.claim_check import reports_work_nothing_did
    gate = TruthGate(worker, None)
    return gate._request_kind() == "edit" and reports_work_nothing_did(text, getattr(worker, "_messages", None))


_RENDERED = re.compile(r"\brender(?:ed|s)?\b", re.I)


def _listed(paths, most=6) -> str:
    more = " and %d more" % (len(paths) - most) if len(paths) > most else ""
    return ", ".join(paths[:most]) + more


# ---------------------------------------------------------------------------
# "What's broken?": SYNAPSE reads the scene before the model is asked
# ---------------------------------------------------------------------------

INSPECT = "synapse_inspect_scene"
CALL_ID = "toolu_synapse_scene_read"

_BAD = (r"(?:broken|wrong|failing|failed|erroring|red|not\s+(?:working|cooking|rendering|right)|"
        r"off|missing|bugged|messed\s+up|busted)")
_FAULTS = r"(?:errors?|warnings?|problems?|issues?|faults?|bugs?|mistakes?)"
_BROKEN = re.compile(
    r"\bwhat(?:'s|\s+is|\s+are|s|\s+looks|\s+went)?\s+(?:\w+\s+){0,2}?" + _BAD + r"\b"
    r"|\b(?:anything|something|everything|nothing)\s+(?:is\s+|look(?:s|ing)?\s+)?(?:\w+\s+)?(?:" + _BAD + r"|ok(?:ay)?|fine)\b"
    r"|\b(?:any|the|which|what|find|check\s+for|look\s+for|see|list|got)\s+(?:\w+\s+){0,2}?" + _FAULTS + r"\b"
    r"|\bis\s+(?:this|my|the|it|everything)\s+(?:\w+\s+){0,3}?(?:broken|ok(?:ay)?|fine|healthy|working|wrong)\b"
    r"|\bwhy\s+(?:is|are|does|do|did|won't|can't|isn't|aren't|doesn't|don't)\b[^?]*\b(?:broken|break\w*|"
    r"fail\w*|error\w*|red|black|empty|work\w*|cook\w*|render\w*|show\w*|missing|pink|nothing)\b"
    r"|\b(?:diagnose|debug|troubleshoot)\b", re.I)
_ABOUT_EARLIER = re.compile(r"\b(?:last\s+(?:time|week|month)|yesterday|did\s+(?:we|you|I)\s+(?:fix|decide))\b", re.I)
_LONGEST = 240
_NETWORK = re.compile(r"(?:^|[;\n])\s*(?:-\s*)?Network:\s*(/[^\s;,()]*)")
_NAMED = re.compile(r"(?<![\w/.:])/(?:stage|obj|mat|out|img|shop|tasks|ch)\b(?:/[\w.-]*\w)*")


def asks_what_is_broken(text: str) -> bool:
    text = re.sub(r"\A\[Context: [^\n]*\]\n", "", (text or "").replace("\u2019", "'")).strip()
    return bool(text and len(text) <= _LONGEST and "\n" not in text
                and _BROKEN.search(text) and not _ABOUT_EARLIER.search(text))


def open_scene(worker) -> None:
    """Read the scene before the model answers "what's broken?".

    The read goes into the conversation as the call the model should have made.
    For a small window only, where the call was measured to be skipped (4 times
    in 6). A read that fails adds nothing: the model can still look for itself.
    Never raises."""
    try:
        if getattr(worker, "_typed_to", None) is not None:
            return      # saved_reasons already answered for this request
        if not getattr(worker, "_compact_inspect", False) or INSPECT not in {
                t.get("name") for t in worker._tools or ()}:
            return
        last = worker._messages[-1] if worker._messages else {}
        content = last.get("content")
        if isinstance(content, list):
            if any(b.get("type") == "tool_result" for b in content if isinstance(b, dict)):
                return
            content = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        if last.get("role") != "user" or not isinstance(content, str) or not asks_what_is_broken(content):
            return
        named = _NAMED.search(content)
        here = _NETWORK.search("%s\n%s" % (getattr(worker, "_scene_note", None) or "",
                                           getattr(worker, "_system", None) or ""))
        root = named.group(0) if named else here.group(1) if here else "/"
        call = {"type": "tool_use", "id": "%s_%d" % (CALL_ID, len(worker._messages)),
                "name": INSPECT, "input": {"root": root}}
        answer = worker._execute_tool_block(call)
        if not isinstance(answer, dict) or answer.get("is_error") or getattr(worker, "_abort", False):
            return
        found = json.loads(answer["content"]) if isinstance(answer.get("content"), str) else None
        if not isinstance(found, dict) or found.get("error"):
            return
        from synapse.core.tool_results import cap_tool_results
        from synapse.panel.model_reply import shape_tool_results
        worker._typed_to = len(worker._messages)        # the scene lines belong to that message
        worker._messages += [{"role": "assistant", "content": [call]},
                             {"role": "user", "content": cap_tool_results(
                                 shape_tool_results([answer], calls=[call]))}]
    except Exception:  # noqa: BLE001 -- the model can still look for itself
        logger.warning("the scene was not read first", exc_info=True)
