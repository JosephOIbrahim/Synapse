"""Flow: arrange existing nodes top to bottom or left to right. Positions only.

The panel's Flow button calls this with the artist's selection, or with the
nodes SYNAPSE made when nothing is selected. It never creates, renames,
rewires, colours, boxes or annotates anything. A network box whose whole
contents were arranged is refitted around them; any other box is left alone.

``note_made`` / ``owned_nodes`` are the record of which nodes are SYNAPSE's. It
lives in this Houdini process only and is strict: a node counts while its path,
type and session id are all the ones recorded, so a renamed or re-made node,
or one from an earlier session, is treated as the artist's.

Everything runs on the main thread. The hou calls have only run against fakes.
"""
from __future__ import annotations

from ..core.errors import NodeNotFoundError, SynapseUserError
from ..core.layout_direction import DIRECTIONS
from .handler_helpers import _compute_dag_positions
from .network_layout import _ordered

#: Every Flow click is one undo group named with this. It is the artist's own
#: click, so undo_scope.ARTIST_STARTED_PREFIXES keeps agents from undoing it.
UNDO_PREFIX = "SYNAPSE: Flow · "

_SPACING = {False: (3.0, 6.0), True: (1.6, 4.0)}    # compact -> (vertical, horizontal)
_CLEAR_X, _CLEAR_Y = 3.0, 1.0                       # closer than this, two node tiles overlap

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


def clear_shift(positions, occupied, horizontal):
    """(dx, dy) that takes *positions* clear of *occupied*: a column steps right,
    a row steps down, past whatever it hit."""
    positions, occupied, shift = list(positions), list(occupied), 0.0
    while True:
        dx, dy = (0.0, -shift) if horizontal else (shift, 0.0)
        past = [(y + dy - oy + _CLEAR_Y) if horizontal else (ox + _CLEAR_X - x - dx)
                for ox, oy in occupied for x, y in positions
                if abs(x + dx - ox) < _CLEAR_X and abs(y + dy - oy) < _CLEAR_Y]
        if not past:
            return dx, dy
        shift += max(past) + 1e-6


def plan_flow(paths, connections, direction, *, compact=False, groups=(), origin=(0.0, 0.0),
              occupied=()) -> dict:
    """{path: (x, y)}, wired nodes in *direction* from the *origin* (top left).

    *groups* are sets of paths that share a network box; each keeps a stretch of
    its own so boxes do not overlap. *occupied* holds the positions of nodes that
    stay put; the whole arrangement steps aside when it would land on one.
    """
    if direction not in DIRECTIONS:
        raise ValueError("direction must be one of: " + ", ".join(DIRECTIONS))
    order = _ordered(sorted(paths), connections)
    horizontal = direction == "horizontal"
    vspace, hspace = _SPACING[bool(compact)]
    group_of = {path: index for index, members in enumerate(groups) for path in members}
    stretches = {}
    for path in order:
        stretches.setdefault(group_of.get(path), []).append(path)
    positions, cursor = {}, 0.0
    for members in stretches.values():
        edges = _edges_within(set(members), order, connections)
        local = _compute_dag_positions(members, edges, v_spacing=vspace, h_spacing=hspace,
                                       orientation=direction)
        xs, ys = [x for x, _ in local.values()], [y for _, y in local.values()]
        for path, (x, y) in local.items():
            positions[path] = (origin[0] + x - min(xs) + (cursor if horizontal else 0.0),
                               origin[1] + y - max(ys) - (0.0 if horizontal else cursor))
        cursor += (max(xs) - min(xs) + hspace if horizontal else max(ys) - min(ys) + vspace) + vspace
    dx, dy = clear_shift(positions.values(), occupied, horizontal)
    return {path: (round(x + dx, 4), round(y + dy, 4)) for path, (x, y) in positions.items()}


def apply_flow(native, parent_path, node_paths, direction, *, compact=False) -> dict:
    """Move the named direct children of the network. One undo group, or none
    when every node is already in place."""
    parent = native.node(parent_path)
    if parent is None:
        raise NodeNotFoundError(parent_path)
    if not parent.isNetwork() or not parent.isEditable():
        raise SynapseUserError("this network is locked")
    if not native.undos.areEnabled():
        raise SynapseUserError("Houdini's undo is off, so the move could not be taken back")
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
    origin = (min(x for x, _ in before.values()), max(y for _, y in before.values()))
    occupied = [tuple(child.position()) for child in parent.children() if child.path() not in nodes]
    try:
        plan = plan_flow(nodes, connections, direction, compact=compact, groups=groups,
                         origin=origin, occupied=occupied)
    except ValueError as error:
        raise SynapseUserError(str(error)) from error
    moved = sorted(path for path, (x, y) in plan.items()
                   if abs(before[path][0] - x) > 1e-3 or abs(before[path][1] - y) > 1e-3)
    if not moved:
        return {"status": "unchanged", "moved": []}
    with native.undos.group(UNDO_PREFIX + ("Compact" if compact else direction.title())):
        for path in moved:
            nodes[path].setPosition(native.Vector2(plan[path]))
        for box in boxes:
            box.fitAroundContents()
        if boxes:
            _seat_organiser_notes(native, parent)
    return {"status": "updated", "moved": moved}


def _seat_organiser_notes(native, parent):
    """The organiser's notes sit above its boxes; follow the boxes just moved."""
    try:
        from .network_organise import seat_notes
    except ImportError:         # a build without the organiser has no such notes
        return
    seat_notes(native, parent)
