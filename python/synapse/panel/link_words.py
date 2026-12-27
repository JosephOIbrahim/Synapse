"""Whether the artist asked for a link to go.

A setting that follows a control holds an expression. ``mode: "replace"`` clears it, and no
SYNAPSE tool writes an expression back. The small model reads "refused unless mode says how" and
sends the write again with "replace", so a leg that followed the table's height stops following
it and the reply says "done". Whether a link goes is the artist's call, so it is read from their
words: ``may_go`` is True when they ask for it, say yes to a question about it, or pick the
answer that takes the link off ("1", "the first one", "break it").
"""
from __future__ import annotations

import re

_LINK = (r"(?:links?|linked|expressions?|references?|channels?|ch\(\)|drivers?|driven|connections?|"
         r"follow(?:s|ing|ed)?|tied|parent(?:ed|ing)?|procedural)")
_REMOVE = (r"(?:nuke|axe|break|remove|delete|cut|drop|kill|clear|lose|strip|sever|wipe|overwrite|replace|bake|disconnect|"
           r"get\s+rid\s+of|do(?:es)?n[\u2019']?t\s+need|no\s+longer|not?|stop(?:s|ped)?|without|instead\s+of|"
           r"regardless\s+of|never\s+mind|forget|ignore)")
_KEEP = re.compile(r"\b(?:do\s*n[\u2019']?o?t|don[\u2019']?t|never|without)\s+(?:\w+\s+){0,2}?"
                   r"(?:break|breaking|remove|removing|delete|deleting|cut|cutting|drop|dropping|kill|killing|clear|clearing|"
                   r"lose|losing|touch|touching|overwrite|overwriting|replace|replacing|override|overriding|unlink|unlinking|"
                   r"detach|detaching|hard-?cod\w+)\b|\b(?:keep|leave|preserve)\b[^.;!?]{0,40}\b" + _LINK + r"\b", re.I)
_ASKED = re.compile(
    r"\b" + _REMOVE + r"\b[^.;!?]{0,30}?\b" + _LINK + r"(?!\w)"
    r"|\b(?:unlink|detach|decouple|unhook|hard-?cod\w*|override|independent(?:ly)?|un-?follow|stand-?alone)\b"
    r"|\b(?:on|of)\s+its\s+own\b", re.I)
_YES = re.compile(r"^\W*(?:y|yup|yes|yep|yeah|sure|ok(?:ay)?|please\s+do|do\s+(?:it|that|so)|go\s+ahead|go\s+for\s+it|"
                  r"fine|that[\u2019']?s\s+(?:fine|ok(?:ay)?))\b", re.I)


def asks(text) -> bool:
    """The words ask for a link to be taken off."""
    return any(_ASKED.search(part) and not _KEEP.search(part) for part in re.split(r"(?<=[.;!?])\s+|\n+", text or ""))


_MARK = r"(?:[1-4]|[a-dxy]|i{1,3})"
_NUMBERED = re.compile(r"(?:^|(?<=[\s:;,|(]))(?:option\s+)?\**(" + _MARK + r")(?:[.):]\**\s+|\**\s*\|\s*)(\S.*?)"
                       r"(?=$|[\s,;]+(?:or\s+)?\(?\**" + _MARK + r"[.)]\**\s)", re.M | re.I)
_BULLET = re.compile(r"^\s*[-*\u2022]\s+(\S.*)$", re.M)
_NTH = {"first": 0, "1st": 0, "former": 0, "second": 1, "2nd": 1, "latter": 1, "third": 2, "3rd": 2, "fourth": 3, "top": 0, "last": -1, "bottom": -1}
#: The reply waits for an answer, with a question mark or without.
_WAITS = re.compile(r"\?|\b(?:tell\s+me|let\s+me\s+know|pick|choose|which)\b", re.I)
_I_COULD = re.compile(r"\bi\s+(?:can|could)\b(?!n)", re.I)
_PICK = re.compile(
    r"^\W*(?:yes|yep|yeah|ok(?:ay)?|please|let[\u2019']?s|i[\u2019']?d\s+(?:like|say|take)|go(?:\s+(?:with|for))?|do|take|\s|,)*"
    r"(?:the\s+)?(?:(?:option|number|choice|answer|no\.?)\s*)?[#(]?(?P<which>" + "|".join(_NTH) + r"|\d|[a-dxy]|i{1,3})"
    r"(?:\s+(?:one|option|choice))?(?:\s*(?:please|thanks|thx|thank\s+you))?\s*(?:$|[!)]|[.,;:](?!\d))", re.I)
#: In one answer that SYNAPSE offers, "removing the expression" says what the answer does.
_TAKES_OFF = re.compile(r"\b(?:break|remov|delet|cut|drop|clear|los|sever|strip|overwrit|replac|disconnect|unlink|unhook)\w*\b[^.;!?]{0,30}?\b"
                        + _LINK + r"(?!\w)|\b(?:unlink|unhook|hard-?cod|detach)\w*|" + _LINK + r"\s+(?:is\s+)?(?:removed|gone|broken|cut|deleted)\b", re.I)
_HOLDS_ON = re.compile(r"\b(?:keep\w*|preserv\w*|without|instead\s+of|rather\s+than)\b", re.I)
#: "Break it", said to a question about a link.
_IT = re.compile(
    r"^\W*(?:(?:y|yes|yep|yup|yeah|nah|no|ok(?:ay)?|sure|please|just|go\s+with|go\s+ahead(?:\s+and)?|you\s+can)\W+)*"
    r"(?:(?:break|remove|delete|cut|drop|kill|clear|lose|strip|unlink|unhook|disconnect|detach|decouple|overwrite|override|replace|nuke|"
    r"(?:break|remov|delet|cutt|dropp|unlink|overwrit|replac)ing)(?:\s+(?:it|that|this)\b|\W*$)"
    r"|(?:set|write|put|make)\s+(?:it|that|this)\b[^.;!?]{0,20}\b(?:directly|anyway|fixed|static|straight\s+in|by\s+hand)\b)", re.I)
#: A yes that goes on to name the other way.
_THE_OTHER = re.compile(r"\b(?:the\s+other|(?:change|adjust|modify)\s+(?!it\b|that\b|this\b)|upstream|control|driver|instead\b)", re.I)


def _offered(reply):
    """[(number or letter, text)] of the answers that ``reply`` offers, in its order."""
    marked = [(mark.lower(), text) for mark, text in _NUMBERED.findall(reply)]
    if marked:
        return marked
    plain = _BULLET.findall(reply)
    if len(plain) < 2:
        parts = re.split(r"(?<=[.!?])\s+|\n+", re.sub(r"\byes\s+or\s+no\b", "", reply, flags=re.I))
        said = [part for part in parts if _I_COULD.search(part)] or [p for p in parts if p.rstrip().endswith("?")][-1:]
        plain = [text for part in said for text in re.split(r",?\s+or\s+", part, flags=re.I)]
        plain = [text for text in plain if text.strip(" ,.") and not text.strip().lower() == "or"]
    return [("", text) for text in plain]


def _takes_off(answer) -> bool:
    return bool(_TAKES_OFF.search(answer) and not _HOLDS_ON.search(answer))


def _plain(text):
    return " ".join(re.findall(r"\w+", text.lower()))


def _picked(request, offered):
    """The offered answer that the request picks, "" when it picks one that isn't there, else None."""
    pick = _PICK.match(request)
    if not pick:
        # "Just this node", in the words of one answer and of no other.
        words = _plain(re.split(r"[,;.]\s", request)[0])
        holds = [text for _mark, text in offered if words and f" {words} " in f" {_plain(text)} "]
        return holds[0] if len(holds) == 1 and len(offered) > 1 and not _YES.match(request) else None
    which = pick.group("which").lower()
    if which not in _NTH:
        return next((text for mark, text in offered if mark == which), None if which == "y" else "")
    at = _NTH[which] + (len(offered) if _NTH[which] < 0 else 0)
    return offered[at][1] if 0 <= at < len(offered) and (which != "latter" or len(offered) == 2) else ""


def may_go(request, reply_before="") -> bool:
    """``reply_before`` is SYNAPSE's reply right before the request."""
    request, reply = request or "", reply_before or ""
    if asks(request):
        return True
    offered = _offered(reply)
    if not (_WAITS.search(reply) or len(offered) > 1) or _KEEP.search(request) or not (
            asks(reply) or _TAKES_OFF.search(reply)):
        return False
    picked = _picked(request, offered)
    if picked is not None:
        return _takes_off(picked)
    if _IT.match(request):
        return True
    # "Yes" to "break it, or change the control?" doesn't say which of the two.
    return bool(_YES.match(request) and not _THE_OTHER.search(request)
                and (len(offered) < 2 or all(_takes_off(text) for _mark, text in offered)))
