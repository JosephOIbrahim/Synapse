"""A reply that says nothing was changed, under a turn that did change the scene.

A model that had one write refused and the next one go through told the artist that the camera was where it had been.
The list of changes below it was right, and nothing pointed at the contradiction. Text only, no Qt and no hou: what
changed comes from the two readings of the scene (scene_recipes/panel_turn.py).

Only a sentence about everything counts ("Nothing was changed.", "No changes were made to the scene."), or one about a node
that did change ("shot_cam remains at its original position"). "Nothing else was changed" and "Nothing in /obj was
changed" can be true beside a change, so they count for nothing.
"""
from __future__ import annotations

import re

from synapse.panel.change_claims import _plain

_SCENE = r"(?:\s+(?:in|to|on)\s+(?:the|your|this)\s+(?:current\s+)?(?:scene|stage|network|file|project|setup))?"
_DONE = r"(?:changed|modified|altered|edited|updated|moved|touched|applied|adjusted)"
#: What may follow and still leave the sentence about everything: an end, a reason or a next clause.
_END = _SCENE + r"(?:\s+(?:this\s+(?:time|turn)|yet|so\s+far|at\s+all|because|since|as|so)\b.*)?\s*(?:$|[.!;:,(\u2013\u2014-])"
_ALL = re.compile(
    r"^\W*(?:(?:so|however|unfortunately|therefore|note that|sorry|this means(?: that)?|as a result|the \w+(?: \w+){0,6} failed)\b[\s,]*(?:(?:and|so)\s+)?)*"
    r"(?:nothing\s+(?:was|has\s+been|got|is)\s+(?:actually\s+)?" + _DONE + r"|nothing\s+(?:has\s+)?changed"
    r"|no\s+(?:changes?|edits?|modifications?)\s+(?:was|were|has\s+been|have\s+been|got)\s+(?:actually\s+)?(?:made|applied|saved)"
    r"|(?:I|we)\s+(?:did\s+not|didn't|have\s+not|haven't)\s+(?:actually\s+)?(?:change[d]?|modif(?:y|ied)|edit(?:ed)?|touch(?:ed)?|alter(?:ed)?)\s+anything"
    r"|(?:I|we)\s+(?:made|have\s+made|'ve\s+made)\s+no\s+(?:changes?|edits?)"
    r"|(?:the|your)\s+(?:scene|stage|file)\s+(?:is|was|remains?|stays?|has\s+been\s+left)\s+(?:\w+\s+)?(?:unchanged|untouched|as\s+it\s+was|the\s+same))" + _END, re.I)
#: Said of one node, right after its name.
_STAYED = re.compile(r"^(?:'s\s+position)?\s+(?:node\s+|camera\s+|light\s+)?(?:(?:is|was|remains?|stays?|stayed|remained|has\s+been\s+left)\s+(?:\w+\s+)?(?:at|in)\s+(?:its|the)\s+"
                     r"(?:original|old|previous|same|starting|initial)\s+(?:position|place|location|spot)|(?:was\s+not|wasn't|has\s+not|hasn't|did\s+not|didn't)\s+(?:been\s+)?moved?\b)", re.I)
_SAME = re.compile(r"^\s+(?:node\s+|camera\s+|light\s+)?(?:(?:is|was|remains?|stays?|stayed|remained)\s+(?:unchanged|untouched|as\s+it\s+was)"
                   r"|(?:was\s+not|wasn't|has\s+not\s+been|hasn't\s+been)\s+(?:changed|modified|edited|updated|touched))\s*(?:$|[.!;:,(])", re.I)
#: The words are about another moment, or about what would be.
_NOT_NOW = re.compile(r"\b(?:if|until|unless|would|before|earlier|previous(?:ly)?|last\s+(?:time|turn)|at\s+first|first\s+(?:try|attempt|call)|initially|except|only|apart|besides|other\s+than)\b", re.I)
_PLACE = re.compile(r"\A(?:t[xyz]?|translate\w*|xn__xformOp\w*)\b", re.I)
_MOST = 3


def _sentences(text: str) -> list:
    return [s.strip() for s in re.split(r"(?<=[.!?;])\s+|\n+", _plain(text or "")) if s.strip()]


def denies(text: str, changes) -> bool:
    """The reply says that nothing was changed, or that a changed node wasn't."""
    from synapse.panel.change_claims import change_claims
    sentences = _sentences(text)
    parms = [c for c in changes if c.kind == "parm"]
    for at, sentence in enumerate(sentences):
        if sentence.endswith("?") or _NOT_NOW.search(sentence):
            continue
        after = " ".join(sentences[at + 1:])
        if any(strength == "said" for strength, _, _ in change_claims(after)):
            continue                    # "Nothing was changed by that call. I then set tx to 1.15."
        if _ALL.search(sentence):
            return True
        for change in parms:
            name = re.escape(change.path.rsplit("/", 1)[-1])
            for found in re.finditer(r"(?<![\w])%s(?![\w/])" % name, sentence):
                rest = sentence[found.end():]
                if _SAME.match(rest) or (_PLACE.match(change.detail or "") and _STAYED.match(rest)):
                    return True
    return False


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
