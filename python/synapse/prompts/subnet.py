"""Putting nodes that exist into a new subnet, by prompt. Pure text: no Qt, no hou.

The whole line has to say it. "These" is what is selected in Houdini. Nodes can also be
named, and then every name has to be one node in the network that is open.
"""
from __future__ import annotations

import re

from . import commands, words
from .world import World
from synapse.scene_recipes.names import NODE

_SUB = r"(?:sub[- ]?net(?:work)?s?)"
_A = r"(?:(?:a|an|one|its own|their own|the same|new|single|separate) )*"
_PICKED = (r"(?:(?:all )?(?:of )?(?:these|those|them|this|it)(?: (?:\w+ ){0,2}nodes?| ones?| \w+)?|"
           r"(?:(?:all|of|the|my|these|those|this|currently|current) )*(?:selected|highlighted)(?: (?:\w+ )?nodes?| ones?)?|"
           r"(?:(?:the|my|current|whole) )*selection|(?:what(?:'s| is)|everything(?: that's| that is)?|what i have|what i've got) selected)")
_NODES = r"(?:(?P<picked>%s)|(?P<listed>[\w/., &-]+?))" % _PICKED
_NAME = r"(?:,? (?:(?:and )?(?:call|name) (?:it|that)|called|named) ['\"]?(?P<name>[a-z_]\w*)['\"]?)?"
_SAYS = tuple(re.compile(p) for p in (
    r"(?:put|collapse|wrap|group|move|pack|combine|place|drop|nest|bundle|gather|turn|convert)(?: up)? %s(?: up| together)? (?:in|into|inside|inside of|to) %s%s%s" % (_NODES, _A, _SUB, _NAME),
    r"make %s (?:into )?a (?:new )?%s%s" % (_NODES, _SUB, _NAME),
    r"(?:make|create|build|add) %s%s%s (?:from|out of|with|around|of|for) %s" % (_A, _SUB, _NAME, _NODES),
    r"%s %s%s" % (_SUB, _NODES, _NAME),
    r"collapse (?:in)?to %s%s%s" % (_A, _SUB, _NAME),
))
MIGHT = re.compile(r"\b%s\b" % _SUB)


def _listed(said: str, world: World) -> "tuple[str, ...] | None":
    """The nodes a list names. None when one of them is not a node in the open network."""
    here = {}
    for known in world.things:
        home, _, own = known.path.rpartition("/")
        if known.kind == NODE:
            here[known.path.lower()] = known.path
            if home == world.network:
                here[own.lower()] = known.path
    found = []
    for part in re.split(r"\s*(?:,|&|\band\b)\s*", said):
        part = re.sub(r"^(?:the |nodes? )+| nodes?$", "", part.strip())
        if part and part not in here:
            return None
        if part:
            found.append(here[part])
    return tuple(dict.fromkeys(found)) or None


def read(line: str, world: World) -> "dict | None":
    """``nodes`` and maybe ``name``, or None. No nodes means nothing is selected."""
    low = commands.plain(line)
    if len(low) > 200:
        return None
    for says in _SAYS:
        hit = says.fullmatch(low)
        if not hit:
            continue
        given = hit.groupdict()
        nodes = _listed(given["listed"], world) if given.get("listed") else tuple(world.selection)
        if nodes is None:
            continue
        values = {"nodes": nodes}
        if given.get("name"):                       # Houdini names keep their capitals
            values["name"] = re.findall(r"\b%s\b" % re.escape(given["name"]), words.norm(line), re.I)[-1]
        return values
    return None
