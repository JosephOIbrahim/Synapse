"""Flow: arrange existing nodes top to bottom or left to right, with smooth wires.

The panel's Flow button calls this with the artist's selection, or with the
nodes SYNAPSE made when nothing is selected. It never creates, renames,
rewires, colours, boxes or annotates anything. A network box whose whole
contents were arranged is refitted around them; any other box is left alone.

Where wires would cross or pass behind a node, the order and the places are chosen to
have fewer of both (``flow_untangle``). A network with no such wire, or with too many wires to count,
keeps the plain layout.

Smooth wires are Houdini's own rounded wire style, the one Shift+S switches in the
network editor. Houdini keeps one style per network, so it covers every wire there.

``note_made`` / ``owned_nodes`` are the record of which nodes are SYNAPSE's. It
lives in this Houdini process only and is strict: a node counts while its path,
type and session id are all the ones recorded, so a renamed or re-made node,
or one from an earlier session, is treated as the artist's.

Everything runs on the main thread. The hou calls have only run against fakes.
"""
from __future__ import annotations

from ..core import undo_record
from ..core.errors import NodeNotFoundError, SynapseUserError
from ..core.layout_direction import DIRECTIONS
from .flow_untangle import MAX_WIRES, cost, least_tangled
from .handler_helpers import HORIZONTAL_SPACING, VERTICAL_SPACING
from .network_layout import _ordered
from .node_placement import (
    _CLEARANCE, _EPS, TILE, _items, arranged_positions, drawn_rect, position_at, sideways, staying_rects)

#: Every Flow click is one undo group named with this. It is the artist's own
#: click, so undo_scope.ARTIST_STARTED_PREFIXES keeps agents from undoing it.
UNDO_PREFIX = "SYNAPSE: Flow · "

# compact -> the (vertical, horizontal) step, and the least clear space (x, y).
# Not compact is the spacing new nodes get.
_SPACING = {False: ((VERTICAL_SPACING, HORIZONTAL_SPACING), (0.4, 0.6)),
            True: ((0.8, 2.6), (0.3, 0.3))}
_CLEAR_X, _CLEAR_Y = 3.0, 1.0                       # least step past a node that stays put
_CLEAR_GAP = 0.4                                    # and past one larger than that step
SECTION_GAP = 3.5       # between boxes: their borders, a title and an organiser note

_made = {}      # path -> (session id, type name)


def _identity(node):
    return node.sessionId(), node.type().name()


def note_made(native, paths) -> None:
    """Record nodes a SYNAPSE task just made. Paths that no longer exist are skipped."""
    for path in paths:
        node = native.node(path)
        if node is not None:
            _made[path] = _identity(node)


def owned_nodes(native, parent_path) -> list:
    """Paths of the recorded nodes that are still direct children of the network."""
    parent = parent_path.rstrip("/")
    found = []
    for path, identity in sorted(_made.items()):
        if path.rpartition("/")[0] != parent:
            continue
        node = native.node(path)
        if node is not None and _identity(node) == identity:
            found.append(path)
    return found


def _edges_within(members, order, connections):
    """The wires between *members*, following a wire through nodes outside them,
    so a -> x -> c still puts c after a when x sits in another box."""
    into = {}
    for edge in connections:
        into.setdefault(edge["to"], []).append(edge)
    sources, edges = {}, {}
    for path in order:
        found = {}
        for edge in into.get(path, ()):
            origin = edge["from"]
            for source in ([origin] if origin in members else sources[origin]):
                found.setdefault(source, edge["input"])
        sources[path] = found
        if path in members:
            edges.update({(source, path): index for source, index in found.items()})
    return [{"from": a, "to": b, "input": index} for (a, b), index in edges.items()]


def clear_shift(rects, occupied, horizontal):
    """(dx, dy) that takes *rects* clear of the *occupied* rects: a column steps
    right, a row steps down, past whatever it hit."""
    def reach(rect):        # as (x0, y0, x1, y1), where the next node may start
        x, y, w, h = rect
        return x, y, x + max(w + _CLEAR_GAP, _CLEAR_X), y + max(h + _CLEAR_GAP, _CLEAR_Y)

    # A moving rect and a staying one overlap for every shift between two numbers. Taken in
    # the order they start to overlap, each pair is looked at once: a long row or column
    # is not read again for every step past it (12 s on 5,000 nodes).
    mine, shift = [reach(r) for r in rects], 0.0
    others = sorted((reach(r) for r in occupied), key=lambda b: -b[3] if horizontal else b[0])
    read = [0] * len(mine)
    while True:
        far = shift
        for k, a in enumerate(mine):
            at = read[k]
            while at < len(others):
                b = others[at]
                if ((a[1] - b[3]) if horizontal else (b[0] - a[2])) >= shift:
                    break
                if (a[0] < b[2] and b[0] < a[2]) if horizontal else (a[1] < b[3] and b[1] < a[3]):
                    far = max(far, (a[3] - b[1]) if horizontal else (b[2] - a[0]))
                at += 1
            read[k] = at
        if far <= shift:
            return (0.0, -shift) if horizontal else (shift, 0.0)
        shift = far + 1e-6


def stack_sections(sections, order, connections, sizes, direction, origin, *,
                   spacing=_SPACING[False], gap=SECTION_GAP, untangle=None):
    """{path: lower-left (x, y)}: each section (a list of paths) laid out on its
    own, one after another in *direction* from the *origin* (top left). *untangle* is a
    function that may improve one section's layout."""
    horizontal = direction == "horizontal"
    steps, margin = spacing
    corners, cursor = {}, 0.0
    for members in sections:
        edges = _edges_within(set(members), order, connections)
        local = arranged_positions(members, edges, sizes, direction, spacing=steps, margin=margin)
        if untangle is not None:
            local = untangle(local, members, edges)
        left = min(x for x, _ in local.values())
        right = max(x + sizes[p][0] for p, (x, _) in local.items())
        low = min(y for _, y in local.values())
        top = max(y + sizes[p][1] for p, (_, y) in local.items())
        for path, (x, y) in local.items():
            corners[path] = (origin[0] + x - left + (cursor if horizontal else 0.0),
                             origin[1] + y - top - (0.0 if horizontal else cursor))
        cursor += (right - left if horizontal else top - low) + gap
    return corners


def _untangler(sizes, direction, spacing, sideways_wires, total):
    """What `stack_sections` calls to untangle one section. Nodes with no wire keep
    their own column (or row) beside the wired ones."""
    horizontal = direction == "horizontal"
    across = 1 if horizontal else 0

    def ends(corners, axis):
        return (min(c[axis] for c in corners.values()),
                max(c[axis] + sizes[p][axis] for p, c in corners.items()))

    def untangle(local, members, edges):
        wired = {e["from"] for e in edges} | {e["to"] for e in edges}
        today = {p: local[p] for p in members if p in wired}
        best = least_tangled(today, list(today), edges, sizes, direction, spacing=spacing[0],
                             margin=spacing[1], sideways=sideways_wires, total=total)
        loose = {p: local[p] for p in members if p not in wired}
        if best is today or not loose:
            return best if not loose else local
        clear = spacing[1][across]
        if horizontal:                      # below the wired ones, from the same left edge
            shift = (ends(best, 0)[0] - ends(loose, 0)[0],
                     ends(best, 1)[0] - clear - ends(loose, 1)[1])
        else:                               # right of them, from the same top
            shift = (ends(best, 0)[1] + clear - ends(loose, 0)[0],
                     ends(best, 1)[1] - ends(loose, 1)[1])
        return {**best, **{p: (x + shift[0], y + shift[1]) for p, (x, y) in loose.items()}}
    return untangle


def in_a_chain(nodes) -> bool:
    """Whether these nodes sit in the middle of a chain: they read from a node that stays put, and
    another one that stays put reads from them."""
    nodes = list(nodes)

    def outside(getter):
        return any(other not in nodes for node in nodes for other in _items(node, getter))
    return outside("inputs") and outside("outputs")


def _clear(rects, occupied) -> bool:
    """Whether nothing is drawn over anything, as a node placed between two others is not."""
    return not any(x < bx + bw + _CLEARANCE - _EPS and bx < x + w + _CLEARANCE - _EPS
                   and y < by + bh + _CLEARANCE - _EPS and by < y + h + _CLEARANCE - _EPS
                   for x, y, w, h in rects for bx, by, bw, bh in occupied)


def step_aside(corners, sizes, occupied, direction, chained=False) -> dict:
    """*corners* moved as one clear of the *occupied* rects. *chained*: they sit in a chain that
    stays put (``in_a_chain``), so they stay in line with it where they fit; the full step past
    each neighbour would take a node out of the wire it was put in."""
    if chained and _clear([(*c, *sizes[p]) for p, c in corners.items()], occupied):
        return {path: (round(x, 4), round(y, 4)) for path, (x, y) in corners.items()}
    dx, dy = clear_shift([(*c, *sizes[p]) for p, c in corners.items()], occupied,
                         direction == "horizontal")
    return {path: (round(x + dx, 4), round(y + dy, 4)) for path, (x, y) in corners.items()}


def top_left(rects):
    """Where an arrangement of nodes now drawn in *rects* starts."""
    rects = list(rects)
    return min(r[0] for r in rects), max(r[1] + r[3] for r in rects)


def plan_flow(paths, connections, direction, *, compact=False, groups=(), origin=(0.0, 0.0),
              occupied=(), sizes=None, sideways_wires=False, chained=False) -> dict:
    """{path: lower-left (x, y)}, wired nodes in *direction* from the *origin*
    (top left).

    *sizes* are the drawn (width, height) of the nodes. *groups* are sets of paths
    that share a network box; each keeps a stretch of its own so boxes do not
    overlap. *occupied* holds the drawn rects of nodes that stay put; the whole
    arrangement steps aside when it would land on one. *sideways_wires* is for nodes
    that take wires on the left and give them on the right. *chained*: see ``step_aside``.
    """
    if direction not in DIRECTIONS:
        raise ValueError("direction must be one of: " + ", ".join(DIRECTIONS))
    order = _ordered(sorted(paths), connections)
    sizes = {path: (sizes or {}).get(path, TILE) for path in order}
    group_of = {path: index for index, members in enumerate(groups) for path in members}
    stretches = {}
    for path in order:
        stretches.setdefault(group_of.get(path), []).append(path)
    spacing = _SPACING[bool(compact)]

    def stacked(untangle=None):
        return stack_sections(stretches.values(), order, connections, sizes, direction, origin,
                              spacing=spacing, untangle=untangle)
    corners = plain = stacked()
    if len(connections) <= MAX_WIRES:
        corners = stacked(_untangler(sizes, direction, spacing, sideways_wires,
                                     len(connections)))
    if corners != plain and len(stretches) > 1:     # wires between boxes count too
        if (cost(plain, sizes, connections, sideways_wires)
                <= cost(corners, sizes, connections, sideways_wires)):
            corners = plain
    return step_aside(corners, sizes, occupied, direction, chained)


def _editable_network(native, parent_path, doing):
    parent = native.node(parent_path)
    if parent is None:
        raise NodeNotFoundError(parent_path)
    if not parent.isNetwork() or not parent.isEditable():
        raise SynapseUserError("this network is locked")
    if not native.undos.areEnabled():
        raise SynapseUserError("Houdini's undo is off, so the %s could not be taken back" % doing)
    return parent


def _wire_style(native, parent, name):
    """Houdini's wire style of that name, or None in a build that lacks the call."""
    if not hasattr(parent, "setConnectionDrawStyle"):
        return None
    return getattr(getattr(native, "nodeConnectionDrawStyle", None), name, None)


def set_wires(native, parent_path, smooth) -> dict:
    """Draw every wire in the network smooth or straight. One undo group, or none
    when they already are."""
    parent = _editable_network(native, parent_path, "wire change")
    style = _wire_style(native, parent, "Rounded" if smooth else "Straight")
    if style is None:
        raise SynapseUserError("this Houdini build can't set a network's wire style from here")
    if parent.connectionDrawStyle() == style:
        return {"status": "unchanged", "network": parent_path}
    with undo_record.writes(native.undos, UNDO_PREFIX + ("Smooth wires" if smooth else "Straight wires")):
        parent.setConnectionDrawStyle(style)
    return {"status": "updated", "network": parent_path}


def apply_flow(native, parent_path, node_paths, direction, *, compact=False, smooth=True) -> dict:
    """Move the named direct children of the network, and draw its wires smooth when
    *smooth*. One undo group, or none when nothing changes."""
    parent = _editable_network(native, parent_path, "move")
    nodes = {}
    for path in node_paths:
        node = native.node(path)
        if node is not None and node.parent() == parent:
            nodes[path] = node
    if not nodes:
        return {"status": "unchanged", "moved": []}
    connections = []
    for path, node in nodes.items():
        for conn in node.inputConnections():
            source = conn.inputNode()
            if source is not None and source.path() in nodes:
                connections.append({"from": source.path(), "to": path, "input": conn.inputIndex()})
    boxes, groups = [], []
    for box in parent.networkBoxes():
        items = list(box.items())
        if items and all(item in nodes.values() for item in items):
            boxes.append(box)
            groups.append({item.path() for item in items})
    before = {path: tuple(node.position()) for path, node in nodes.items()}
    rects = {path: drawn_rect(node) for path, node in nodes.items()}
    occupied = staying_rects(parent, nodes.values())
    try:
        plan = plan_flow(nodes, connections, direction, compact=compact, groups=groups,
                         origin=top_left(rects.values()), occupied=occupied,
                         sizes={path: rect[2:] for path, rect in rects.items()},
                         sideways_wires=all(map(sideways, nodes.values())),
                         chained=in_a_chain(nodes.values()))
    except ValueError as error:
        raise SynapseUserError(str(error)) from error
    plan = {path: position_at(nodes[path], corner) for path, corner in plan.items()}
    moved = sorted(path for path, (x, y) in plan.items()
                   if abs(before[path][0] - x) > 1e-3 or abs(before[path][1] - y) > 1e-3)
    rounded = _wire_style(native, parent, "Rounded") if smooth else None
    smoothed = rounded is not None and parent.connectionDrawStyle() != rounded
    if not moved and not smoothed:
        return {"status": "unchanged", "moved": []}
    with undo_record.writes(native.undos, UNDO_PREFIX + ("Compact" if compact else direction.title())):
        if smoothed:
            parent.setConnectionDrawStyle(rounded)
        if moved:
            for path in moved:
                nodes[path].setPosition(native.Vector2(plan[path]))
            for box in boxes:
                box.fitAroundContents()
            if boxes:
                _seat_organiser_notes(native, parent)
    return {"status": "updated", "moved": moved, "smoothed": smoothed}


def _seat_organiser_notes(native, parent):
    """The organiser's notes sit above its boxes; follow the boxes just moved."""
    try:
        from .network_organise import seat_notes
    except ImportError:         # a build without the organiser has no such notes
        return
    seat_notes(native, parent)
