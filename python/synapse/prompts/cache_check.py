"""Is a cache up to date? The one question that is answered by reading what feeds the cache.

The whole line has to fit, as with ``commands``; every other wording is the model's. A name or
a path has to be a File Cache node of this scene. A line that names anything else is passed on,
so the reply is never about another cache than the one that was meant.
"""
from __future__ import annotations

import re

from . import commands
from .world import World

ACTION = "cache_check"

_CACHE = r"(?:(?:file|sim|simulation)[ -]?)?caches?"
_THESE = r"(?:this|that|these|those|(?:the |my )?(?:selected|current))"
_ALL = r"(?:the |my |our |(?:all|any|each|every)(?: one)?(?: of)?(?: the| my| our| these| those)? )"
_ABOUT = r"(?:(?P<near>%s %s)|(?P<all>%s?%s)|(?:%s? ?%s (?:on|at|in|from) )?(?:the )?(?P<name>[\w./-]*\w)(?: %s| node)?)" % (
    _THESE, _CACHE, _ALL, _CACHE, _ALL, _CACHE, _CACHE)
_STATE = r"(?:up[ -]to[ -]date|out[ -]of[ -]date|outdated|stale)"
_STILL = r"still (?:valid|good|current|ok|okay)"
_SCENE = r"(?: with (?:the |my |this )?(?:scene|sim|simulation|network))?"
_IS = r"(?:(?:still )?%s|%s)(?: still)?%s" % (_STATE, _STILL, _SCENE)
_MATCH = r"(?:still )?(?:match|matches) (?:the |my |this )?(?:scene|sim|simulation|network)"
_LEAD = r"(?:(?:check|see|verify|tell me|let me know) (?:if|whether) )"

_ASKS = tuple(re.compile(says) for says in (
    r"(?:is|are) %s %s" % (_ABOUT, _IS),
    r"(?:does|do) %s %s" % (_ABOUT, _MATCH),
    r"%s%s (?:(?:is|are) %s|%s)" % (_LEAD, _ABOUT, _IS, _MATCH),
    r"(?:which|what) (?:of (?:the |my |these )?)?(?P<all>%s) are %s" % (_CACHE, _IS)))
#: Without a verb it is a question only when it ends as one.
_SHORT = re.compile(r"%s (?:still )?%s" % (_ABOUT, _STATE))
_ENDS_AS_ONE = re.compile(r"\?[\s?!.]*$")

MIGHT = re.compile(r"\b(?:%s|%s|%s)\b" % (_STATE, _STILL, _MATCH))


def _named(name: str, caches: tuple) -> tuple:
    if "/" in name:
        return tuple(p for p in caches if p.lower() == name)
    return tuple(p for p in caches if p.rpartition("/")[2].lower() == name)


def read(line: str, world: World):
    """``{"nodes": (path, ...)}`` for the caches to check, or None."""
    low = commands.plain(line)
    if not low or len(low) > 200 or "\n" in line.strip() or not world.caches:
        return None
    asks = (*_ASKS, _SHORT) if _ENDS_AS_ONE.search(line) else _ASKS
    found = next((m for m in (says.fullmatch(low) for says in asks) if m), None)
    if not found:
        return None
    about = found.groupdict()
    if about.get("name"):
        nodes = _named(about["name"], world.caches)
        return {"nodes": nodes} if nodes else None
    nodes = world.caches
    if about.get("near"):
        nodes = tuple(p for p in world.caches if p in world.selection) or nodes
    values = {"nodes": nodes}
    if not world.read and nodes == world.caches:
        values["partly"] = True                     # there may be caches nobody saw
    return values
