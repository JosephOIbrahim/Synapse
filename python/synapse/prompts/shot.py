"""Check this shot, mark this look, what changed since. Which typed lines are ours.

No model takes part. The whole line has to be one of these wordings: a line that asks for a fix,
a render or two things at once goes on to the model, because a wrong catch costs more than a miss.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from .dive import plain

CHECK, MARK, COMPARE = "shot_check", "shot_mark", "shot_compare"
#: Asked by the panel, never typed first: a yes to a cook, to replacing a mark, to making the first one.
COOK, REPLACE, OFFER = "shot_cook", "shot_replace", "shot_offer"
ACTIONS = (CHECK, MARK, COMPARE, COOK, REPLACE, OFFER)
_LONGEST = 100


@dataclass(frozen=True)
class Found:
    action: str
    values: Mapping[str, Any] = field(default_factory=dict)


_SHOT = r"(?:this|the|my|our) shot"
#: A pronoun, an article or a day is no mark's name: "since mark it" is about something else.
_NOT_A_NAME = (r"(?!(?:it|its|this|that|these|those|them|they|the|a|an|i|we|you|he|she|me|us|him|her|my|our|your|his|their|"
               r"one|mine|ours|yesterday|today|tonight|lunch|done|left|called|named|as|was|is)(?![\w.-]))")
_NAME = _NOT_A_NAME + r"(?P<name>[A-Za-z0-9](?:[\w.-]{0,38}\w)?)"
#: A name that needs no word "mark" holds a version, as v012, lgt_v02 or sh010_v012. A node's name
#: such as sphere1 or karma1 doesn't, and neither does a release such as v22.0.
_VERSION = (r"(?P<version>(?=[\w.-]*?(?<![A-Za-z0-9])v\d+(?![A-Za-z0-9]))(?![\w.-]*\.\d)"
            r"[A-Za-z0-9](?:[\w.-]{0,38}\w)?)")
#: A name with a figure in it, for saving a look.
_FIGURED = r"(?P<figured>(?!(?:h|usd|houdini|python|py)\d)(?=[\w.-]*\d)(?!\d+\.\d)[A-Za-z0-9](?:[\w.-]{0,38}\w)?)"
_THE_MARK = (r"(?:(?:the|my|that|this) (?:last |latest |previous )?(?:mark(?:ed look)?|look i marked)|(?:the )?last mark|"
             r"(?:i|we) (?:last )?marked (?:it|this|that|the (?:look|shot)))")
#: Words that say it is a mark, with or without its name.
_MARKED = (r"(?:(?:(?:the|my) )?(?:last )?mark (?:called |named )?%s|(?:i|we) marked %s|%s)"
           % (_NAME, _NAME.replace("<name>", "<marked>"), _THE_MARK))
#: Only "since" takes a name alone: "different from box1" is about two nodes.
_SINCE = r"(?:(?:since|from|after) %s|since %s)" % (_MARKED, _VERSION)
_AGAINST = r"compare (?:this|the) (?:shot|look) (?:with|to|against) "
_WHERE = r"(?: (?:in|on|with) (?:this|the|my|our) (?:shot|scene|look))?"

_SAYS = tuple((re.compile(says, re.I), action) for says, action in (
    (r"(?:check|re-?check) %s(?: over)?(?: (?:before|for) (?:(?:i|we) render(?: it)?|(?:the )?render(?:ing)?))?" % _SHOT, CHECK),
    (r"(?:(?:do|run|give me) )?(?:a )?shot check(?: (?:on|of) %s)?" % _SHOT, CHECK),
    (r"(?:run )?(?:a )?check (?:on|of) %s" % _SHOT, CHECK),
    (r"(?:is )?(?:there )?(?:anything|something) (?:that(?:'s| is) )?wrong (?:with|in) %s" % _SHOT, CHECK),
    (r"what(?:'s| is) wrong (?:with|in) %s" % _SHOT, CHECK),
    (r"(?:mark|remember) (?:this|the|my|the current|this current) look(?: (?:as|called|named) %s)?" % _NAME, MARK),
    (r"save (?:this|the|my|the current) look as %s" % _FIGURED, MARK),
    (r"mark (?:this|the|my) (?:shot )?as %s" % _VERSION, MARK),
    # "What changed" alone is a question for the model: ours has to say since when.
    (r"what(?:'s| has| have)? changed%s %s" % (_WHERE, _SINCE), COMPARE),
    (r"what(?:'s| is) different %s" % _SINCE, COMPARE),
    (r"what(?:'s| is) new (?:since|from|after) %s" % _MARKED, COMPARE),
    (r"(?:show|list)(?: me)? (?:the changes|what(?:'s| has)? changed) %s" % _SINCE, COMPARE),
    (_AGAINST + r"(?:%s|%s)" % (_MARKED, _VERSION), COMPARE),
))
#: The commands. What follows /check is a render node, what follows the others is a mark's name.
SLASH = re.compile(r"\s*/(check|changes)(?:\s+(\S+))?\s*", re.I)


def slash(line: str) -> Found | None:
    said = SLASH.fullmatch(line or "")
    if not said:
        return None
    action = CHECK if said.group(1).lower() == "check" else COMPARE
    value = said.group(2)
    if value and action == CHECK and not value.startswith("/"):
        return None
    return Found(action, {("node" if action == CHECK else "name"): value} if value else {})


def read(line: str) -> Found | None:
    """What the line asks of us, or None: then it is somebody else's."""
    if not line or "\n" in line.strip() or len(line) > _LONGEST:
        return None
    typed = slash(line)
    if typed:
        return typed
    text = plain(line)
    if not text or re.search(r"[\"`{};,:/]", text):
        return None
    for says, action in _SAYS:
        found = says.fullmatch(text)
        if found:
            name = next((v for k, v in found.groupdict().items() if v), "")
            return Found(action, {"name": name} if name else {})
    return None


def ask_since(name: str) -> str:
    """The line to type that asks what changed since the mark ``name``. A reply never offers one that isn't ours."""
    for says in ("what changed since %s", "what changed since mark %s"):
        found = read(says % name)
        if found and found.values.get("name") == name:
            return says % name
    return "what changed since the mark"
