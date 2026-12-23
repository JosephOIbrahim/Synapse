"""Saved networks by prompt: find one, save the selection, insert one.

The whole line has to fit, as with ``commands``. Saving and inserting always ask first:
saving writes to the library, and inserting brings in files the artist should see listed.
"""
from __future__ import annotations

import re

from . import commands, words
from .world import World

FIND, SAVE, INSERT = "network_find", "network_save", "network_insert"

_KEPT = r"(?:networks?|recipes?|setups?)"
_PICKED = r"(?:selection|selected(?: (?:nodes?|network|setup|rig))?|nodes|network|setup|(?:light )?rig|chain)"
_SAVE = re.compile(
    r"(?:save|store|keep) (?:(?:the|this|these|my) )?" + _PICKED + r"(?: (?:to|in|into) (?:the |my )?(?:library|saved networks))?"
    r"(?: (?:as|called|named)(?: (?:a )?(?:saved )?(?:network|recipe|setup) (?:called|named))? (?P<name>.+?))?(?: tagged (?:with |as )?(?P<tags>.+))?")
_AGAIN = re.compile(r"(?:save|store) (?:(?:this|the selection|it) as )?(?:a )?new version of (?:the |my )?(?:saved " + _KEPT + r" )?(?P<name>.+)")
_INSERT = re.compile(
    r"(?P<verb>insert|load|bring in|drop in|pull in|place|reuse|add|use) (?:(?:the|my|our|a) )?(?P<kept>saved (?:" + _KEPT + r" )?)?"
    r"(?:" + _KEPT + r" )?(?:called |named )?(?P<name>.*?)(?: " + _KEPT + r")?(?: (?:here|again|(?:in|into|to|on) (?:the |this |my )?(?:scene|stage)))?")
_FIND = re.compile(r"(?:find|search|look for|look up|list|show)(?: me)? (?:(?:the|my|our|all) )*saved " + _KEPT +
                   r" (?:for|with|about|tagged|called|named|that have|matching) (?P<name>.+)")
#: A name is words, not a path or a scene file.
_NAME = re.compile(r"[^\W_][\w \-]{0,59}")

#: Lines that may need the library read.
MIGHT = re.compile(r"\b(?:save|store|keep|insert|load|bring in|drop in|pull in|place|reuse)\b|\bsaved\b")


def _typed(line: str, low: str | None) -> str | None:
    """The name as it was typed, or None when it can't be one."""
    low = (low or "").strip(" '\"")
    if not _NAME.fullmatch(low):
        return None
    said = words.norm(line)
    at = said.lower().rfind(low)
    return said[at:at + len(low)] if at >= 0 else low


def _named(low: str, world: World) -> tuple[str, ...]:
    """Saved networks with this name, or with all of these words in it."""
    low = low.strip(" '\"")
    same = tuple(name for name in world.saved if name.lower() == low)
    said = set(re.findall(r"\w+", low))
    return same or tuple(name for name in world.saved if said and said <= set(re.findall(r"\w+", name.lower())))


def read(line: str, world: World):
    """``(action, values, asks, options)`` or None."""
    low = commands.plain(line)
    if not low or len(low) > 160:
        return None
    hit = _FIND.fullmatch(low)
    if hit:
        return FIND, {"words": hit["name"].strip(" '\"")}, None, ()
    hit = _AGAIN.fullmatch(low)
    if hit:
        near = _named(hit["name"], world)
        if len(near) == 1:
            return SAVE, {"name": near[0], "nodes": world.selection}, None, ()
        return (SAVE, {"nodes": world.selection}, "name", near[:9]) if near else None
    hit = _SAVE.fullmatch(low)
    if hit:
        values = {"nodes": world.selection}
        if hit["tags"]:
            values["tags"] = tuple(t for t in re.split(r"\s*(?:,|\band\b)\s*", hit["tags"].strip(" '\"")) if t)
        if hit["name"]:
            name = _typed(line, hit["name"])
            return (SAVE, {**values, "name": name}, None, ()) if name else None
        return (SAVE, values, "name", ()) if "select" in low else None
    hit = _INSERT.fullmatch(low)
    if not hit or hit["verb"] in ("add", "use") and not hit["kept"]:
        return None
    if not hit["name"]:
        return (INSERT, {}, "saved", tuple(world.saved)[:9]) if hit["kept"] and world.saved else None
    near = _named(hit["name"], world)
    if len(near) == 1 and (hit["kept"] or near[0].lower() == hit["name"].strip(" '\"")):
        return INSERT, {"saved": near[0]}, None, ()
    return (INSERT, {}, "saved", near[:9]) if near and hit["kept"] else None
