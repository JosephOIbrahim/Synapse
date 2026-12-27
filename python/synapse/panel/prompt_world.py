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
from synapse.server import deep_path
from synapse.server.locked_hda import edit_entry_points

logger = logging.getLogger(__name__)

#: Nodes looked at for names. Past this the list is cut and every setup asks first.
MAX_NODES = 5000
_ROOTS = ("/obj", "/stage", "/mat", "/out")
_FAULT_WORDS = re.compile(r"\b(?:fix|repair|correct|sort|heal|mend|resolve|patch)\b", re.I)


def _nodes(hou):
    """``nodes_in_pieces`` in one go."""
    pieces = nodes_in_pieces(hou)
    while True:
        try:
            next(pieces)
        except StopIteration as done:
            return done.value


def nodes_in_pieces(hou, rest=tuple):
    """``(nodes, whole, unlisted)``: every node an artist can edit, nearest the top first.

    Inside a locked asset only its editable networks are listed, and an asset Houdini has not
    loaded is not opened. ``unlisted`` says some insides are left out for either reason.
    ``whole`` False says the list itself was cut. A generator: it pauses whenever ``rest()`` says so."""
    roots = [n for n in map(hou.node, _ROOTS) if n is not None]
    found, queue, whole, unlisted = [], deque(roots), True, False
    while queue:
        network = queue.popleft()
        if deep_path.is_closed(network):                 # an editable network can be unloaded too
            unlisted = True
            continue
        try:
            inside = network.children()
        except Exception:  # noqa: BLE001 -- deleted while the window was free
            logger.debug("a network is gone", exc_info=True)
            whole = False
            continue
        for child in inside:
            yield from rest()
            if len(found) >= MAX_NODES:
                return found, False, unlisted
            found.append(child)
            try:
                inside, hidden = _inside(hou, child)
                queue.extend(inside)
                unlisted = unlisted or hidden
            except Exception:  # noqa: BLE001 -- a node type without assets
                logger.debug("node not entered: %s", child.path(), exc_info=True)
                whole = False
    return found, whole, unlisted


def _inside(hou, node) -> tuple:
    """``(networks to list, whether something inside is left out)``."""
    if deep_path.is_closed(node):                        # asking for a path inside would load it
        return [], True
    if not node.isLockedHDA():
        return [node], False
    networks = []
    for path in edit_entry_points(node):
        entry = hou.node(path)
        if entry is not None:
            networks.append(entry)
    return networks, True


def _at_hand(hou, nodes, network) -> list:
    """The selected nodes and those in the open network. The artist is looking at them, so they
    are listed even inside a locked asset."""
    have = {n.path() for n in nodes}
    extra = list(hou.selectedNodes())
    try:
        here = hou.node(network) if network else None
        if here is not None and not deep_path.is_closed(here):
            extra += list(here.children())
    except Exception:  # noqa: BLE001 -- the list is still good without them
        logger.debug("the open network was not listed: %s", network, exc_info=True)
    out = []
    for node in extra:
        if node.path() not in have:
            have.add(node.path())
            out.append(node)
    return out


def _open(hou) -> str:
    """The network the artist is looking at, or "" when that is not known."""
    try:
        for tab in hou.ui.paneTabs():
            if tab.type() == hou.paneTabType.NetworkEditor and tab.isCurrentTab():
                return tab.pwd().path()
    except Exception:  # noqa: BLE001 -- no interface, as in hython
        logger.debug("network editor not read", exc_info=True)
    return ""


def _network(hou) -> str:
    """The network the artist is looking at, or /stage when that is not known."""
    return _open(hou) or "/stage"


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
    if got is None or not (got.loose or got.at and not got.what and "/" not in got.at and got.action in (dive.WHY, dive.REACH, dive.WHO)):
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


def _panes(hou, line: str, things, selection, network) -> tuple:
    """What a line in an artist's own words could name: the settings of the nodes it may mean, and what their geometry
    carries. Read for the selected node and the ones the line names, and only when the words could be a question."""
    from synapse.prompts import dive, dive_pick, dive_plain, no_change
    if dive.form(line) is not None or not (dive_plain.hears(line) or no_change.hears(line) or dive_pick.enabled() and dive_pick.worth(line)):
        return {}, {}
    from synapse.server import dive_read
    named = [p for _a, _b, paths in dive_plain.nodes_in(line, World(things=things, selection=selection, network=network)) for p in paths[:4]]
    panes, carries = {}, {}
    for path in dict.fromkeys([*named[:8], *(selection if len(selection) == 1 else ())]):
        try:
            node = hou.node(path)
            panes[path], carries[path] = dive_read.pane(node), dive_read.carried(node)
        except Exception:  # noqa: BLE001 -- the line then goes to the model
            logger.debug("settings not read on %s", path, exc_info=True)
    return panes, carries


def gather(hou, line: str, *, stage: bool = True, recipes: bool = True, models=None) -> World:
    """Every part is read on its own. A part that can't be read leaves ``read`` False,
    and then no setup starts without a question."""
    models = models or {}
    if hou is None:
        return World(read=False, recipes=recipes, models=models)
    whole, nodes, prims, selection, bound, faults, caches, running, news = True, [], (), (), {}, {}, (), (), False
    unlisted, network = False, _open(hou)
    try:
        nodes, whole, unlisted = _nodes(hou)
        nodes += _at_hand(hou, nodes, network)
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
    panes, carries = _panes(hou, line, things, selection, network or "/stage")
    return World(
        things, network or "/stage", selection,
        tuple(p.path for p in prims if p.type == "Camera"),
        tuple(p.path for p in prims if p.type.endswith("Light")), bound,
        any(p.type in ("RenderSettings", "KarmaRenderSettings") for p in prims),
        caches, running, faults, whole, recipes, saved, models, news, *_holds(hou, line, selection),
        unlisted=unlisted, network_known=bool(network), panes=panes, carries=carries)
