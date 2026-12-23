"""The picture check by prompt: on, off, whether it is on, and what it saw last.

The whole line has to fit, as with ``commands``. A path is taken from the line as it was
typed, since ``words.norm`` rewrites what looks like shorthand.
"""
from __future__ import annotations

import re

from . import commands

ON, OFF, STATUS, LAST = "sight_on", "sight_off", "sight_status", "sight_last"

_NAME = r"(?:the )?(?:sight|(?:picture|viewport|before[ -]and[ -]after)(?: (?:check|checks|comparison|comparisons|pictures?))?)"
_PATH = re.compile(r"""\s+(?:using|with|from)\s+(?P<q>["']?)(?P<path>(?:[A-Za-z]:[\\/]|/|~/|\\\\).+?)(?P=q)[\s.!?]*$""")
_ON = re.compile(r"(?:turn|switch) on %s|(?:turn|switch) %s on|enable %s" % (_NAME, _NAME, _NAME))
_OFF = re.compile(r"(?:turn|switch) off %s|(?:turn|switch) %s off|disable %s" % (_NAME, _NAME, _NAME))
_STATUS = re.compile(r"is %s (?:on|off|working|running)|%s status" % (_NAME, _NAME))
_SEEN = r"(?:in )?(?:the |my |this )?(?:picture|image|view|viewport)"
_LAST = re.compile(r"what (?:(?:did )?(?:that|it|you) )?(?:changed?|looks different|is different) %s"
                   r"|what did (?:that|it|you|the last (?:change|prompt)) (?:change|do) (?:in|to) %s"
                   r"|(?:show|show me|give me|open) (?:the )?before[ -]and[ -]after(?: pictures?)?" % (_SEEN, _SEEN))

MIGHT = re.compile(r"\b(?:sight|picture|image|view|viewport)\b|\bbefore[ -]and[ -]after\b", re.I)


def read(line: str):
    """``(action, values)`` or None."""
    path = _PATH.search(line or "")
    low = commands.plain(line[:path.start()] if path else line)
    if not low or len(low) > 90:
        return None
    if _ON.fullmatch(low):
        return ON, {"python": path["path"].strip()} if path else {}
    if path:
        return None
    return next(((action, {}) for says, action in ((_OFF, OFF), (_STATUS, STATUS), (_LAST, LAST))
                 if says.fullmatch(low)), None)
