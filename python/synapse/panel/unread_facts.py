"""Does a reply describe the artist's scene when SYNAPSE did not look at it?

``claim_check`` compares a reply with the calls behind it. A reply with no call
behind it that says how the scene is ("/stage/key has an intensity of 3") gave
it nothing to compare, so it said nothing. This finds those replies. The label
says only that nothing was read; the fact may still be right.

Text only: no tools, no Qt, no hou. When a sentence can be read two ways the
answer is no: a label on every reply is a label nobody reads.
"""
from __future__ import annotations

import re

from synapse.panel.change_claims import _HYPOTHETICAL, _NUMBER, _OFFER, _plain

UNREAD_NOTE = ("\n\nNot checked: SYNAPSE did not read the scene for this reply. "
               "Ask it to look before relying on what it says about your nodes.")

_PATH = re.compile(r"(?<![\w/.:])/(?:stage|obj|mat|out|img|shop|tasks|ch)\b(?:/[\w.-]*\w)*")
_IS = re.compile(r"\b(?:is|are|has|have|reads?|contains?|holds?|uses?|sits?|points?|feeds?|"
                 r"there(?:'s| is| are))\b|'s\s+(?:set|on|off)\b", re.I)
_YOURS = re.compile(
    r"\b(?!this\s+setup\s+(?:is|uses)\b)(?:your|the current|this)\s+(?:scene|stage|network|setup|render settings)\s+"
    r"(?:(?:currently|now|already)\s+)?(?:has|contains|holds|uses|is|includes)\b"
    r"|\bthere(?:'s| is| are)\s+(?:currently\s+)?(?:\w+\s+){1,4}(?:in|on)\s+(?:your|the current|this)\s+"
    r"(?:scene|stage|network)\b", re.I)
# How to do it, or how Houdini works, or that it does not know.
_NOT_A_FACT = re.compile(
    r"^\W*(?:\d+[.)]\s*)?(?:go|open|select|set|create|add|use|check|look|click|press|connect|make|try|"
    r"put|type|drop|wire|dive|find|note)\b"
    r"|\b(?:for example|such as|let's say|typically|usually|by default|you need|you want|"
    r"make sure|I (?:need|have) to (?:look|check|read)|I'm about to|haven't|have not|don't know|"
    r"not sure|didn't|did not|can't|cannot)\b|\be\.g\.", re.I)


def states_unread_facts(reply: str, scene_lines: str = "") -> bool:
    """True when ``reply`` says how something in the scene is. ``scene_lines``
    is what the panel read when the request was sent: repeating it is no guess."""
    known = set(_PATH.findall(scene_lines or "")) | {"/stage", "/obj"}
    numbers = set(_NUMBER.findall(scene_lines or ""))
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", _plain(reply or "")):
        sentence = sentence.strip()
        if (not sentence or sentence.endswith("?") or _HYPOTHETICAL.search(sentence)
                or _NOT_A_FACT.search(sentence) or _OFFER.search(sentence)):
            continue
        paths = _PATH.findall(sentence)
        rest = _PATH.sub(" ", sentence)
        if paths and set(paths) <= known and set(_NUMBER.findall(rest)) <= numbers and re.search(
                r"\b(?:selected|selection|current (?:network|node)|viewing|open|(?:LOP|SOP|object) network|you(?:'re| are) (?:in|at|inside))\b",
                rest, re.I):
            continue        # "You are in /stage with /stage/key selected"
        if _YOURS.search(sentence) or (paths and _IS.search(sentence)):
            return True
    return False
