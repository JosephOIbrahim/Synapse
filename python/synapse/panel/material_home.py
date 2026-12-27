"""A question about a material, asked while the network editor stands somewhere else than the stage.

The model looks where the editor is. In /obj there is no material to find, so "why won't my material assign?" got
"please go to /stage" for an answer (seen in 22.0.508), though from /stage the cause was named at once. So the scene's
materials are looked at first, and what is seen, or else where they are, goes on the scene lines the model gets.

Read only, and it never cooks: a stage that has not cooked is said to be so.
"""
from __future__ import annotations

import logging
import re
from typing import Any, List

from synapse.panel import read_first

logger = logging.getLogger(__name__)

_FACTS, _CHARS, _NAMES = 3, 900, 4
_MATERIAL = re.compile(r"\b(?:materials?|shaders?|mtlx|materialx|assign(?:s|ed|ing|ments?)?)\b", re.I)


def about_a_material(request: str) -> bool:
    text = read_first._CONTEXT.sub("", request or "")
    return bool(_MATERIAL.search(text)) and read_first.wants_a_reading(request)


def _on_a_stage(node: Any) -> bool:
    """The network is a Solaris one, or inside it, as a Material Library is."""
    from synapse.dive import trace, walk
    while node is not None:
        if walk.category(node) == "Lop" or trace._is_lop_network(node):
            return True
        node = walk.ask(node, "parent")
    return False


def _seen(node: Any) -> List[str]:
    """What a Material Library or an Assign Material doesn't do, as far as its flags and the held stage show."""
    from synapse.dive import material_entries as entries, walk
    if walk.bypassed(node):
        return ["%s is bypassed" % node.path()]
    said = entries.fact(node)
    if said:
        return [said]
    return [entries.tells(line) for line in entries.given(node) if line.hits is False] if entries.is_assign(node) else []


def in_pieces(hou: Any, _line: str, found: Any):
    """``found.facts`` gets the sentences and ``found.nodes`` the libraries and assignments, with Houdini free in between."""
    from synapse.dive import material_entries as entries
    from synapse.panel.prompt_world import nodes_in_pieces
    if _on_a_stage(hou.node(found.network)):
        return
    clock = read_first._Clock(read_first.SECONDS)
    nodes, whole, _unlisted = yield from nodes_in_pieces(hou, clock.rest)
    for node in nodes:
        yield from clock.rest()
        if clock.left <= 0:
            whole = False
            break
        try:
            if not (entries.is_library(node) or entries.is_assign(node)):
                continue
            found.nodes[node.path()] = "library" if entries.is_library(node) else "assign"
            found.facts += _seen(node)
            why = entries.on_stage(node)[1]
            if why:
                found.cook.append(why)
        except Exception:  # noqa: BLE001 -- deleted while the window was free, or refused
            logger.debug("a material node was not read", exc_info=True)
            whole = False
    if not whole:
        found.not_read.append("part of the scene")


def line_for_model(found: Any) -> str:
    """One line, or "" when the scene has no materials on a stage, or the editor already stands there."""
    if not found.nodes:
        return ""
    # An assignment names the library entry behind it, so the entry by itself would be told twice.
    facts = sorted(dict.fromkeys(f.rstrip(".") for f in found.facts), key=lambda f: " assigns " not in f)[:_FACTS]
    home = sorted({path.rsplit("/", 1)[0] for path in found.nodes})
    parts = ["The materials of this scene are on the stage, not in the open network: %s%s" % (
        ", ".join(list(found.nodes)[:_NAMES]), " and %d more" % (len(found.nodes) - _NAMES) if len(found.nodes) > _NAMES else "")]
    if facts:
        parts.append("Read there for this question: " + ". ".join(facts))
    else:
        parts.append("To answer, look there with synapse_inspect_scene, root %s. The artist does not have to go there" % " or ".join(home[:3]))
    if found.cook:
        parts.append("Not known yet: " + "; ".join(dict.fromkeys(found.cook[:2])))
    if found.not_read:
        parts.append("%s was not read" % " and ".join(dict.fromkeys(found.not_read)).capitalize())
    text = ". ".join(parts)
    return (text if len(text) <= _CHARS else text[:_CHARS].rsplit(" ", 1)[0] + " ...").rstrip(".") + "."


def prepare(worker: Any) -> None:
    """Before the first round: look, and put the line on the scene block."""
    from synapse.panel.history_view import with_scene_line
    request, network = worker._asked(), getattr(worker, "_open_network", "")
    if not network or not about_a_material(request):
        return
    found = read_first._read_between(request, network, lambda: getattr(worker, "_abort", False) is True, in_pieces)
    text = "" if found is None else line_for_model(found)
    if not text:
        return
    worker._read_first = getattr(worker, "_read_first", None) or read_first.Found(network=network)
    worker._read_line = " ".join(t for t in (getattr(worker, "_read_line", ""), text) if t)
    worker._system = with_scene_line(worker._system, text)
