"""Where a node SYNAPSE just made goes: a free spot, moving nothing else.

Houdini's own ``moveToGoodPosition()`` and ``layoutChildren()`` make room by
shifting nodes that were already there. Here the spot is worked out first
(``free_position``, plain numbers, no ``hou``) and only the new node is moved.

Wired nodes go below their input, or right of it when the artist chose
horizontal. Unwired nodes continue the column (or row). Every function that
touches Houdini swallows its own failures: placement is cosmetic, so the worst
case is a node left where Houdini created it.
"""
from __future__ import annotations

import logging
import math
from collections import OrderedDict

from ..core.layout_direction import current_direction
from .handler_helpers import HORIZONTAL_SPACING, VERTICAL_SPACING, _compute_dag_positions

logger = logging.getLogger(__name__)

TILE = (1.1296, 0.2824)      # LOP tile measured on 22.0.368; used when size() is unreadable
_MARGIN = (0.4, 0.6)         # least clear space (x, y) between drawn nodes SYNAPSE spaces out
_CLEARANCE = 0.2             # closer than this to an existing item counts as overlapping
_EPS = 1e-6

# How the network editor draws a node, measured in its window on 22.0.508
# (NetworkEditor.itemRect and the pictures). Most tiles stand on their position,
# with the type label and the name to the right. Material and Copernicus tiles
# hang down from a little above it, as tall as their inputs, with the type label,
# the name and one descriptive line on top.
_HANGING = frozenset({"Vop", "Cop"})
_HANG = 0.3                  # a hanging tile starts this far left of and above its position
_TEXT_ABOVE = 0.75
_TEXT_GAP, _LETTER = 0.12, 0.11     # beside a tile; mean letter width of names and labels


# -- Pure placement ---------------------------------------------------------
#
# Rects are (x, y, width, height), lower-left corner, y up, as Houdini has them.
# Inside, both directions become one problem: "flow" grows downstream and
# "cross" runs across it.

def _spans(rect, horizontal):
    """(cross_low, cross_high, flow_low, flow_high)"""
    x, y, w, h = rect
    return (-(y + h), -y, x, x + w) if horizontal else (x, x + w, -(y + h), -y)


def free_position(size, obstacles, direction="vertical", *, inputs=(), outputs=(),
                  last=None, level=False):
    """Lower-left (x, y) of a free spot for a tile of *size*.

    ``inputs``/``outputs`` are rects it is wired to, ``last`` the node whose
    column or row an unwired tile continues. ``level`` starts beside the inputs
    instead of past them. The spot never overlaps anything in ``obstacles``.
    """
    horizontal = direction == "horizontal"
    w, h = size
    cross_size, flow_size = (h, w) if horizontal else (w, h)
    if horizontal:
        cross_pitch, flow_pitch = VERTICAL_SPACING, HORIZONTAL_SPACING
        cross_margin, flow_margin = _MARGIN[1], _MARGIN[0]
    else:
        cross_pitch, flow_pitch = HORIZONTAL_SPACING, VERTICAL_SPACING
        cross_margin, flow_margin = _MARGIN

    # Feeding a node but fed by none: search upstream, by mirroring the flow.
    upstream = bool(outputs) and not inputs

    def spans(rect):
        c0, c1, f0, f1 = _spans(rect, horizontal)
        return (c0, c1, -f1, -f0) if upstream else (c0, c1, f0, f1)

    def after(span):
        return max(span[2] + flow_pitch, span[3] + flow_margin)

    blocks = [spans(r) for r in obstacles]
    wired = [spans(r) for r in (inputs or outputs)]
    if wired:
        cross = sum(s[0] for s in wired) / len(wired)
        flow = max(s[2] if level else after(s) for s in wired)
    elif last is not None:
        cross, flow = spans(last)[0], after(spans(last))
    else:
        cross, flow = (-h, 0.0) if horizontal else (0.0, -h)

    # A wired tile would rather sit beside a sibling than far down the chain;
    # an unwired one keeps to its column.
    cross_cost, flow_cost = (1.0, 12.0) if wired else (12.0, 1.0)

    def nearest_cross(at):
        """The free cross position nearest the ideal one at this flow."""
        row = [b for b in blocks
               if b[2] < at + flow_size + _CLEARANCE and b[3] > at - _CLEARANCE]
        options = [cross]
        for b in row:
            options.append(max(b[0] + cross_pitch, b[1] + cross_margin))
            options.append(min(b[0] - cross_pitch, b[0] - cross_margin - cross_size))
        for c in sorted(options, key=lambda v: (abs(v - cross), -v)):
            if all(c + cross_size + _CLEARANCE <= b[0] + _EPS
                   or c >= b[1] + _CLEARANCE - _EPS for b in row):
                return c
        return None

    best = None
    for at in sorted({flow, *(a for a in map(after, blocks) if a > flow)}):
        if best is not None and (at - flow) * flow_cost >= best[0]:
            break
        c = nearest_cross(at)
        if c is not None:
            cost = abs(c - cross) * cross_cost + (at - flow) * flow_cost
            if best is None or cost < best[0]:
                best = (cost, c, at)
    # The row past every obstacle is always free, so best is always set.
    _, c, f = best
    if upstream:
        f = -(f + flow_size)
    return (f, -(c + cross_size)) if horizontal else (c, -(f + flow_size))


def inserted_position(size, obstacles, direction, inputs, outputs, level):
    """Lower-left (x, y) for a tile wired into a chain: between its inputs and its
    outputs when that place is free, else beside the wire, or past its inputs."""
    axis = 0 if direction == "horizontal" else 1
    ins, outs = ([_spans(r, axis == 0) for r in rects] for rects in (inputs, outputs))
    start, end = max(s[3] for s in ins), min((s[2] for s in outs), default=math.inf)
    pitch = max(s[2] for s in ins) + (VERTICAL_SPACING if axis else HORIZONTAL_SPACING)
    at = min(max(pitch, start + _MARGIN[axis]), (start + end - size[axis]) / 2)
    cross = sum(s[0] for s in ins) / len(ins)
    corner = (cross, -(at + size[1])) if axis else (at, -(cross + size[1]))
    c0, c1, f0, f1 = _spans((*corner, *size), axis == 0)
    if at >= start + _CLEARANCE and all(
            c1 + _CLEARANCE <= b[0] + _EPS or c0 >= b[1] + _CLEARANCE - _EPS
            or f1 + _CLEARANCE <= b[2] + _EPS or f0 >= b[3] + _CLEARANCE - _EPS
            for b in (_spans(r, axis == 0) for r in obstacles)):
        return corner
    return free_position(size, obstacles, direction, inputs=inputs, level=level)


def arranged_positions(ids, connections, sizes, direction="vertical", *,
                       spacing=(VERTICAL_SPACING, HORIZONTAL_SPACING), margin=_MARGIN):
    """{id: lower-left (x, y)} for a graph of drawn *sizes*, no two overlapping.

    ``spacing`` is the (vertical, horizontal) step between ordinary nodes; a
    larger node gets its own size plus ``margin`` (x, y) instead.
    """
    v_space, h_space = spacing
    horizontal = direction == "horizontal"
    tile_w = max((sizes[i][0] for i in ids), default=TILE[0])
    tile_h = max((sizes[i][1] for i in ids), default=TILE[1])
    grid = _compute_dag_positions(
        ids, connections, orientation=direction,
        h_spacing=max(h_space, tile_w + margin[0]),
        v_spacing=max(v_space, tile_h + margin[1]))
    # One tall shader tile must not spread every row: close each layer up to
    # what its own tiles need.
    axis = 0 if horizontal else 1
    layers = {}
    for nid in ids:
        layers.setdefault(round(grid[nid][axis], 6), []).append(nid)
    result, edge = {}, 0.0
    for key in sorted(layers, reverse=not horizontal):
        members = layers[key]
        extent = max(sizes[i][axis] for i in members)
        for nid in members:
            x, y = grid[nid]
            result[nid] = (edge if horizontal else x,
                           (y if horizontal else edge) - sizes[nid][1])
        pitch = max(h_space if horizontal else v_space, extent + margin[axis])
        edge += pitch if horizontal else -pitch
    return result


# -- Reading a network ------------------------------------------------------

def _read(call, fallback):
    """What the host says, or *fallback* where this item or build cannot say."""
    try:
        return call()
    except Exception:  # noqa: BLE001
        logger.debug("unreadable while placing a node", exc_info=True)
        return fallback


def _pair(vector):
    return float(vector[0]), float(vector[1])


def _rect(item):
    """The rect the item is drawn in, a node's name included, or None when its
    position cannot be read."""
    spot = _read(lambda: _pair(item.position()), None)
    size = _read(lambda: _pair(item.size()), TILE)   # a dot has no tile size
    if spot is None or not all(map(math.isfinite, (*spot, *size))):
        return None
    (x, y), w, h = spot, max(size[0], 0.0), max(size[1], 0.0)
    context = _read(lambda: item.type().category().name(), None)
    if context is None:      # a box, a note or a dot: no name beside it
        return x, y, w, h
    letters = max(len(str(_read(lambda: item.name(), ""))),
                  len(str(_read(lambda: item.type().description(), ""))))
    if context in _HANGING:
        return x - _HANG, y + _HANG - h, max(w, letters * _LETTER), h + _TEXT_ABOVE
    return x, y, w + _TEXT_GAP + letters * _LETTER, h


def drawn_rect(node):
    """(x, y, width, height) the node is drawn in, its name included."""
    return _rect(node) or (0.0, 0.0, *TILE)


def sideways(node) -> bool:
    """Whether the node's wires enter on its left and leave on its right."""
    return _read(lambda: node.type().category().name(), None) in _HANGING


def staying_rects(parent, moving):
    """Drawn rects of what an arrangement of the *moving* nodes must step around:
    the other nodes, and boxes and notes that hold or annotate none of them."""
    moving = list(moving)
    paths = {_key(n) for n in moving}
    around = [n for n in _items(parent, "children") if _key(n) not in paths]
    around += [b for b in _items(parent, "networkBoxes")
               if not any(i in moving for i in _items(b, "items"))]
    around += [s for s in _items(parent, "stickyNotes")       # ours follow their box
               if not str(_read(lambda s=s: s.name(), "")).startswith("synapse_")
               and _read(lambda s=s: s.parentNetworkBox(), None) is None]
    return [r for item in around for r in [_rect(item)] if r is not None]


def position_at(node, corner):
    """The position that puts the lower-left of the node's drawn rect at *corner*."""
    rect = _rect(node)
    if rect is None:
        return corner
    x, y = _pair(node.position())
    return corner[0] + (x - rect[0]), corner[1] + (y - rect[1])


def _items(owner, getter):
    """The items a network or node method lists; none where it has no such method."""
    return _read(lambda: [i for i in getattr(owner, getter, tuple)() if i is not None], [])


def _key(node):
    return node.path()


def _surroundings(network, ignore):
    """(rects of nodes, rects of everything) already in *network*."""
    nodes = [r for n in _items(network, "children") if _key(n) not in ignore
             for r in [_rect(n)] if r is not None]
    other = [r for getter in ("networkBoxes", "stickyNotes", "networkDots", "indirectInputs")
             for i in _items(network, getter) for r in [_rect(i)] if r is not None]
    return nodes, nodes + other


def _last(nodes, direction):
    if not nodes:
        return None
    if direction == "horizontal":
        return max(nodes, key=lambda r: (r[0], r[1]))
    return min(nodes, key=lambda r: (r[1], r[0]))


# -- Moving only what SYNAPSE made ------------------------------------------

# Nodes placed here, by path, with the wrapper, the spot each was given and how:
# "alone" (made by itself), "seated" (moved to its wires) or "" (part of a layout).
# Ownership for replace_after_connect; bounded, and never saved.
_placed: "OrderedDict[str, tuple]" = OrderedDict()
_MAX_PLACED = 512


def _remember(node, position, how=""):
    path = _key(node)
    _placed.pop(path, None)
    _placed[path] = (node, node.sessionId(), position, how)
    while len(_placed) > _MAX_PLACED:
        _placed.popitem(last=False)


def _move(node, corner, how=""):
    spot = position_at(node, corner)
    node.setPosition(spot)
    try:
        _remember(node, spot, how)
    except Exception:  # noqa: BLE001 -- unowned just means never re-placed
        logger.debug("placed node not remembered", exc_info=True)


def placed_here(node) -> bool:
    """True for a node SYNAPSE made in this session, wherever it is now."""
    try:
        entry = _placed.get(_key(node))
        return (entry is not None and entry[0].path() == _key(node)
                and entry[1] == node.sessionId())
    except Exception as exc:  # noqa: BLE001 -- the kept node is gone: not ours
        logger.debug("placed node could not be read: %s", exc)
        return False


def another_took_its_place(node) -> bool:
    """True when SYNAPSE placed a node under this path and this is a different one now."""
    entry = _placed.get(_key(node))
    return entry is not None and entry[1] != node.sessionId()


def _untouched(node):
    """True only for a node placed here and still exactly where it was put."""
    entry = _placed.get(_key(node))
    if entry is None:
        return False
    kept, session_id, spot, _ = entry
    # The kept wrapper raises once its node is gone, so a later node that
    # reuses the path never passes.
    if kept.path() != _key(node) or kept.sessionId() != session_id \
            or node.sessionId() != session_id:
        return False
    now = node.position()
    return all(abs(float(now[i]) - spot[i]) < 1e-3 for i in (0, 1))


def _place(node, direction, ignore=(), how=""):
    parent = node.parent()
    skip = {_key(node), *ignore}
    nodes, everything = _surroundings(parent, skip)

    def wired(getter):
        return [r for n in _items(node, getter)
                if _key(n) not in skip and n.parent() == parent
                for r in [_rect(n)] if r is not None]

    rect = _rect(node)
    spot = free_position(rect[2:] if rect else TILE, everything, direction,
                         inputs=wired("inputs"), outputs=wired("outputs"),
                         last=_last(nodes, direction))
    _move(node, spot, how)


def place_nodes(nodes, direction=None) -> bool:
    """Place new *nodes*, upstream first. Moves nothing else; never raises."""
    try:
        nodes = [n for n in nodes if n is not None]
        direction = direction or current_direction()
        paths = [_key(n) for n in nodes]
        for i, node in enumerate(nodes):
            # Those still waiting sit where Houdini dropped them: not real yet.
            _place(node, direction, paths[i + 1:], "alone" if len(nodes) == 1 else "")
        return True
    except Exception:  # noqa: BLE001 -- cosmetic: never fail the edit
        logger.debug("node placement skipped", exc_info=True)
        return False


def place_node(node, direction=None) -> bool:
    """Place one new *node*. Moves nothing else; never raises."""
    return place_nodes([node], direction)


def _wires(nodes, paths):
    links = []
    for node, path in zip(nodes, paths):
        found = _read(lambda n=node: [(c.inputNode(), c.inputIndex())
                                      for c in n.inputConnections()], [])
        links += [{"from": _key(n), "to": path, "input": i} for n, i in found
                  if n is not None and _key(n) in paths]
    return links


def _upstream_first(paths, links):
    parents = {p: [e["from"] for e in links if e["to"] == p] for p in paths}
    order, seen = [], set()
    for start in paths:
        stack = [(start, False)]
        while stack:
            path, done = stack.pop()
            if done:
                order.append(path)
            elif path not in seen:
                seen.add(path)
                stack.append((path, True))
                stack += [(p, False) for p in reversed(parents[path])]
    return order


def arrange_new(nodes, direction=None) -> bool:
    """Lay new *nodes* of one network out as a graph, in one free block.

    Only for nodes SYNAPSE just made. Moves nothing else; never raises.
    """
    try:
        nodes = [n for n in nodes if n is not None]
        if not nodes:
            return True
        direction = direction or current_direction()
        paths = [_key(n) for n in nodes]
        links = _wires(nodes, paths)
        sizes = {p: (_rect(n) or (0, 0, *TILE))[2:] for n, p in zip(nodes, paths)}
        spots = arranged_positions(_upstream_first(paths, links), links, sizes, direction)
        left = min(x for x, _ in spots.values())
        low = min(y for _, y in spots.values())
        width = max(x + sizes[p][0] for p, (x, _) in spots.items()) - left
        height = max(y + sizes[p][1] for p, (_, y) in spots.items()) - low
        others, everything = _surroundings(nodes[0].parent(), set(paths))
        ox, oy = free_position((width, height), everything, direction,
                               last=_last(others, direction))
        for node, path in zip(nodes, paths):
            x, y = spots[path]
            _move(node, (x - left + ox, y - low + oy))
        return True
    except Exception:  # noqa: BLE001 -- cosmetic: never fail the edit
        logger.debug("node arrangement skipped", exc_info=True)
        return False


def arrange_children(container, direction=None) -> bool:
    """Lay out a container SYNAPSE just created. Never raises."""
    return arrange_new(_items(container, "children"), direction)


def _loose(node, own):
    """How a node this request made by itself was placed, or "" when it must stay:
    anyone's but this request's, laid out as part of a graph, moved since, or boxed."""
    if not own(_key(node)) or not _untouched(node) or node.parentNetworkBox() is not None:
        return ""
    return _placed[_key(node)][3]


def _seat(node, direction, own) -> bool:
    """Move one loose node next to the input it now has. False when it stays."""
    parent, rect = node.parent(), _rect(node)
    # An input still waiting where it was made says nothing about where the chain is.
    inputs = [n for n in _items(node, "inputs")
              if n.parent() == parent and _loose(n, own) != "alone"]
    if not inputs or rect is None:
        return False
    ins, outs = ([r for n in nodes for r in [_rect(n)] if r is not None]
                 for nodes in (inputs, _items(node, "outputs")))
    _, everything = _surroundings(parent, {_key(node)})
    # Past an input that is itself off to the side, the branch simply goes on.
    level = bool(outs) and not any(_loose(n, own) for n in inputs)
    before = _pair(node.position())
    _move(node, inserted_position(rect[2:], everything, direction, ins, outs, level), "seated")
    return _pair(node.position()) != before


def _seat_wired(source, target, own) -> bool:
    """Seat the end of a new wire this request made, then what it already feeds."""
    if _loose(source, own) == "alone" and _loose(target, own):
        return False    # neither has met the rest of the network yet
    first = target if _loose(target, own) else source
    waiting, seen, moved = [first], set(), False
    while waiting:
        node = waiting.pop(0)
        if _key(node) in seen or not _loose(node, own):
            continue
        seen.add(_key(node))
        if _seat(node, current_direction(), own):
            moved = True
            waiting += _items(node, "outputs")
    return moved


def replace_after_connect(source, target, own=None) -> bool:
    """Move a node SYNAPSE made next to its input once it is wired.

    Nodes made one at a time are placed before they are wired, so a target can
    sit above its input. It moves only when this session placed both nodes, both
    are still where they were put, nothing hangs off the target, all its inputs
    are SYNAPSE's too, and no network box holds it. Otherwise it stays.

    ``own(path)`` says whether the running request made a node. With it, such a
    node also moves when it is wired into a chain that was already there.
    """
    try:
        if source.parent() != target.parent():
            return False
        if own is not None and _seat_wired(source, target, own):
            return True
        wired = [source, target, *(n for n in target.inputs() if n is not None)]
        if not all(_untouched(n) for n in wired):
            return False
        if target.outputs() or target.parentNetworkBox() is not None:
            return False
        direction = current_direction()
        horizontal = direction == "horizontal"
        if _spans(_rect(target), horizontal)[2] >= _spans(_rect(source), horizontal)[3]:
            return False   # already downstream
        return place_node(target, direction)
    except Exception:  # noqa: BLE001 -- when in doubt, leave it
        logger.debug("re-placement skipped", exc_info=True)
        return False
