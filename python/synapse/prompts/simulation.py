"""Asking for one of the small simulations SYNAPSE can build. Pure text: no Qt, no hou.

The whole line has to ask for it. "A sand pile material" and "how do I make a sand
pile?" are for the model.
"""
from __future__ import annotations

import re

from . import commands

_ASK = r"(?:(?:i (?:want|need)(?: you)? to )?(?:make|build|create|add|set up|simulate)(?: me)?|drop) "
_WANT = r"(?:give me|i want|i need) "       # "i want jelly" may be lunch: the simulation has to be named
_A = r"(?:(?:a|an|some|small|little|simple|quick|new|mpm) )*"
_NAMED = r" (?:mpm )?(?:sim|simulation|setup)"
_SIM = "(?:%s)?" % _NAMED
_SOFT = r"(?:soft[- ]?body|jello|jelly)"
_SAYS = {
    which: re.compile("%s%s%s%s|%s%s%s%s" % (_ASK, _A, what, _SIM, _WANT, _A, what, _NAMED))
    for which, what in (("sand_pile", r"(?:sand ?pile|pile of sand)"),
                        ("jello_drop", _SOFT + r"(?: (?:cube|block))?(?: drop(?:ping)?)?"))
}


def read(line: str) -> "str | None":
    said = commands.plain(line)
    return next((which for which, says in _SAYS.items() if says.fullmatch(said)), None)
