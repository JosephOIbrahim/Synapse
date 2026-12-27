"""Deterministic network organiser: department colours, boxes and their notes.

Runs after a SYNAPSE build, with no model call, when the artist turned it on
(panel setting ``organise_builds``, off by default). Pure planning
(``plan_organise``) is separate from the one native
apply (``apply_organise``). It is given exactly the nodes the turn made and
touches only those, plus boxes and sticky notes SYNAPSE itself created
(recorded in parent.userData under METADATA_KEY). An artist's box, note or
comment is never edited.

The layout direction is the caller's: ``synapse.core.layout_direction``.

The sticky notes are scene content: ``introspection.inspect_scene`` returns
their text to the model. The effect on the model has not been measured, which
is why the pass is off by default.

Placement, topological order and the float-tolerant colour compare are shared
with network_layout / handlers_network_layout. The hou calls here have only run
against fakes.
"""
from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

from ..core import undo_record
from ..core.created_nodes import warn_partial
from ..core.errors import NodeNotFoundError, SynapseUserError
from ..core.layout_direction import DIRECTIONS
from .handlers_network_layout import _same_color
from .main_thread import quiet_history
from .network_flow import in_a_chain, stack_sections, step_aside, top_left
from .node_placement import (
    TILE, _items, _rect, another_took_its_place, drawn_rect, position_at, staying_rects)
from .network_layout import _ordered

METADATA_KEY = "synapse.network_organise.v1"
STUDIO_ENV = "SYNAPSE_STUDIO_COLORS"
STUDIO_FILE = "studio_colors.json"
MAX_STUDIO_BYTES = 65536
_BOX_PREFIX = "synapse_dept_"
_NOTE_PREFIX = "synapse_note_"
_MIN_BOX = 3        # nodes; a box around one or two says no more than their colour does
_GREY = (0.40, 0.40, 0.40)


class OrganiseWriteError(SynapseUserError):
    """A write failed; part of the pass may have landed. ``undo_step``: whether the
    pass was to be a step in Houdini's undo list."""
    undo_step = True


# Muted department colours that read on Houdini's dark network editor.
_DEFAULT_DEPARTMENTS = (
    {"name": "Layout", "color": [0.36, 0.45, 0.55],
     "match": ["layout", "xform", "reference", "instance", "scatter"], "contexts": []},
    {"name": "Modeling", "color": [0.45, 0.40, 0.55],
     "match": ["sphere", "box", "grid", "tube", "torus", "extrude", "bevel", "subdivide",
               "polyreduce", "sopimport", "componentgeometry", "boolean", "mirror", "blast"],
     "contexts": []},
    {"name": "Lookdev", "color": [0.55, 0.42, 0.35],
     "match": ["material", "shader", "mtlx", "texture", "uvlayout", "uvproject"], "contexts": []},
    {"name": "Lighting", "color": [0.55, 0.50, 0.30],
     "match": ["light", "dome", "sky", "hdri"], "contexts": []},
    {"name": "Camera", "color": [0.32, 0.50, 0.48],
     "match": ["camera"], "contexts": []},
    {"name": "FX", "color": [0.55, 0.35, 0.38],
     "match": ["pyro", "flip", "vellum", "rbd", "smoke", "fire", "particle", "pop", "vdb",
               "volume", "wind", "dop", "dopnet", "popnet"], "contexts": []},
    {"name": "Render", "color": [0.40, 0.52, 0.34],
     "match": ["render", "karma", "usd_rop", "ropnet", "rop"], "contexts": []},
    {"name": "Shared", "color": [0.42, 0.42, 0.44],
     "match": ["merge", "null", "sublayer", "output", "switch", "configure"], "contexts": []},
)


def default_studio_map() -> dict:
    return {"version": 1,
            "departments": [{"name": d["name"], "color": list(d["color"]),
                             "match": list(d["match"]), "contexts": list(d["contexts"])}
                            for d in _DEFAULT_DEPARTMENTS],
            "fallback": "Shared"}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "dept"


def _strings(value, limit=64):
    return (isinstance(value, list) and len(value) <= 128
            and all(isinstance(v, str) and 0 < len(v) <= limit for v in value))


def _invalid_reason(data) -> str:
    """Why a studio map is unusable, or '' when it is fine."""
    if not isinstance(data, dict):
        return "the file is not a JSON object"
    departments = data.get("departments")
    if not isinstance(departments, list) or not 1 <= len(departments) <= 32:
        return "departments must be a list of 1 to 32 entries"
    names, slugs = set(), set()
    for entry in departments:
        if not isinstance(entry, dict):
            return "each department must be an object"
        name = entry.get("name")
        if (not isinstance(name, str) or not name.strip() or len(name) > 40
                or any(ord(c) < 32 for c in name)):
            return "each department needs a readable name of 1 to 40 characters"
        if name in names or _slug(name) in slugs:
            return "department names must be unique: %s" % name
        names.add(name)
        slugs.add(_slug(name))
        color = entry.get("color")
        if (not isinstance(color, list) or len(color) != 3
                or any(isinstance(c, bool) or not isinstance(c, (int, float))
                       or not 0 <= c <= 1 for c in color)):
            return "%s: color must be three numbers from 0 to 1" % name
        if not _strings(entry.get("match", [])) or not _strings(entry.get("contexts", [])):
            return "%s: match and contexts must be lists of short text" % name
    fallback = data.get("fallback", departments[-1]["name"])
    if fallback not in names:
        return "fallback must name one of the departments"
    return ""


def _normalised(data) -> dict:
    departments = [{"name": d["name"].strip(), "color": [float(c) for c in d["color"]],
                    "match": [m.lower() for m in d.get("match", [])],
                    "contexts": [c.lower() for c in d.get("contexts", [])]}
                   for d in data["departments"]]
    fallback = data.get("fallback", departments[-1]["name"])
    return {"version": 1, "departments": departments, "fallback": fallback.strip()}


def studio_map_path() -> Path:
    """User override: env SYNAPSE_STUDIO_COLORS, else <settings dir>/studio_colors.json."""
    override = os.environ.get(STUDIO_ENV, "").strip()
    if override:
        return Path(override)
    from ..panel.settings import settings_path
    return settings_path().parent / STUDIO_FILE


def load_studio_map(path: str | None = None) -> dict:
    """The studio map in force. A missing file is the default; an unreadable or
    invalid one is the default plus ``reason``. Never raises."""
    result = default_studio_map()
    result["reason"] = ""
    result["source"] = "default"
    try:
        target = Path(path) if path else studio_map_path()
        if not target.is_file():
            return result
        with target.open("rb") as stream:
            raw = stream.read(MAX_STUDIO_BYTES + 1)
        if len(raw) > MAX_STUDIO_BYTES:
            result["reason"] = "studio colours file is larger than 64 KB; using the defaults"
            return result
        data = json.loads(raw)
    except (OSError, ValueError, ImportError, RecursionError) as exc:
        result["reason"] = "studio colours file could not be read (%s); using the defaults" % exc
        return result
    why = _invalid_reason(data)
    if why:
        result["reason"] = "studio colours file ignored: %s; using the defaults" % why
        return result
    loaded = _normalised(data)
    loaded["reason"] = ""
    loaded["source"] = str(target)
    return loaded


def write_default_studio_map(path) -> Path:
    """Write the default map as an editable starting point for a studio."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(default_studio_map(), indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return target


_VERSION_RE = re.compile(r"^v?\d+(\.\d+)*$")


def _type_core(node_type) -> str:
    """'studio::geo::1.0' -> 'geo'; 'Sop/box' -> 'box'. Namespace and version dropped."""
    name = str(node_type or "").rsplit("/", 1)[-1].lower()
    parts = [p for p in name.split("::") if p and not _VERSION_RE.match(p)]
    return parts[-1] if parts else name


def _matches(core: str, needle: str) -> bool:
    """Token-boundary match: 'rop' hits 'usd_rop' but never 'proparty'. Short
    needles (3 characters or fewer) must be a whole token; longer ones may also
    start or end a token ('domelight', 'lightlinker')."""
    needle = needle.lower()
    for token in re.split(r"[^a-z0-9]+", core):
        if not token:
            continue
        if token == needle:
            return True
        if len(needle) > 3 and (token.startswith(needle) or token.endswith(needle)):
            return True
    return False


def department_for(node_type: str, context: str, studio_map) -> str:
    kind = _type_core(node_type)
    ctx = str(context or "").lower()
    departments = studio_map.get("departments") or []
    for entry in departments:
        contexts = entry.get("contexts") or []
        if contexts and ctx and ctx not in [c.lower() for c in contexts]:
            continue
        if any(_matches(kind, m) for m in entry.get("match") or ()):
            return entry["name"]
    return studio_map.get("fallback") or (departments[-1]["name"] if departments else "Shared")


def _department_color(name, studio_map):
    for entry in studio_map.get("departments") or ():
        if entry["name"] == name:
            return tuple(float(c) for c in entry["color"])
    return _GREY


def plan_organise(nodes, connections, direction, studio_map, origin=(0.0, 0.0),
                  occupied=(), chained=False) -> dict:
    """Lower-left positions and sections. Departments follow one another in
    *direction*. A node's "size" is what it is drawn in. The whole arrangement
    steps aside from *occupied*, the drawn rects of the nodes that stay put (*chained*: see ``step_aside``)."""
    if direction not in DIRECTIONS:
        raise ValueError("direction must be one of: " + ", ".join(DIRECTIONS))
    by_path = {n["path"]: n for n in nodes}
    order = _ordered(sorted(by_path), connections)
    rank = {e["name"]: i for i, e in enumerate(studio_map.get("departments") or ())}
    grouped = {}
    for path in order:
        node = by_path[path]
        grouped.setdefault(department_for(node["type"], node.get("context", ""), studio_map),
                           []).append(path)
    labels = sorted(grouped, key=lambda n: (rank.get(n, len(rank)), n))
    sizes = {path: tuple(node.get("size") or TILE) for path, node in by_path.items()}
    corners = stack_sections([grouped[label] for label in labels], order, connections, sizes,
                             direction, origin)
    positions = step_aside(corners, sizes, occupied, direction, chained)
    sections = [{"label": label, "nodes": list(grouped[label]),
                 "box_name": _BOX_PREFIX + _slug(label),
                 "color": _department_color(label, studio_map)} for label in labels]
    return {"positions": positions, "sections": sections, "direction": direction}


def _count(word, n):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _note_text(label, count) -> str:
    """What the box holds, and nothing about the turn: a note stays in the scene, so a
    turn's count would be read as the box's, and a request can name a client."""
    return "SYNAPSE · %s · %s" % (label, _count("node", count))


def _read_metadata(parent):
    raw = parent.userData(METADATA_KEY)
    if not raw:
        return {"boxes": {}, "notes": {}, "deleted_notes": []}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("invalid metadata shape")
        boxes, notes = data.get("boxes", {}), data.get("notes", {})
        deleted = data.get("deleted_notes", [])
        if (any(not isinstance(d, dict) or any(not isinstance(v, str) for v in d.values())
                for d in (boxes, notes))
                or not isinstance(deleted, list) or any(not isinstance(n, str) for n in deleted)):
            raise ValueError("invalid metadata shape")
    except (TypeError, ValueError, RecursionError) as error:
        raise SynapseUserError(
            "Network organiser ownership metadata is invalid; no nodes were changed") from error
    return {"boxes": dict(boxes), "notes": dict(notes),
            "deleted_notes": list(dict.fromkeys(deleted))}


@contextmanager
def _tidy_step(undos):
    """One undo step for the pass. After a request of the panel it is one of that request's."""
    with undo_record.step("SYNAPSE: Organise network", undos) as step:
        step.words, step.tidy = "the box and note around the new nodes", True
        with undos.group(step.label):
            yield


def apply_organise(native, parent_path, node_paths, direction, studio_map, receipt) -> dict:
    """Arrange, colour, box and annotate *node_paths*, the nodes one turn made.

    *receipt* is what the turn did. None of it is written into the scene. Its ``made``
    decides about undo: when all this pass does is place and colour nodes named there, it
    adds no step, because undoing their creation takes them away with it. Any other pass
    is one step. Never half of each: a recorded step then only meets places that Houdini
    has recorded or that go when the node goes."""
    if direction not in DIRECTIONS:
        raise SynapseUserError("Unknown layout direction: %s" % direction)
    parent = native.node(parent_path)
    if parent is None:
        raise NodeNotFoundError(parent_path)
    if not parent.isNetwork() or not parent.isEditable():
        raise SynapseUserError("The target network is locked or not editable")
    nodes = {}
    for path in dict.fromkeys(node_paths or ()):
        node = native.node(path)
        if node is not None and node.parent() == parent:
            nodes[path] = node
    if not nodes:
        return {"status": "unchanged", "direction": direction, "departments": [],
                "changed_nodes": []}
    if not native.undos.areEnabled():
        raise SynapseUserError("Undo is disabled; reversible network organising is unavailable")
    # ---- everything below up to the undo group is read-only validation/planning ----
    metadata = _read_metadata(parent)
    boxes = {b.name(): b for b in parent.networkBoxes()}
    notes_by_name = {s.name(): s for s in parent.stickyNotes()}
    owned_boxes = {n for n, c in metadata["boxes"].items() if n in boxes and boxes[n].comment() == c}
    deleted = set(metadata["deleted_notes"])
    for note_name in list(metadata["notes"]):
        if note_name not in notes_by_name:   # the artist deleted it: never bring it back
            deleted.add(note_name)
            del metadata["notes"][note_name]
    metadata["deleted_notes"] = sorted(deleted)
    rects = {p: drawn_rect(n) for p, n in nodes.items()}
    descriptors = [{"path": p, "type": n.type().name(), "context": n.type().category().name(),
                    "size": rects[p][2:]} for p, n in nodes.items()]
    connections = []
    for path, node in nodes.items():
        for conn in node.inputConnections():
            source = conn.inputNode()
            if source is not None and source.path() in nodes:
                connections.append({"from": source.path(), "to": path, "input": conn.inputIndex()})
    try:
        plan = plan_organise(descriptors, connections, direction, studio_map,
                             top_left(rects.values()),
                             staying_rects(parent, nodes.values()),
                             in_a_chain(nodes.values()))
    except ValueError as error:
        raise SynapseUserError(str(error)) from error
    plan["positions"] = {p: position_at(nodes[p], c) for p, c in plan["positions"].items()}
    seats = _seats(nodes, plan, boxes, owned_boxes)
    quiet = (callable(getattr(native.undos, "disabler", None))
             and set(nodes) <= set((receipt or {}).get("made") or ())
             and not any(map(another_took_its_place, nodes.values()))
             and not _touches_boxes_or_notes(parent, seats, boxes, owned_boxes,
                                             notes_by_name, deleted, metadata))
    changed, changed_meta = set(), False
    try:
        with quiet_history(native) if quiet else _tidy_step(native.undos):
            _write(native, parent, nodes, plan, seats, boxes, owned_boxes,
                   notes_by_name, deleted, metadata, changed)
            # Nothing unrecorded goes on the network itself: it stays when the nodes go. What
            # a quiet pass leaves out here, a deleted note, the next pass finds again.
            if not quiet:
                encoded = json.dumps(metadata, sort_keys=True)
                changed_meta = parent.userData(METADATA_KEY) != encoded
                if changed_meta:
                    parent.setUserData(METADATA_KEY, encoded)
    except Exception as exc:  # noqa: BLE001 -- group already closed; re-raised typed, never swallowed
        partly = OrganiseWriteError(
            "the network may be partly tidied (%s: %s)" % (type(exc).__name__, exc))
        partly.undo_step = not quiet
        warn_partial(partly)
        raise partly from exc
    return {"status": "updated" if changed or changed_meta else "unchanged",
            "direction": direction, "departments": [s["label"] for s in plan["sections"]],
            "changed_nodes": sorted(changed)}


_NOTE_GAP, _NOTE_HEIGHT = 0.3, 1.0


def _node_rects(parent):
    """``(node, drawn rect)`` for every node in the network. Read once by a caller that
    seats several notes: no node moves between two of them, and it is not kept after."""
    return [(i, r) for i in _items(parent, "children") for r in [_rect(i)] if r is not None]


def _note_corner(note, box, parent, nodes=None):
    """Where the note goes: above its box, else below it, else the first free place
    further up, so it never covers a node, box or note that is not its own."""
    bx, by = box.position()
    bw, bh = box.size()
    inside = _items(box, "items")

    def holds(r):       # an artist's box around the whole graph is no obstacle
        return r[0] <= bx and r[1] <= by and r[0] + r[2] >= bx + bw and r[1] + r[3] >= by + bh
    around = [r for i, r in (_node_rects(parent) if nodes is None else nodes) if i not in inside]
    around += [r for getter, own in (("networkBoxes", box.name()), ("stickyNotes", note.name()))
               for i in _items(parent, getter)
               if i not in inside and i.name() != own
               for r in [_rect(i)] if r is not None and not (getter == "networkBoxes" and holds(r))]
    around = [r for r in around if r[0] < bx + bw and bx < r[0] + r[2]]     # only these can be in the way

    def covered(y):
        return any(r[1] < y + _NOTE_HEIGHT and y < r[1] + r[3] for r in around)
    above = by + bh + _NOTE_GAP
    below = by - _NOTE_GAP - _NOTE_HEIGHT
    if not covered(above) or covered(below):
        # Lowest first, once through: a long stack above the box is not read again per step.
        around.sort(key=lambda r: r[1])
        top, at = above, 0
        while True:
            while at < len(around) and around[at][1] < above + _NOTE_HEIGHT:
                top, at = max(top, around[at][1] + around[at][3]), at + 1
            if top <= above:
                return bx, above
            above = top + _NOTE_GAP
    return bx, below


def _seat_note(native, note, box, parent, nodes=None):
    """Keep a SYNAPSE note sitting by its box. Never touches its text."""
    corner = _note_corner(note, box, parent, nodes)
    size = (box.size()[0], _NOTE_HEIGHT)
    if tuple(note.position()) != corner or tuple(note.size()) != size:
        note.setPosition(native.Vector2(corner))
        note.setSize(native.Vector2(size))


def seat_notes(native, parent):
    """Put every SYNAPSE note back by its SYNAPSE box, for a caller that moved
    the boxes. The caller owns the undo group. Unreadable metadata: no change."""
    try:
        metadata = _read_metadata(parent)
    except SynapseUserError:
        return
    boxes = {b.name(): b for b in parent.networkBoxes()}
    rects = None
    for note in parent.stickyNotes():
        box_name = _BOX_PREFIX + note.name()[len(_NOTE_PREFIX):]
        box = boxes.get(box_name)
        if (note.name() in metadata["notes"] and box is not None
                and metadata["boxes"].get(box_name) == box.comment()):
            rects = _node_rects(parent) if rects is None else rects
            _seat_note(native, note, box, parent, rects)


def _seats(nodes, plan, boxes, owned_boxes):
    """``(section, its box or None, the nodes that join it)`` for each section. Reads only."""
    seats = []
    for section in plan["sections"]:
        name = section["box_name"]
        if name in boxes and name not in owned_boxes:
            box, joining = None, []         # an artist's box with our name: never edited
        else:
            box = boxes.get(name)
            # A node in anyone else's box (the artist's, a build's section box) stays there.
            joining = [p for p in section["nodes"]
                       if (current := nodes[p].parentNetworkBox()) is None
                       or (current != box and current.name() in owned_boxes)]
            if box is None and len(joining) < _MIN_BOX:
                joining = []                # too few for a new box; one that is there stays
        seats.append((section, box, joining))
    return seats


def _held(box, members) -> int:
    """How many nodes the box holds now: they come and go between two builds."""
    return sum(1 for i in _items(box, "items") if i in members)


def _touches_boxes_or_notes(parent, seats, boxes, owned_boxes, notes_by_name, deleted,
                            metadata) -> bool:
    """Whether :func:`_write` will make, change or remove a box or a note. Reads only."""
    if any(box is not None or joining for _, box, joining in seats):
        return True
    if any(not boxes[name].items() for name in owned_boxes):
        return True
    members = _items(parent, "children")
    for box_name in owned_boxes:
        note_name = _NOTE_PREFIX + box_name[len(_BOX_PREFIX):]
        note = notes_by_name.get(note_name)
        if (note is not None and note_name not in deleted
                and metadata["notes"].get(note_name) == note.text()
                and note.text() != _note_text(metadata["boxes"][box_name], _held(boxes[box_name], members))):
            return True
    return False


def _write(native, parent, nodes, plan, seats, boxes, owned_boxes,
           notes_by_name, deleted, metadata, changed):
    """The writes, all in one undo group or all unrecorded. Decided before it opened."""
    for path, position in plan["positions"].items():
        if tuple(nodes[path].position()) != tuple(position):
            nodes[path].setPosition(native.Vector2(position))
            changed.add(path)
    affected = {}
    for section, box, joining in seats:
        name, color = section["box_name"], tuple(section["color"])
        if box is not None or joining:
            if box is None:
                box = parent.createNetworkBox(name)
                boxes[name] = box
            if box.comment() != section["label"]:
                box.setComment(section["label"])
            if not _same_color(box.color().rgb(), color):
                box.setColor(native.Color(color))
            metadata["boxes"][name] = section["label"]
            affected[name] = box
        for path in section["nodes"]:
            node = nodes[path]
            if path in joining:
                box.addItem(node)
                changed.add(path)
            if not _same_color(node.color().rgb(), color):
                node.setColor(native.Color(color))
                changed.add(path)
    for name, box in list(boxes.items()):
        if name in owned_boxes and name not in affected and not box.items():
            box.destroy(destroy_contents=False)
            metadata["boxes"].pop(name, None)
            note_name = _NOTE_PREFIX + name[len(_BOX_PREFIX):]
            note = notes_by_name.get(note_name)
            if note is not None and metadata["notes"].get(note_name) == note.text():
                note.destroy()
                metadata["notes"].pop(note_name, None)
        elif name in affected and box.items():
            box.fitAroundContents()
    rects, members = None, _items(parent, "children")
    for box_name, label in metadata["boxes"].items():
        note_name, box = _NOTE_PREFIX + box_name[len(_BOX_PREFIX):], boxes.get(box_name)
        if note_name in deleted or box_name not in owned_boxes | set(affected):
            continue
        count = _held(box, members)
        text, note = _note_text(label, count), notes_by_name.get(note_name)
        if note is None:
            if count < _MIN_BOX or box_name not in affected:
                continue
            note = parent.createStickyNote(note_name)
            notes_by_name[note_name] = note
            note.setText(text)
            metadata["notes"][note_name] = text
        elif note_name not in metadata["notes"]:
            continue                        # an artist's note with our name: leave it
        elif metadata["notes"][note_name] == note.text():
            if note.text() != text:
                note.setText(text)
            metadata["notes"][note_name] = text
        if box_name in affected:
            # Owned note (text edited or not): keep it sitting by its box.
            rects = _node_rects(parent) if rects is None else rects
            _seat_note(native, note, box, parent, rects)
