"""Asking for one of the small simulations SYNAPSE can build. Pure text: no Qt, no hou.

The whole line has to ask for it. "A sand pile material" and "how do I make a sand
pile?" are for the model.
"""
from __future__ import annotations

import re

from . import commands

_ASK = r"(?:(?:make|build|create|add|give me|set up|simulate|i want|i need)(?: me)?|drop) "
_A = r"(?:(?:a|an|some|small|little|simple|quick|new|mpm) )*"
_SIM = r"(?: (?:mpm )?(?:sim|simulation|setup))?"
_SOFT = r"(?:soft[- ]?body|jello|jelly)"
_SAYS = {
    "sand_pile": re.compile(_ASK + _A + r"(?:sand ?pile|pile of sand)" + _SIM),
    "jello_drop": re.compile(_ASK + _A + _SOFT + r"(?: (?:cube|block))?(?: drop(?:ping)?)?" + _SIM),
}


def read(line: str) -> "str | None":
    said = commands.plain(line)
    return next((which for which, says in _SAYS.items() if says.fullmatch(said)), None)
