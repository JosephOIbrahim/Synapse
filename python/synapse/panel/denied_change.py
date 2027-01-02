"""A reply that says nothing was changed, under a turn that did change the scene.

A model that had one write refused and the next one go through told the artist that the camera was where it had been.
The list of changes below it was right, and nothing pointed at the contradiction. Text only, no Qt and no hou: what
changed comes from the two readings of the scene (scene_recipes/panel_turn.py).

A line under a true reply costs more than a missing one, so only two kinds of clause count: one about the whole scene
("Nothing was changed", "No changes were made to the scene"), and one whose subject is a node that did change ("shot_cam
remains at its original position"). A reply that also tells of a change it made is left alone.
"""
from __future__ import annotations

import re

from synapse.panel.change_claims import _plain, change_claims

_SCENE = r"(?:\s+(?:in|to|on)\s+(?:the|your|this)\s+(?:current\s+)?(?:scene|stage|network|project|setup))?"
_DONE = r"(?:changed|modified|altered|edited|updated|moved|touched|applied|adjusted)"
_WAS = r"(?:was|were|has\s+been|have\s+been|got)"
_WHOLE = r"(?:(?:the|your)\s+)?(?:scene|stage|network|setup)"
#: What may follow and still leave the clause about everything: an end or a reason.
_END = _SCENE + r"(?:\s+(?:this\s+(?:time|turn)|yet|so\s+far|at\s+all|because|as)\b.*)?\s*(?:$|[.!;:,(\u2013\u2014-])"
_ALL = re.compile(
    r"(?:nothing" + _SCENE + r"\s+(?:was|has\s+been|got)\s+(?:actually\s+)?" + _DONE + r"|nothing" + _SCENE + r"\s+(?:has\s+)?changed"
    r"|no\s+(?:changes?|edits?|modifications?)\s+" + _WAS + r"\s+(?:actually\s+)?(?:made|applied)"
    r"|(?:I|we)\s+(?:did\s+not|didn't|have\s+not|haven't|could\s+not|couldn't)\s+(?:actually\s+)?(?:(?:change[d]?|modif(?:y|ied)|edit(?:ed)?|touch(?:ed)?|alter(?:ed)?)\s+anything|ma[dk]e\s+any\s+(?:changes?|edits?))"
    r"|(?:I|we)\s+(?:made|have\s+made|'ve\s+made)\s+no\s+(?:changes?|edits?)"
    r"|" + _WHOLE + r"\s+(?:was\s+not|wasn't|has\s+not|hasn't)\s+(?:been\s+)?" + _DONE +
    r"|" + _WHOLE + r"\s+(?:is|was|remains?|stays?|has\s+been\s+left)\s+(?:still\s+|completely\s+|entirely\s+|currently\s+)?(?:unchanged|untouched|as\s+it\s+was|the\s+same))" + _END, re.I)
#: Said of one node, right after its name.
_KIND = r"(?:\s+(?:node|camera|light))?"
_STILL = r"(?:is|was|remains?|stays?|stayed|remained|has\s+been\s+left)\s+(?:still\s+)?"
_STAYED = re.compile(r"(?:'s\s+position\s+" + _STILL + r"(?:unchanged|the\s+same|as\s+it\s+was)|" + _KIND + r"\s+(?:" + _STILL + r"(?:(?:at|in)\s+(?:its|the)\s+(?:original|old|previous|same|starting|initial)\s+"
                     r"(?:position|place|location|spot)|(?:right\s+)?where\s+it\s+was)|(?:was\s+not|wasn't|has\s+not|hasn't|did\s+not|didn't)\s+(?:been\s+)?moved?\b))", re.I)
_SAME = re.compile(_KIND + r"\s+(?:" + _STILL + r"(?:unchanged|untouched|as\s+it\s+was)|(?:was\s+not|wasn't|has\s+not\s+been|hasn't\s+been)\s+(?:changed|modified|edited|updated|touched))\s*(?:$|[.!;:,(])", re.I)
#: What may stand before the clause. Anything else makes it part of another sentence ("the exposure of the key is unchanged").
_LEAD = re.compile(r"\A\W*(?:(?:so|and|but|however|unfortunately|therefore|thus|sorry|note\s+that|this\s+means|which\s+means|meaning|that|as\s+a\s+result|for\s+now|the|your|/?(?:\w+/)+)(?:[\s,]+|(?<=/)))*", re.I)
_DIDNT = re.compile(r"\A\W*(?:(?:so|and|but|unfortunately)[\s,]+)*(?:I|we)\s+(?:did\s+not|didn't|have\s+not|haven't|could\s+not|couldn't)\s+(?:moved?|changed?|edit(?:ed)?|touch(?:ed)?|update[d]?|modif(?:y|ied))\s+(?:the\s+|your\s+)?(?:/?(?:\w+/)+)?", re.I)
_CLAUSE = re.compile(r",\s*(?=(?:so|and|but|which\s+means|meaning|therefore)\b)|\s+(?=so\s+(?:nothing|no\s|the\s|your\s|I\s)|and\s+(?:nothing|no\s))|;\s*|:\s+|\s[\u2013\u2014-]\s")
#: The words are about another moment, about what would be, or about a part.
_NOT_NOW = re.compile(r"\b(?:if|until|unless|would|before|earlier|previous(?:ly)?|last\s+(?:time|turn)|at\s+first|first\s+(?:try|attempt|call)|initially|except|only|apart|besides|other\s+than|otherwise|since|else|rest)\b", re.I)
_I_DID = re.compile(r"\b(?:I|we)(?:'ve|\s+have)?\s+(?:did\s+|also\s+|then\s+|only\s+|just\s+)*(?:move[d]?|nudged?|set|change[d]?|turn(?:ed)?|raised?|lowered?|dimmed|brightened|adjust(?:ed)?|made|add(?:ed)?|placed|created|push(?:ed)?|pull(?:ed)?|shift(?:ed)?|updated?|deleted?|removed?|renamed?|connected|wired)\b(?!\s+(?:no|nothing|any)\b)", re.I)
_PLACE = re.compile(r"\A(?:t[xyz]?|translate\w*|xn__xformOp\w*)\b", re.I)
_MOST = 3


def _clauses(text: str) -> list:
    """(the clause, the sentence it is in), questions left out."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", _plain(text or "")) if s.strip()]
    return [(part.strip(), s) for s in sentences if not s.endswith("?") for part in _CLAUSE.split(s) if part.strip()]


def _tells_of_one(text: str) -> bool:
    """It says somewhere that it did change something: then the artist isn't misled."""
    return any(strength == "said" for strength, _, _ in change_claims(text)) or any(
        found and not re.search(r"\b(?:tried|failed|couldn't|could not|unable)\b", clause, re.I)
        for clause, _ in _clauses(text) for found in [_I_DID.search(clause)])


def denies(text: str, changes) -> bool:
    """The reply says that nothing was changed, or that a changed node wasn't."""
    names = {}
    for change in changes:
        if change.kind == "parm":
            names.setdefault(change.path.rsplit("/", 1)[-1], []).append(bool(_PLACE.match(change.detail or "")))
    cameras = [name for name in names if "cam" in name.lower()]
    if len(cameras) == 1:
        names.setdefault("camera", names[cameras[0]])
    said = False
    for clause, _ in _clauses(text):
        if _NOT_NOW.search(clause):
            continue
        start = re.sub(r"\A(?:position|place|location)\s+of\s+(?:the\s+)?(?:/?(?:\w+/)+)?([\w.-]+)", r"\1's position", clause[_LEAD.match(clause).end():], flags=re.I)
        if _ALL.match(start):
            said = True
        for name, moved in names.items():
            at = re.match(re.escape(name) + r"(?![\w/])", start)
            rest = start[at.end():] if at else ""
            if at and (_SAME.match(rest) or any(moved) and _STAYED.match(rest)):
                said = True
            tail = clause[_DIDNT.match(clause).end():] if _DIDNT.match(clause) else ""
            if re.match(re.escape(name) + r"\s*(?:$|[.!;:,(]|because\b|as\b|yet\b)", tail) and (any(moved) or not re.search(r"\bmoved?\b", clause, re.I)):
                said = True
    return said and not _tells_of_one(text)


def _what(change) -> str:
    words = {"added": "%s is new", "removed": "%s is gone", "rewired": "%s has other wires", "retyped": "%s is of another type"}
    if change.kind == "parm" and change.detail:
        return "on %s, %s" % (change.path, change.detail)
    return words.get(change.kind, "%s changed") % change.path


def line(text: str, changes) -> str:
    """The line under the reply, or ""."""
    changes = tuple(changes or ())
    if not changes or not denies(text, changes):
        return ""
    more = " and %d more" % (len(changes) - _MOST) if len(changes) > _MOST else ""
    return ("Check: the reply says that something wasn't changed, but it was. SYNAPSE read the scene before and after this turn: %s%s."
            % ("; ".join(_what(c) for c in changes[:_MOST]), more))
