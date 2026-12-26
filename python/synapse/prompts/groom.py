"""Asking for fur on the selected mesh, or a check of the selected groom. Pure text: no Qt, no hou.

The whole line has to ask for it. "How do I add fur?", "make a fur material", "add fur to
box1" and "make the fur longer" are for the model. Nothing is read here until the setup
has passed in Houdini (``synapse.groom.PROVEN_IN_HOUDINI``).
"""
from __future__ import annotations

import re

from synapse import groom

from . import commands, words

_THING = r"(?:mesh|object|geo|geometry|model)"
_TARGET = (r"(?:this|that|(?:the |my )?selection|(?:this|that|the|my)(?: selected)? %s|"
           r"(?:the |my )?selected (?:%s|one|thing))" % (_THING, _THING))
_BUILD = re.compile(
    r"(?:add|put|make|grow|create|build|generate) (?:some |a )?fur(?: (?:to|on|onto|for) {t})?|"
    r"(?:give me|i want|i need) (?:some )?fur (?:to|on|onto|for) {t}|"
    r"(?:give {t}|give me) (?:some )?fur (?:to|on) {t}|give {t} (?:some )?fur|"
    r"fur {t}|cover {t} (?:in|with) fur|make {t} furry".format(t=_TARGET))
_CHECK = re.compile(
    r"(?:check|inspect) (?:(?:this|that|the|my)(?: selected)? |selected )?(?:groom|fur|hair)|"
    r"(?:run (?:a |the )?)?(?:groom|fur) check")
#: "Can I add fur to this?" asks whether, not for it. "Can you" asks for it.
_WHETHER = re.compile(r"\W*(?:(?:hey|hi|ok|okay|so|and|now|synapse|please|pls)[ ,]+)*(?:can|could) (?:i|we)\b")

#: The Commands list's rows: title, what a picked row sends, what it says.
_ROWS = (("Fur on mesh", "add fur to this", "Short fur on the selected mesh, in its own object."),
         ("Groom check", "check this groom", "Reads the selected groom and changes nothing."))


def rows() -> tuple:
    return _ROWS if groom.PROVEN_IN_HOUDINI else ()


def read(line: str) -> "str | None":
    """The action the whole line asks for, "fur_setup" or "groom_check", else None."""
    if not groom.PROVEN_IN_HOUDINI:
        return None
    low = words.norm(line).lower().strip()
    if _WHETHER.match(low) or (low.endswith("?") and not re.search(r"\b(?:can|could|would|will) you\b", low)):
        return None
    said = commands.plain(line)
    if _BUILD.fullmatch(said):
        return "fur_setup"
    return "groom_check" if _CHECK.fullmatch(said) else None
