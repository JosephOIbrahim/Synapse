"""Whether the artist asked for a link to go.

A setting that follows a control holds an expression. ``mode: "replace"`` clears it, and no
SYNAPSE tool writes an expression back. The small model reads "refused unless mode says how" and
sends the write again with "replace", so a leg that followed the table's height stops following
it and the reply says "done". Whether a link goes is the artist's call, so it is read from their
words: ``may_go`` is True when they ask for it, or say yes to a question about it.
"""
from __future__ import annotations

import re

_LINK = (r"(?:links?|linked|expressions?|references?|channels?|ch\(\)|drivers?|driven|connections?|"
         r"follow(?:s|ing|ed)?|tied|parent(?:ed|ing)?|procedural)")
_REMOVE = (r"(?:break|remove|delete|cut|drop|kill|clear|lose|strip|sever|wipe|overwrite|replace|bake|disconnect|"
           r"get\s+rid\s+of|do(?:es)?n[\u2019']?t\s+need|no\s+longer|not?|stop(?:s|ped)?|without|instead\s+of|"
           r"regardless\s+of|never\s+mind|forget|ignore)")
_KEEP = re.compile(r"\b(?:do\s*n[\u2019']?o?t|don[\u2019']?t|never|without)\s+(?:\w+\s+){0,2}?"
                   r"(?:break|breaking|remove|removing|delete|deleting|cut|cutting|drop|dropping|kill|killing|clear|clearing|"
                   r"lose|losing|touch|touching|overwrite|overwriting|replace|replacing|override|overriding|unlink|unlinking|"
                   r"detach|detaching|hard-?cod\w+)\b|\b(?:keep|leave|preserve)\b[^.;!?]{0,40}\b" + _LINK + r"\b", re.I)
_ASKED = re.compile(
    r"\b" + _REMOVE + r"\b[^.;!?]{0,30}?\b" + _LINK + r"(?!\w)"
    r"|\b(?:unlink|detach|decouple|hard-?cod\w*|override|independent(?:ly)?|un-?follow|stand-?alone)\b"
    r"|\b(?:on|of)\s+its\s+own\b", re.I)
_YES = re.compile(r"^\W*(?:yes|yep|yeah|sure|ok(?:ay)?|please\s+do|do\s+(?:it|that|so)|go\s+ahead|go\s+for\s+it|"
                  r"fine|that[\u2019']?s\s+(?:fine|ok(?:ay)?))\b", re.I)


def asks(text) -> bool:
    """The words ask for a link to be taken off."""
    return any(_ASKED.search(part) and not _KEEP.search(part) for part in re.split(r"(?<=[.;!?])\s+|\n+", text or ""))


def may_go(request, reply_before="") -> bool:
    """``reply_before`` is SYNAPSE's reply right before the request."""
    if asks(request):
        return True
    return bool(_YES.match(request or "") and not _KEEP.search(request)
                and "?" in (reply_before or "") and asks(reply_before))
