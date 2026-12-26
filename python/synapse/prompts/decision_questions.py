"""A question about what was decided for one thing: "what did we decide about the key?"

The whole list has its own reader (decisions.py). Words only: no scene, no store, no model.
``read``  -> the words that name the thing and how sure it is, or None when the line asks something else.
``match`` -> the decisions that fit those words, and whether they fit all of them.
"""
from __future__ import annotations

import re

from synapse.prompts.decisions import _any, fold

_LONGEST = 200
#: "Decided" is only said of a decision. "Picked" and "locked" are said of nodes and cameras as well:
#: those lines are answered here only when a saved decision has every word of them.
_CLEAR = r"(?:decided?|agreed?|settled?(?: on)?|sign(?:ed)?(?: \w+)? ?off|land(?:ed)? on)"
_LOOSE = r"(?:lock(?:ed)?|approved?|commit(?:ted)?|cho(?:ose|se|sen)|pick(?:ed)?|ruled?|say|said|want(?:ed)?)"
_WE = r"(?:we|they|i|anyone|(?:the )?(?:client|director|sup|supervisor|dp|team|producer|lead))"
_OPENS = r"^(?:(?:ok|okay|so|hey|hi|and|also|now|wait|sorry|quick question|remind me|can you tell me|could you tell me|tell me|do you (?:know|remember))\b[\s,.:-]*)*"
_WH = r"(?:what|whats|which|who|when|why|where|how come)\b"


def _asks(verb: str, noun: str) -> "re.Pattern[str]":
    return _any(
        _OPENS + _WH + r".*\b(?:did|have|had|has|was|were) (?:%s )(?:\w+ ){0,3}?%s\b" % (_WE, verb),
        _OPENS + _WH + r"(?: \w+){0,4} %s (?:\w+ ){0,2}?%s\b" % (_WE, verb),
        _OPENS + r"(?:who|what (?:was|were|is)) %s\b" % verb,
        _OPENS + r"(?:did|have|has|had|didnt|havent) %s (?:\w+ ){0,2}?%s\b" % (_WE, verb),
        _OPENS + r"(?:%s|is there|was there|are there|do we have|have we got|any|show me|give me|read me|find)\b.*\b%s\b.*\b(?:about|on|for|regarding|around)\b" % (_WH, noun))


_SURE, _MAYBE = _asks(_CLEAR, r"(?:decisions?|agreements?)"), _asks(_LOOSE, r"(?:rules?|rulings?|calls?)")
#: Another show, a choice still to make, an order in the same line, or SYNAPSE's own doing: not this.
_NOT = _any(
    r"\b(?:last|previous|other|old) (?:show|job|project|film|gig|time)\b",
    r"\b(?:should|shall|lets|help (?:me|us)|havent (?:we )?decided yet|to decide|going to|gonna)\b",
    r"\bdid you\b|\bhave you\b|\byou (?:decided|chose|picked|locked)\b",
    r"\b(?:and|then|so|but|now) (?:then |please |now |also )?(?:set|make|put|change|move|apply|render|add|use|fix|build|match|check|compare|go back|bring|update|create|delete|turn|reset|restore|see|keep)\b",
    r"\b(?:rule of thirds|override|error|warning|crash\w*|houdini|file lock|locked asset)\b",
)
_FILLER = frozenset((
    "a an the of for on in to at by with about regarding around as and or is are was were be been do does did have has had we they i you our my your us "
    "it its that this these those there here what whats which who when why where how much many any anything something thing things ok okay so hey hi also now wait sorry "
    "quick question remind me can could tell know remember show give read find not no yet already again ever exactly actually finally really just please "
    "decide decided decision decisions agree agreed agreement agreements settle settled lock locked sign signed off approve approved commit committed "
    "choose chose chosen pick picked rule ruled rules ruling rulings land landed up all everyone anyone team today yesterday earlier before "
    "value setting supposed scene show shot project job got nothing").split())
#: Words that artists use for one setting. The first is what they are compared as.
_SAME = {w: row[0] for row in (("focal", "lens", "lenses", "focallength", "mm"), ("exposure", "brightness", "bright", "stops", "stop", "intensity"),
                               ("camera", "cam", "shotcam"), ("color", "colour", "colors", "colours", "tint"), ("rough", "roughness"),
                               ("dome", "sky", "hdri", "env"), ("samples", "sampling", "spp"), ("resolution", "res")) for w in row}


def _words(text: str) -> set:
    low = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=\d)(?=mm\b)", " ", text or "")
    out = set()
    for word in re.findall(r"[^\W_]+", fold(low)):
        if word not in _FILLER and (len(word) > 1 or word.isdigit()):
            word = _SAME.get(word, word)
            out.add(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") and word != "samples" else word)
    return out


def read(line: str):
    """``(the words that name the thing, surely about a decision)``, or None."""
    low = fold(line).strip()
    if not low or len(low) > _LONGEST or "\n" in (line or "").strip() or _NOT.search(low):
        return None
    sure = bool(_SURE.search(low))
    words = _words(low) if sure or _MAYBE.search(low) else None
    return (words, sure) if words else None


def why(line: str) -> bool:
    return bool(re.search(r"\b(?:why|how come|reason)\b", fold(line)))


def match(words: set, rows: list) -> tuple:
    """``rows``: (what the artist can call it by, the decision). Those that share the most words,
    and whether they have every word of the question."""
    best, fits = 0, []
    for text, row in rows:
        got = len(words & _words(text))
        if got > best:
            best, fits = got, []
        if got and got == best:
            fits.append(row)
    return fits, best == len(words)


# -- a reply that says there are none ------------------------------------------------------

_KEPT = r"(?:saved|recorded|stored|logged|previous|prior|earlier|existing|standing|past|project|scene)"
_NONE = _any(
    r"\b(?:there (?:are|is|were|was)|i (?:see|found|find|have)|you have|we have|the \w+ has)(?: currently)? no (?:%s )*decisions?\b(?! (?:about|on|for|regarding|that|which|named|match\w*|to)\b)" % _KEPT,
    r"\b(?:there (?:arent|isnt|werent|wasnt)|i (?:dont|didnt|do not|did not) (?:see|find|have)|you (?:dont|do not) have|we (?:dont|do not) have) any (?:%s )*decisions?\b(?! (?:about|on|for|regarding|that|which|named|match\w*|to)\b)" % _KEPT,
    r"\bno decisions? (?:have|has|were|was|are|is)(?: been| yet| currently)* (?:saved|recorded|stored|logged|made|decided)\b",
    r"\b(?:nothing|none) (?:has been|have been|was|is) (?:decided|settled|agreed)(?: yet| so far)?\b(?! (?:about|on|for|regarding)\b)",
    r"\b(?:we|you) (?:havent|have not) (?:decided|saved|recorded|settled|agreed)(?: on)? (?:anything|any decisions?)\b(?! (?:about|on|for|regarding)\b)",
    r"^\W*no (?:%s )*decisions?(?: yet| so far| found)?\W*$" % _KEPT,
)
_UNSURE = re.compile(r"\b(?:if|unless|whether|when|once|would|could|might|may)\b")


def denies(reply: str) -> bool:
    """The reply says that nothing at all was decided. "No decision about the rim" isn't that."""
    for part in re.split(r"(?<=[.!?;])\s+|\n+", reply or ""):
        low = fold(re.sub(r"[*_`]", "", part))
        if not low.endswith("?") and _NONE.search(low) and not _UNSURE.search(low):
            return True
    return False
