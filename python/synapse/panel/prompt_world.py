"""What a prompt is read against: the scene and the panel, as plain values.

Runs on Houdini's main thread and changes nothing. The composed stage is read only
for a line that could be about it, because reading it may have to cook the network.
"""
from __future__ import annotations

import logging
import re
from collections import deque

from synapse.prompts.saved import MIGHT as saved_words
from synapse.prompts.world import World
from synapse.scene_recipes import reader
from synapse.scene_recipes.names import NODE, PRIM, Known

logger = logging.getLogger(__name__)

#: Nodes looked at for names. Past this the list is cut and every setup asks first.
MAX_NODES = 5000
_FAULT_WORDS = re.compile(r"\b(?:fix|repair|correct|sort|heal|mend|resolve|patch)\b", re.I)


def _nodes(hou):
    """Nodes under /obj and /stage, nearest the top first. Locked assets are not entered."""
    found, queue, whole = [], deque(n for n in (hou.node("/obj"), hou.node("/stage")) if n is not None), True
    while queue:
        for child in queue.popleft().children():
            if len(found) >= MAX_NODES:
                return found, False
            found.append(child)
            try:
                if not child.isLockedHDA():
                    queue.append(child)
            except Exception:  # noqa: BLE001 -- a node type without assets
                logger.debug("node not entered: %s", child.path(), exc_info=True)
                whole = False
    return found, whole


def _network(hou) -> str:
    """The network the artist is looking at, or /stage when that is not known."""
    try:
        for tab in hou.ui.paneTabs():
            if tab.type() == hou.paneTabType.NetworkEditor and tab.isCurrentTab():
                return tab.pwd().path()
    except Exception:  # noqa: BLE001 -- no interface, as in hython
        logger.debug("network editor not read", exc_info=True)
    return "/stage"


def _bound(hou, prims) -> dict:
    """The material each prim has, on itself or on a parent. Direct bindings only."""
    own = {}
    display = hou.node("/stage").displayNode()
    stage = display.stage() if display is not None else None
    if stage is None:
        return own
    for prim in prims:
        for rel in stage.GetPrimAtPath(prim.path).GetRelationships():
            if str(rel.GetName()).startswith("material:binding"):
                targets = [str(t) for t in rel.GetTargets()]
                if targets:
                    own[prim.path] = targets[0]
    out = {}
    for prim in prims:
        at = prim.path
        while at:
            if at in own:
                out[prim.path] = own[at]
                break
            at = at.rpartition("/")[0]
    return out


def _faults(hou, nodes, selection) -> dict:
    """Shader faults that have one safe repair, in each network that holds shader nodes."""
    from synapse.server import shader_read, shader_repair
    seen, faults = set(), {}
    for node in nodes:
        parent = node.parent()
        if parent is None or parent.path() in seen or not shader_read.is_vop(node):
            continue
        seen.add(parent.path())
        for path, found in shader_repair.facts(node).items():
            if any(shader_read.repairable(fact) for fact in found):
                faults[path] = "; ".join(found)
    near = {p: why for p, why in faults.items() if p in selection}
    return near or faults


def _caches():
    from synapse.sims import cache_control
    return cache_control.writing(), cache_control.news()


def _saved() -> dict:
    """Saved networks by name, newest first. Two with one name are told apart by a number."""
    from synapse.host.saved_networks import SavedNetworkService
    out = {}
    for item in SavedNetworkService().search()[0]:
        name, n = item["name"], 1
        while name in out:
            n += 1
            name = "%s (%d)" % (item["name"], n)
        out[name] = (item["recipe_id"], item["version"])
    return out


def _holds(hou, line: str, selection) -> tuple:
    """For a line that names a thing and no node, or one name that may be a setting's: the selected nodes
    that have such a setting, and those that are that thing by name or type."""
    from synapse.prompts import dive
    got = dive.form(line) if selection else None
    if got is None or not (got.loose or got.at and not got.what and "/" not in got.at and got.action in (dive.WHY, dive.REACH)):
        return (), ()
    from synapse.server import dive_read
    thing = re.sub(r"^(?:this|that|these|those|the|a) ", "", got.what or got.at, flags=re.I)
    holds, called = [], []
    for path in selection:
        try:
            node = hou.node(path)
            if dive_read.settings(node, thing):
                holds.append(path)
            if thing.lower() in (node.name().lower(), node.type().name().lower()):
                called.append(path)
        except Exception:  # noqa: BLE001 -- the line then goes to the model
            logger.debug("settings not read on %s", path, exc_info=True)
    return tuple(holds), tuple(called)


def gather(hou, line: str, *, stage: bool = True, recipes: bool = True, models=None) -> World:
    """Every part is read on its own. A part that can't be read leaves ``read`` False,
    and then no setup starts without a question."""
    models = models or {}
    if hou is None:
        return World(read=False, recipes=recipes, models=models)
    whole, nodes, prims, selection, bound, faults, caches, running, news = True, [], (), (), {}, {}, (), (), False
    try:
        nodes, whole = _nodes(hou)
        selection = tuple(n.path() for n in hou.selectedNodes())
    except Exception:  # noqa: BLE001
        logger.warning("nodes not read for a prompt", exc_info=True)
        whole = False
    if stage:
        prims = reader.stage_prims(hou, "/stage")
        whole, prims = whole and prims is not None, prims or ()
        try:
            bound = _bound(hou, prims)
        except Exception:  # noqa: BLE001
            logger.debug("materials not read", exc_info=True)
            whole = False
    try:
        from synapse.sims.cache_job import is_file_cache
        caches = tuple(n.path() for n in nodes if is_file_cache(n))
        running, news = _caches()
    except Exception:  # noqa: BLE001
        logger.warning("caches not read for a prompt", exc_info=True)
    if _FAULT_WORDS.search(line):
        try:
            faults = _faults(hou, nodes, selection)
        except Exception:  # noqa: BLE001
            logger.warning("shader faults not read for a prompt", exc_info=True)
    saved = {}
    if saved_words.search(line.lower()):
        try:
            saved = _saved()
        except Exception:  # noqa: BLE001
            logger.warning("saved networks not read for a prompt", exc_info=True)
    things = (*(Known(p.path, p.type, PRIM) for p in prims),
              *(Known(n.path(), n.type().name(), NODE) for n in nodes))
    return World(
        things, _network(hou), selection,
        tuple(p.path for p in prims if p.type == "Camera"),
        tuple(p.path for p in prims if p.type.endswith("Light")), bound,
        any(p.type in ("RenderSettings", "KarmaRenderSettings") for p in prims),
        caches, running, faults, whole, recipes, saved, models, news, *_holds(hou, line, selection))
