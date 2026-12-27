"""Why-questions and the saved decisions: look first, and say when nobody looked.

The local model is told to call ``synapse_recall`` before it answers "why did we
do that". In a 96-question test it skipped the call 30 times, and 22 of those
replies still spoke as if the records had been read: 16 said nothing was
recorded, 6 gave a reason "from the project records" that nobody had written.
So SYNAPSE looks itself, before the model is asked (``open_records``), and a
reply that cites records nobody opened is labeled (``note``).

No Qt, no hou. The look is the ordinary recall call, through the worker.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Tuple

from synapse.panel.change_claims import _OFFER, _plain

logger = logging.getLogger(__name__)

RECALL = "synapse_recall"
CALL_ID = "toolu_synapse_saved_decisions"

UNREAD_NOTE = ("\n\nNot checked: SYNAPSE did not open the saved decisions for this reply. Do not take what "
               "it says about them as something you recorded.")
EMPTY_NOTE = ("\n\nNot in your records: SYNAPSE looked in the saved decisions and nothing matches the words "
              "of this question. Do not take the reason above as one you recorded.")

NO_REASON_NOTE = ("\n\nThe decision is in your records, but no reason was saved with it. Do not take the reason above "
                  "as one you recorded.")
SAVED_REASON_NOTE = "\n\nThe reason in your records: \u201c%s\u201d"

#: Calls that read what the project remembers.
_MEMORY_TOOLS = (RECALL, "synapse_search", "synapse_memory", "synapse_context", "synapse_project")

#: What a recall without a match can still show (session/tracker.py).
_ELSE_SHOWN = ("notes", "matches_at_other_scope", "possible_decisions", "close_decisions")

# ---------------------------------------------------------------------------
# The question
# ---------------------------------------------------------------------------

_WHY = re.compile(r"\b(?:why|how\s+come)\b", re.I)
#: A choice the team made, so an empty look is an answer too.
_OUR_CHOICE = re.compile(
    r"\b(?:why|how\s+come)\s+(?:did|didn't|aren't|don't|have|haven't|were|weren't|are)?\s*(?:we|they|you|I)\b"
    r"|\bwhat\s+(?:was|were|is)\s+(?:the|our|your)\s+(?:reason(?:ing|s)?|thinking|idea|rationale)\b"
    r"|\b(?:what|when)\s+did\s+(?:we|they|you|I)\s+(?:decide|agree|choose|settle)\b"
    r"|\bdid\s+(?:we|they|you|I)\s+(?:already\s+)?(?:decide|agree|choose|settle)\b", re.I)
#: Something is not working: the answer is in the scene, not in the records.
_TROUBLE = re.compile(
    r"\b(?:errors?|broken|breaks?|fail(?:s|ed|ing)?|crash\w*|wrong|bug|stuck|hang\w*|freez\w*|frozen|"
    r"black|empty|nothing|can't|cannot|won't|doesn't|isn't\s+(?:it|this|that|my)|not\s+\w+ing)\b", re.I)
_LONGEST = 240
_CONTEXT = re.compile(r"\A\[Context: [^\n]*\]\n")


def question(text: str) -> Tuple[bool, bool]:
    """``(may be answered by a saved decision, asks about a choice the team made)``."""
    text = (text or "").replace("\u2019", "'").strip()
    if not text or len(text) > _LONGEST or "\n" in text:
        return False, False
    ours = bool(_OUR_CHOICE.search(text))
    return ours or bool(_WHY.search(text) and not _TROUBLE.search(text)), ours


def beside(records: str, reply: str) -> str:
    """The label again, now that the reply is compared with the decisions themselves. Runs on the
    worker. Nothing contradicts a reply that gives a decision as it stands; a reason can still be made up."""
    if records not in (EMPTY_NOTE, UNREAD_NOTE):
        return records
    from synapse.panel.decision_action import told
    known = told(reply)
    if known is None:
        return records
    _, why = known
    if not why:
        return NO_REASON_NOTE if _GIVES_WHY.search(_plain(reply)) else ""
    words = {w for w in re.findall(r"[a-z]{4,}", why.lower())}
    there = set(re.findall(r"[a-z]{4,}", reply.lower()))
    return "" if len(words & there) * 2 >= len(words) else SAVED_REASON_NOTE % why


_GIVES_WHY = re.compile(r"\b(?:because|since|so\s+that|in\s+order\s+to|due\s+to|the\s+reason\s+(?:is|was))\b", re.I)


def open_records(worker) -> None:
    """Look in the saved decisions before the model answers a why-question.

    A match goes into the conversation as the recall call it would have made. No
    match goes in only when the question is about a choice the team made: for
    "why is the floor so dark" the scene may still hold the answer. For a small
    window only, where the call was measured to be skipped. Never raises."""
    worker._records_empty, worker._typed_to = False, None
    try:
        if not getattr(worker, "_compact_inspect", False) or RECALL not in {
                t.get("name") for t in worker._tools or ()}:
            return
        last = worker._messages[-1] if worker._messages else {}
        content = last.get("content")
        if isinstance(content, list):
            content = "\n".join(b.get("text", "") for b in content if b.get("type") == "text")
        own = getattr(worker, "_asks_own_edit", "")     # decision_action.take: maybe why SYNAPSE did what it just did
        if own == "sure":
            return                                      # the chat has that, and no record does
        if own and isinstance(content, str):
            content = _CONTEXT.sub("", content)         # the panel's word on it, before the line
        ask, ours = question(content) if last.get("role") == "user" and isinstance(content, str) else (False, False)
        if not ask:
            return
        ours = ours and not own                         # "nothing is recorded" would read as the answer
        call = {"type": "tool_use", "id": CALL_ID, "name": RECALL, "input": {"query": content.strip()}}
        answer = worker._execute_tool_block(call)
        found = json.loads(answer["content"]) if not answer.get("is_error") else None
        if not isinstance(found, dict) or found.get("error") or type(found.get("found")) is not bool:
            return
        told = found["found"] or any(found.get(k) for k in _ELSE_SHOWN)
        worker._records_empty = not told
        if told or ours:
            # A second question in the same chat needs an id of its own.
            call["id"] = answer["tool_use_id"] = "%s_%d" % (CALL_ID, len(worker._messages))
            worker._typed_to = len(worker._messages)     # the scene lines belong to that message
            worker._messages += [{"role": "assistant", "content": [call]},
                                 {"role": "user", "content": [answer]}]
    except Exception:  # noqa: BLE001 -- the model can still look for itself
        logger.warning("the saved decisions were not opened first", exc_info=True)


# ---------------------------------------------------------------------------
# The reply
# ---------------------------------------------------------------------------

_RECORD = (r"(?:(?:project|scene|session|shot|memory|decision)(?:'s)?\s+)*(?:memory\s+)?"
           r"(?:records?|memory|memories|notes?|decision\s+logs?|(?:saved|stored|recorded|matching|past)\s+"
           r"(?:decisions?|reasons?|reasoning))\b")
_CITES = re.compile(
    r"\baccording\s+to\s+(?:(?:the|our|your|my|a)\s+)?" + _RECORD
    + r"|\b(?:I|we)(?:'ve|\s+have)?\s+(?:also\s+)?(?:found|checked|searched|looked|see|read|recalled|reviewed)\b"
      r"[^.]{0,80}?\b" + _RECORD
    + r"|\b(?:the|our|your|my)\s+" + _RECORD + r"\s+(?:says?|shows?|states?|explains?|indicates?|mentions?|confirms?)\b"
    + r"|\bthe\s+decision\s+(?:recorded|record|was\s+(?:recorded|saved|stored|logged))\b"
    + r"|\b(?:there(?:'s|\s+is|\s+are)|I\s+have)\s+no\s+(?:[\w']+\s+){0,2}?(?:records?|" + _RECORD + ")", re.I)
_FOUND_IT = re.compile(r"\b(?:I|we)(?:'ve|\s+have)?\s+found\s+(?:the|a|your|our)\s+(?:reason|decision|explanation)\b", re.I)
_NONE = re.compile(r"\b(?:found|is|are|was|were|have|has|there's|see|say|says|show|shows)\s+(?:no|nothing|none)\b"
                   r"|\b(?:could|can|did|do|does|is|was|have|has)(?:n't|\s*not)\b", re.I)
_LATER = re.compile(r"\b(?:I'll|I\s+will|let\s+me|I\s+can|I\s+could|you\s+can|you\s+could|if|to\s+(?:check|look|save|record))\b", re.I)


def cites(reply: str) -> Tuple[bool, bool]:
    """``(says it read the records, says a reason was in them)``. "I found the reason." names no
    source, so it counts as the second alone."""
    read = reason = False
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", _plain(reply or "")):
        if not sentence.strip() or sentence.strip().endswith("?") or _OFFER.search(sentence) or _LATER.search(sentence):
            continue
        cited, found = bool(_CITES.search(sentence)), bool(_FOUND_IT.search(sentence))
        read = read or cited
        reason = reason or ((cited or found) and not _NONE.search(sentence))
    return read, reason


def _empty(content) -> bool:
    """A look in the records that came back with nothing to lean on."""
    try:
        found = json.loads(content)
    except (TypeError, ValueError):
        return False
    return (isinstance(found, dict) and found.get("found") is False
            and not any(found.get(k) for k in _ELSE_SHOWN))


def _looked(messages) -> str:
    """"shown" when a call in this conversation returned something the project remembers, or a held
    change showed a saved decision; "empty" when it looked and nothing matched; else "". An
    earlier look counts: the reply may lean on it."""
    ids, looked = set(), ""
    for message in messages or ():
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and str(block.get("name") or "").startswith(_MEMORY_TOOLS):
                ids.add(block.get("id"))
            elif block.get("type") == "tool_result" and not block.get("is_error"):
                if block.get("tool_use_id") in ids:
                    if not _empty(block.get("content")):
                        return "shown"
                    looked = "empty"
                elif "saved decision" in str(block.get("content")).lower():
                    return "shown"
    return looked


def note(reply: str, messages, looked_and_empty: bool = False, any_call: bool = True) -> str:
    """The label for a reply that cites records nobody opened, else ""."""
    read, reason = cites(reply)
    if not (read or reason):
        return ""
    looked = _looked(messages)
    if looked == "shown":
        return ""
    if looked or looked_and_empty:
        # "I found no matching decision" is true here, and "I found the reason" may be about
        # the scene when a call read it.
        return EMPTY_NOTE if reason and (read or not any_call) else ""
    return UNREAD_NOTE if read else ""
