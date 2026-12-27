"""Whether the artist asked for something else to be shown.

One node in a network is on display, and it shows what is wired into it. A new node beside the
chain that takes the display hides everything the artist had, and the reply says "done".
``may_move`` is True when the words ask for a view, a branch of its own or a replacement; then a
new node may take the display wherever it sits (server/wiring.py, ``hides``).
"""
from __future__ import annotations

import re

_VIEW = re.compile(
    r"\b(?:display|view(?:ing)?|render|blue)\s+flags?\b|\b(?:show|let)\s+me\b(?!\s+know)|\b(?:display|preview|isolate|solo)\b"
    r"|\blook\s+at\b|\bon\s+display\b|\bwhat\s+(?:it|that|this)\s+looks\s+like\b", re.I)
_APART = re.compile(
    r"\b(?:separate(?:ly)?|unconnected|disconnected|unwired|loose|stand-?alone|alternat\w+|variants?|variations?|versions?|"
    r"branch(?:es)?|side\s+by\s+side|from\s+scratch|start\s+over|compare|test)\b"
    r"|\b(?:on|by)\s+its\s+own\b|\b(?:don[\u2019']?t|do\s+not|without)\s+(?:wir|connect|hook)\w*", re.I)
_INSTEAD = re.compile(r"\b(?:instead|replac\w+|swap\w*|switch\w*|rather\s+than|get\s+rid)\b", re.I)
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")


def may_move(request) -> bool:
    text = _CONTEXT.sub("", request or "")
    return any(p.search(text) for p in (_VIEW, _APART, _INSTEAD))
