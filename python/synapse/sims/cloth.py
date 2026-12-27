"""Turn one object or SOP into a Vellum cloth, or drop a test sheet over a ball.

:func:`make` reads the source once, works out sizes in world units, and builds a new
object under ``/obj``: Object Merge, a finer mesh where it is too coarse, Vellum
Constraints, Vellum Solver, Vellum I/O. One undo step. The artist's nodes are left as they
are, except that a source object that would sit on top of the cloth is hidden. Nothing is
simulated or written here; "cache the sim" goes through ``cache_control``.

The new object sits at the origin, so everything is measured in world space: a scaled
object has longer edges than its points say. ``hou`` is passed in. Main thread only.
"""
from __future__ import annotations

import json
import logging
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import h22_recipes as recipes
from .h22_recipes import clear_keyframes, set_menu, set_parm
from ..core import undo_record
from ..server.node_placement import arrange_children, place_node
from ..touched import capture

logger = logging.getLogger(__name__)

#: Set to True only after this network has run in Houdini 22.0.508. It did on 2026-12-27.
PROVEN_IN_HOUDINI = True
KEY = "synapse_cloth"                   # userData on the object :func:`make` builds
PIN_GROUPS = ("pin", "pins", "pinned")
TOP_GROUP = "synapse_top"

EDGES_WANTED = 50                       # along the longest side, when the mesh is made finer
EDGES_ENOUGH = 25                       # a mesh this fine is left alone
MOST_POINTS = 10_000                    # a finer mesh stops here
READ_LIMIT = 1_000_000                  # points
FACES_READ = 4_000                      # one face costs about 0.14 ms to read in Houdini
INSIDE_POINTS = 300
INSIDE_SECONDS = 1.5
TEST_FRAMES = 48
_PACKED = ("PackedGeometry", "PackedFragment", "PackedPrim", "AlembicRef", "Agent")
_VOLUMES = ("Volume", "VDB")

Vec = Tuple[float, float, float]


class ClothRefusal(Exception):
    """This can't become a cloth as it stands. The text is for the artist."""


# ------------------------------------------------------------------ finding the nodes


def _network(node) -> str:
    """What kind of nodes it holds: "Sop" for a geometry object."""
    cat = node.childTypeCategory()
    return cat.name() if cat is not None else ""


def _object_of(sop):
    """The object a SOP belongs to, however deep it sits. None outside /obj."""
    node = sop.parent()
    while node is not None and node.type().category().name() != "Object":
        node = node.parent()
    return node


def _home_of(node, key: str = KEY):
    """The object SYNAPSE built that ``node`` is, or sits in. Its notes are under ``key``."""
    while node is not None:
        if _about(node, key):
            return node
        node = node.parent()
    return None


def _about(node, key: str = KEY) -> Dict[str, Any]:
    text = node.userData(key)
    if not text:
        return {}
    try:
        about = json.loads(text)
    except ValueError:
        logger.warning("the notes %s on %s are not readable", key, node.path())
        return {}
    return about if isinstance(about, dict) else {}


def _find_sop(hou, path: str, role: str):
    """(SOP, its object). An object stands for its display node."""
    path = path.strip()
    node = hou.node(path)
    if node is None and "/" not in path:
        node = hou.node("/obj/" + path)
    if node is None:
        raise ClothRefusal(f"I can't find a node at {path}.")
    kind = node.type().category().name()
    if kind == "Sop":
        return node, _object_of(node)
    if kind != "Object" or _network(node) != "Sop":
        raise ClothRefusal(f"{node.path()} holds no geometry of its own, so it can't be the {role}. "
                           f"Name a geometry object or a SOP.")
    sop = node.displayNode()
    if sop is None:
        raise ClothRefusal(f"{node.path()} is empty, so it can't be the {role}.")
    return sop, node


def _geometry(sop, start: int, role: str):
    """The geometry on the start frame: the shape the simulation begins from. Not the frame
    the playhead is on, where a source that simulates could take minutes."""
    try:
        geo = sop.geometryAtFrame(start)
    except Exception as exc:  # noqa: BLE001 -- a node with an error; said in words below
        logger.debug("%s was not read", sop.path(), exc_info=True)
        raise ClothRefusal(_unread(sop, role)) from exc
    if geo is None:
        raise ClothRefusal(_unread(sop, role))
    return geo


def _unread(sop, role: str) -> str:
    where = " It is inside a locked asset, so check the asset itself." if sop.isInsideLockedHDA() else ""
    return f"I can't read {sop.path()}, so it can't be the {role}. Check the node for an error.{where}"


def _count(geo, hou, names: Sequence[str]) -> int:
    return sum(geo.countPrimType(getattr(hou.primType, n)) for n in names)


# ------------------------------------------------------------------ world space


def _matrix(obj, hou, frame: float) -> Tuple[float, ...]:
    if obj is None:
        return (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.)
    return tuple(obj.worldTransformAtTime(hou.frameToTime(frame)).asTuple())


def _to_world(flat: Sequence[float], m: Sequence[float]) -> List[Vec]:
    return [(x * m[0] + y * m[4] + z * m[8] + m[12],
             x * m[1] + y * m[5] + z * m[9] + m[13],
             x * m[2] + y * m[6] + z * m[10] + m[14])
            for x, y, z in zip(flat[0::3], flat[1::3], flat[2::3])]


def _box(points: Sequence[Vec]) -> Tuple[Vec, Vec]:
    axes = list(zip(*points))
    return tuple(map(min, axes)), tuple(map(max, axes))


def _moves(sop, obj, hou, start: int, end: int) -> bool:
    """The geometry changes over time, or the object it sits in travels."""
    if sop.isTimeDependent():
        return True
    if obj is None:
        return False
    first = _matrix(obj, hou, start)
    return any(max(abs(a - b) for a, b in zip(first, _matrix(obj, hou, f))) > 1e-6
               for f in (start + 1, (start + end) // 2, end))


# ------------------------------------------------------------------ reading the cloth


class Mesh:
    """What was measured on the source, in world units on the start frame."""

    def __init__(self) -> None:
        self.points: List[Vec] = []
        self.faces: List[List[int]] = []        # corners of each face read
        self.face_count = self.corner_count = 0
        self.low = self.high = (0.0, 0.0, 0.0)
        self.longest = self.median = 0.0        # longest: of the largest piece
        self.uneven = False
        self.most_sides = 0
        self.big_ngon = False                   # a many-sided face Vellum would make a stiff panel
        self.welded = 0                         # points left once coinciding ones are joined
        self.spots: List[Tuple[int, int, int]] = []     # where each point is, the same for coinciding ones
        self.fuse_at = 0.0
        self.closed: Optional[bool] = None      # None: not every face was read
        self.moves = False
        self.has_uv = False

    @property
    def doubled(self) -> int:
        return len(self.points) - self.welded


def _refuse_kind(geo, hou, where: str) -> None:
    prims = geo.intrinsicValue("primitivecount")
    if not geo.intrinsicValue("pointcount"):
        raise ClothRefusal(f"{where} is empty. A cloth needs polygons.")
    if _count(geo, hou, _PACKED):
        raise ClothRefusal(f"{where} holds packed geometry. Add an Unpack after it and name that node.")
    if _count(geo, hou, _VOLUMES):
        raise ClothRefusal(f"{where} holds a volume. A cloth needs a polygon surface.")
    polygons = _count(geo, hou, ("Polygon",))
    if not prims:
        raise ClothRefusal(f"{where} has points but no polygons. A cloth needs a polygon surface.")
    if polygons < prims:
        curves = _count(geo, hou, ("NURBSCurve", "BezierCurve"))
        raise ClothRefusal(f"{where} holds curves. A cloth needs a polygon surface." if curves else
                           f"{where} is not all polygons. Add a Convert set to Polygon after it and name that node.")


def _read_cloth(sop, obj, hou, start: int, end: int) -> Tuple[Any, Mesh]:
    where = sop.path()
    geo = _geometry(sop, start, "cloth")
    _refuse_kind(geo, hou, where)
    count = geo.intrinsicValue("pointcount")
    if count > READ_LIMIT:
        raise ClothRefusal(f"{where} has {count:,} points, too many for a cloth simulation. Name a lighter mesh, "
                           f"and put the detail back afterwards.")
    mesh = Mesh()
    flat, m = geo.pointFloatAttribValues("P"), _matrix(obj, hou, start)
    if not math.isfinite(sum(flat)):
        raise ClothRefusal(f"{where} has a point without a valid position. Clean the mesh first.")
    mesh.points = _to_world(flat, m)
    mesh.low, mesh.high = _box(mesh.points)
    # Sides along the object's own axes: a turned square is no longer than a straight one.
    mesh.longest = max((max(flat[i::3]) - min(flat[i::3])) * math.hypot(*m[4 * i:4 * i + 3]) for i in range(3))
    mesh.moves = _moves(sop, obj, hou, start, end)
    mesh.has_uv = geo.findVertexAttrib("uv") is not None or geo.findPointAttrib("uv") is not None
    mesh.face_count = geo.intrinsicValue("primitivecount")
    mesh.corner_count = geo.intrinsicValue("vertexcount")
    _read_faces(mesh, geo, where)
    spot = _find_doubled(mesh)
    if len(mesh.faces) == mesh.face_count:      # a gap between two pieces is not cloth
        mesh.longest = max(max((max(flat[3 * n + i] for n in piece) - min(flat[3 * n + i] for n in piece))
                               * math.hypot(*m[4 * i:4 * i + 3]) for i in range(3)) for piece in _pieces(mesh, spot))
    return geo, mesh


def _read_faces(mesh: Mesh, geo, where: str) -> None:
    """Edge lengths and face shapes, on faces spread evenly through a large mesh."""
    step = max(1, math.ceil(mesh.face_count / FACES_READ))
    edges: List[float] = []
    spans: List[float] = []
    at = mesh.points
    used = set()
    for i in range(0, mesh.face_count, step):
        prim = geo.prim(i)
        if not prim.isClosed():
            raise ClothRefusal(f"{where} holds curves (open polygons). A cloth needs a closed polygon surface.")
        face = [v.point().number() for v in prim.vertices()]
        used.update(face)
        if len(face) < 3:
            continue
        mesh.faces.append(face)
        mesh.most_sides = max(mesh.most_sides, len(face))
        edges += [math.dist(at[a], at[b]) for a, b in zip(face, face[1:] + face[:1])]
        if len(face) > 4:
            low, high = _box([at[n] for n in face])
            spans.append(math.dist(low, high))
    loose = len(at) - len(used)
    if step == 1 and loose:
        raise ClothRefusal(f"{where} has {loose:,} loose point{'s' if loose > 1 else ''} that no face uses, which "
                           f"would throw off its size and its pins. Add a Clean with Remove Unused Points after it "
                           f"and name that node.")
    edges = sorted(e for e in edges if e > 0.0)
    if not edges or mesh.longest <= 0.0:
        raise ClothRefusal(f"{where} has no size: every face I read is flattened to a point.")
    mesh.median = edges[len(edges) // 2]
    mesh.uneven = edges[int(0.95 * (len(edges) - 1))] > 3.0 * edges[int(0.05 * (len(edges) - 1))]
    mesh.big_ngon = max(spans, default=0.0) > 3.0 * mesh.median


def _find_doubled(mesh: Mesh) -> List[Tuple[int, int, int]]:
    """Points on the same spot, and whether the surface is closed once they are joined.
    Returns the spot of each point."""
    mesh.fuse_at = min(0.001, 0.1 * mesh.median)
    same = min(mesh.fuse_at, 1e-5 * mesh.longest)       # the same spot, not just a small edge
    spot = [(round(x / same), round(y / same), round(z / same)) for x, y, z in mesh.points]
    mesh.welded, mesh.spots = len(set(spot)), spot
    if len(mesh.faces) < mesh.face_count:
        return spot
    uses: Dict[frozenset, int] = {}
    for face in mesh.faces:
        for a, b in zip(face, face[1:] + face[:1]):
            pair = frozenset((spot[a], spot[b]))
            if len(pair) == 2:
                uses[pair] = uses.get(pair, 0) + 1
    mesh.closed = all(n > 1 for n in uses.values())
    return spot


def _pieces(mesh: Mesh, spot: Sequence[Tuple[int, int, int]]) -> List[List[int]]:
    """The points of each connected piece. Points on the same spot count as joined."""
    root = {s: s for s in spot}

    def top(s):
        while root[s] != s:
            root[s] = s = root[root[s]]
        return s
    for face in mesh.faces:
        for n in face[1:]:
            root[top(spot[n])] = top(spot[face[0]])
    pieces: Dict[Tuple[int, int, int], List[int]] = {}
    for n, s in enumerate(spot):
        pieces.setdefault(top(s), []).append(n)
    return list(pieces.values())


# ------------------------------------------------------------------ choosing the mesh


def _finer(mesh: Mesh, where: str) -> Dict[str, Any]:
    """{"how": "", "subdivide" or "remesh", "depth", "edge": final median edge, "points"}."""
    points = len(mesh.points) if mesh.moves else mesh.welded
    keep = {"how": "", "depth": 0, "edge": mesh.median, "points": points}
    if mesh.longest / mesh.median >= EDGES_ENOUGH and not mesh.big_ngon:
        return keep
    if mesh.most_sides > 4 and mesh.moves:
        raise ClothRefusal(f"{where} moves and has faces with more than four corners. A remesh would change its points "
                           f"on every frame. Make its faces quads or triangles first, or freeze it with a Time Shift.")
    if mesh.most_sides > 4 or (mesh.uneven and not mesh.moves):
        area = _area(mesh) * mesh.face_count / len(mesh.faces)
        edge = max(mesh.longest / EDGES_WANTED, math.sqrt(area / (0.866 * MOST_POINTS)))
        return {"how": "remesh", "depth": 0, "edge": edge, "points": max(points, int(area / (0.866 * edge * edge)))}
    depth = max(1, round(math.log2(EDGES_WANTED * mesh.median / mesh.longest)))
    while depth and _subdivided(points, mesh, depth) > MOST_POINTS:
        depth -= 1
    if not depth:
        return keep
    return {"how": "subdivide", "depth": depth, "edge": mesh.median / 2 ** depth,
            "points": _subdivided(points, mesh, depth)}


def _subdivided(points: int, mesh: Mesh, depth: int) -> int:
    """Points after ``depth`` levels: each level adds one for every edge and every face.
    Edges are counted as an open sheet's, which is right to a few points."""
    faces, corners = mesh.face_count, mesh.corner_count
    edges = points + faces - 1
    for _ in range(depth):
        points, edges, faces, corners = points + edges + faces, 2 * edges + corners, corners, 4 * corners
    return points


def _face_area(face: Sequence[int], at: Sequence[Vec]) -> float:
    total = [0.0, 0.0, 0.0]
    o = at[face[0]]
    for a, b in zip(face[1:], face[2:]):
        u, v = [p - q for p, q in zip(at[a], o)], [p - q for p, q in zip(at[b], o)]
        total[0] += u[1] * v[2] - u[2] * v[1]
        total[1] += u[2] * v[0] - u[0] * v[2]
        total[2] += u[0] * v[1] - u[1] * v[0]
    return 0.5 * math.hypot(*total)


def _area(mesh: Mesh) -> float:
    return sum(_face_area(f, mesh.points) for f in mesh.faces)


# ------------------------------------------------------------------ pins


class Pins:
    """What the cloth is held by."""

    def __init__(self, group: str = "", chosen: int = 0, held: int = 0, most: int = 0) -> None:
        self.group, self.chosen = group, chosen     # the point group, and how many source points are in it
        self.held, self.most = held, most           # points of the simulated mesh: about, and more is a fault


def _pins(pin: str, geo, mesh: Mesh, fine: Dict[str, Any], where: str) -> Pins:
    if not pin:
        return Pins()
    if pin == "top":
        height = mesh.high[1] - mesh.low[1]
        if height < 0.02 * mesh.longest:
            raise ClothRefusal(f"{where} lies flat, so it has no top edge to pin. Make a point group called pin and "
                               f"say \"pinned\".")
        level = mesh.high[1] - 0.02 * height
        chosen = sum(1 for p in mesh.points if p[1] >= level)
        share = _share_above(mesh, level) if fine["how"] else chosen / len(mesh.points)
        held = max(chosen, round(share * fine["points"]))
        # The area says little about a thin strip, so only the limit below is a fault, with some room.
        name, what, most = TOP_GROUP, "The top 2% of the height", math.ceil(0.3 * fine["points"])
    else:
        name = _pin_group(geo)
        if not name:
            raise ClothRefusal(f"{where} has no point group called pin, pins or pinned. Make one with a Group Create "
                               f"set to Points, or say \"pinned at the top\".")
        members = {p.number() for p in geo.findPointGroup(name).points()}
        chosen, what = len(members), f"The point group {name}"
        if not chosen:
            raise ClothRefusal(f"The point group {name} on {where} is empty, so nothing would be held.")
        held = _held(members, mesh, fine)
        share, most = held / fine["points"], math.ceil((2.0 if fine["how"] == "remesh" else 1.2) * held) + 2
    if share > 0.25:
        raise ClothRefusal(f"{what} holds {chosen:,} of the {len(mesh.points):,} points on {where}, about "
                           f"{share:.0%} of the cloth. Above 25% little is left to move. Pick fewer points." +
                           (" The mesh is made finer, and the edges and faces between the points you chose are held "
                            "too. To hold only corners, subdivide it first and choose them there."
                            if fine["how"] and pin != "top" else ""))
    return Pins(name, chosen, held, most)


def _held(members, mesh: Mesh, fine: Dict[str, Any]) -> int:
    """How many points of the simulated mesh the chosen ones hold: themselves, and what is new
    on an edge or face with every corner chosen. Exact for a subdivided mesh that was read whole."""
    def key(n):                                 # points on one spot are joined, unless the mesh moves
        return n if mesh.moves else mesh.spots[n]
    chosen = {key(n) for n in members}
    if not fine["how"]:
        return len(chosen)
    edges: Dict[frozenset, float] = {}
    inside = area = 0.0
    across = 2 ** (fine["depth"] - 1) if fine["how"] == "subdivide" else 0      # a face first splits at its center
    for face in mesh.faces:
        ring = [key(n) for n in face]
        for a, b, m, n in zip(ring, ring[1:] + ring[:1], face, face[1:] + face[:1]):
            if a != b and a in chosen and b in chosen:
                edges[frozenset((a, b))] = math.dist(mesh.points[m], mesh.points[n])
        if chosen.issuperset(ring):
            inside += 1 + len(face) * (across - 1) * across
            area += _face_area(face, mesh.points)
    more = mesh.face_count / len(mesh.faces)    # a large mesh is read in part
    if fine["how"] == "subdivide":
        return len(chosen) + round(more * (len(edges) * (2 * across - 1) + inside))
    return len(chosen) + round(more * (sum(edges.values()) / fine["edge"] + area / (0.866 * fine["edge"] ** 2)))


def _pin_group(geo) -> str:
    """The point group an artist made for pinning. An empty one still counts as made."""
    return next((n for n in PIN_GROUPS if geo.findPointGroup(n) is not None), "")


def _share_above(mesh: Mesh, level: float) -> float:
    """How much of the surface is above ``level``. The finer mesh isn't there yet, and two of
    a single quad's four points say nothing about how much of it is held."""
    steps = [(i + 0.5) / 16 for i in range(16)]
    total = above = 0.0
    for face in mesh.faces:
        for a, b, c, d in _quads(face):
            size = _face_area((a, b, c, d), mesh.points)
            ya, yb, yc, yd = (mesh.points[n][1] for n in (a, b, c, d))
            hits = sum(1 for u in steps for v in steps
                       if (ya * (1 - u) + yb * u) * (1 - v) + (yd * (1 - u) + yc * u) * v >= level)
            total += size
            above += size * hits / len(steps) ** 2
    return above / total if total else 0.0


def _quads(face: Sequence[int]):
    if len(face) == 4:
        return [tuple(face)]
    return [(face[0], a, b, b) for a, b in zip(face[1:], face[2:])]


# ------------------------------------------------------------------ the collider


class Collider:
    def __init__(self, sop, obj, geo, low: Vec, high: Vec, prepare: str, moves: bool) -> None:
        self.sop, self.obj, self.geo, self.low, self.high = sop, obj, geo, low, high
        self.prepare, self.moves = prepare, moves       # prepare: "", "unpack" or "convert"


def _read_collider(sop, obj, hou, start: int, end: int) -> Collider:
    where = sop.path()
    geo = _geometry(sop, start, "collider")
    prims = geo.intrinsicValue("primitivecount")
    if _count(geo, hou, _VOLUMES):
        raise ClothRefusal(f"{where} holds a volume. The cloth collides with polygons, so add a Convert VDB or a "
                           f"Convert set to Polygon and name that node.")
    if not prims or _count(geo, hou, ("NURBSCurve", "BezierCurve")) == prims:
        raise ClothRefusal(f"{where} has no surface for the cloth to land on.")
    prepare = ""
    if _count(geo, hou, _PACKED):
        prepare = "unpack"
    elif _count(geo, hou, ("Polygon",)) < prims:
        prepare = "convert"                 # a default Sphere SOP is one primitive, not polygons
    elif not geo.prim(0).isClosed():
        raise ClothRefusal(f"{where} is a curve. The cloth needs a surface to land on.")
    box = geo.boundingBox()
    a, b = box.minvec(), box.maxvec()
    corners = [c for x in (a[0], b[0]) for y in (a[1], b[1]) for z in (a[2], b[2]) for c in (x, y, z)]
    low, high = _box(_to_world(corners, _matrix(obj, hou, start)))
    return Collider(sop, obj, geo, low, high, prepare, _moves(sop, obj, hou, start, end))


#: Three directions, none along an axis, so a ray doesn't run through a row of edges.
_RAYS = ((0.0131, 1.0, 0.0217), (1.0, 0.0173, 0.0119), (0.0197, 0.0151, -1.0))


def _starts_inside(mesh: Mesh, collider: Collider, hou, start: int) -> Tuple[int, int, int]:
    """(points inside, points checked, points that needed a check). A point is inside when a
    ray leaves the collider an odd number of times in all three directions, so an open
    surface is rarely taken for a solid one."""
    spots = mesh.points + [tuple(sum(mesh.points[n][k] for n in f) / len(f) for k in range(3)) for f in mesh.faces]
    near = [p for p in spots if all(l < v < h for l, v, h in zip(collider.low, p, collider.high))]
    near = near[::max(1, math.ceil(len(near) / INSIDE_POINTS))]
    if not near:
        return 0, 0, 0
    if collider.obj is not None:
        back = collider.obj.worldTransformAtTime(hou.frameToTime(start)).inverted().asTuple()
        near = _to_world([c for p in near for c in p], back)
    box = collider.geo.boundingBox()
    skip = 1e-5 * max(box.sizevec())        # step past the face just hit
    inside = checked = 0
    stop = time.monotonic() + INSIDE_SECONDS
    for p in near:
        if time.monotonic() > stop:
            break
        checked += 1
        inside += all(_crossings(collider.geo, p, d, skip, hou) % 2 for d in _RAYS)
    return inside, checked, len(near)


def _crossings(geo, origin: Vec, direction: Vec, skip: float, hou) -> int:
    at, count = hou.Vector3(origin), 0
    for count in range(64):
        hit, normal, uvw = hou.Vector3(), hou.Vector3(), hou.Vector3()
        if geo.intersect(at, hou.Vector3(direction), hit, normal, uvw, min_hit=skip, tolerance=0.1 * skip) < 0:
            return count
        at = hit
    return count


# ------------------------------------------------------------------ what to say about it


def _notes(mesh: Mesh, fine: Dict[str, Any], pin: str, geo, collider: Optional[Collider]) -> List[str]:
    says: List[str] = []
    if mesh.moves:
        says.append("The source moves. The cloth takes its shape on the start frame, and only pinned points follow "
                    "the movement after that.")
    if mesh.doubled and mesh.moves:
        says.append(f"{mesh.doubled:,} points sit on top of others, and I don't join points on a source that moves. "
                    f"The cloth will come apart there unless you fuse the source.")
    elif mesh.doubled:
        says.append(f"{mesh.doubled:,} points sat on top of others and are joined, or the cloth would fall apart there.")
    if fine["how"] == "subdivide":
        says.append(f"The mesh was too coarse to fold, so it is subdivided to about {fine['points']:,} points. "
                    f"The shape is the same.")
    elif fine["how"] == "remesh":
        says.append(f"The faces were too coarse or uneven to fold, so it is remeshed to about {fine['points']:,} "
                    f"points. Point numbers change" + (", and the UVs may shift a little." if mesh.has_uv else "."))
    elif mesh.longest / mesh.median < EDGES_ENOUGH:
        says.append(f"The mesh is coarse, but a finer one would pass {MOST_POINTS:,} points, so it is used as it is. "
                    f"Expect large folds.")
    if not fine["how"] and mesh.uneven:
        says.append("Its faces differ a lot in size, and the large ones will bend stiffly.")
    if mesh.closed:
        says.append("It is a closed shape, so it falls like an empty bag.")
    if len(mesh.faces) < mesh.face_count:
        says.append(f"I measured {len(mesh.faces):,} of its {mesh.face_count:,} faces. I didn't check whether it is "
                    f"a closed shape or has loose points.")
    if mesh.longest < 0.02 or mesh.longest > 100.0:
        says.append(f"It is {mesh.longest:.3g} m across at Houdini's scale of one unit per meter. Cloth settings "
                    f"depend on size, so check that this is right.")
    if fine["points"] > 100_000:
        says.append(f"About {fine['points']:,} points will simulate slowly.")
    made_group = _pin_group(geo)
    if made_group and not pin:
        says.append(f"It has a point group called {made_group}, which isn't used. Say \"pinned\" to hold it.")
    if collider is not None:
        says += _collider_notes(mesh, collider, bool(pin))
    return says


def _collider_notes(mesh: Mesh, collider: Collider, pinned: bool) -> List[str]:
    says, where = [], collider.sop.path()
    if collider.prepare == "unpack":
        says.append(f"{where} is packed, so the cloth collides with an unpacked copy.")
    elif collider.prepare == "convert":
        says.append(f"{where} isn't polygons, so the cloth collides with a polygon copy.")
    if collider.moves or pinned:
        return says
    aside = any(mesh.high[k] < collider.low[k] or mesh.low[k] > collider.high[k] for k in (0, 2))
    if aside or mesh.high[1] < collider.low[1]:
        says.append(f"The cloth doesn't start above {where}, so it will fall past it.")
    return says


def _inside_note(mesh: Mesh, collider: Collider, hou, start: int) -> str:
    where = collider.sop.path()
    if collider.prepare == "unpack":
        return f"I didn't check whether the cloth starts inside {where}."       # rays miss packed pieces
    try:
        inside, checked, wanted = _starts_inside(mesh, collider, hou, start)
    except Exception:  # noqa: BLE001 -- a warning less, not a failed build
        logger.warning("start inside %s not checked", where, exc_info=True)
        return f"I couldn't check whether the cloth starts inside {where}."
    if inside:
        return (f"The cloth starts inside {where}: {inside} of the {checked} spots I checked there. Move them apart "
                f"first, or it will stick or jump.")
    if checked < wanted:
        return f"I checked {checked} of {wanted} spots for a start inside {where} and found none."
    return ""


def _ground(mesh: Mesh, clear: float, collider: Optional[Collider], pinned: bool) -> Optional[float]:
    """The ground plane's height, or None. At 0 when the cloth starts more than ``clear``
    above it and it doesn't cover the collider. With nothing else to stop the cloth, half its size below."""
    if mesh.low[1] > clear and (collider is None or collider.high[1] > 0.0):
        return 0.0
    if collider is None and not pinned:
        return mesh.low[1] - 0.5 * mesh.longest
    return None


# ------------------------------------------------------------------ building


def _merge(home, path: str, name: str, role: str, rec, hou):
    node = recipes.create(home, "object_merge", name, rec, role, hou)
    set_parm(node, "objpath1", path, rec.parms)
    set_menu(node, "xformtype", "local", rec.parms)     # into this object: world space
    return node


def _after(node, base: str, name: str, role: str, rec, hou):
    new = recipes.create(node.parent(), base, name, rec, role, hou)
    new.setInput(0, node)
    return new


_PIN_WEIGHT = "synapse_pin"
#: A Subdivide in 22.0.508 puts nearly every new point of a face in a point group that one corner is in: 2 pins
#: became 3,136 of 4,225. A number is blended instead, so it is 1 only between points that were all chosen.
_KEEP_PINS = """// Hold the points you chose, and what lies on an edge or face between them.
setpointgroup(0, "{group}", @ptnum, f@{weight} > 0.999);
if (@ptnum == 0) removepointattrib(0, "{weight}");"""


def _prepare_cloth(node, mesh: Mesh, fine: Dict[str, Any], pin: str, pin_group: str, start: int, rec, hou):
    """Fuse, finer mesh and pins, each only where needed. Returns the last node."""
    if mesh.doubled and not mesh.moves:
        node = _after(node, "fuse", "join_points", "fuse", rec, hou)
        set_menu(node, "snaptype", "distancesnap", rec.parms)
        set_parm(node, "tol3d", mesh.fuse_at, rec.parms)
    carry = bool(fine["how"] and pin == "group")
    if carry:
        node = _after(node, "attribwrangle", "mark_pins", "mark_pins", rec, hou)
        set_menu(node, "class", "point", rec.parms)
        set_parm(node, "snippet", f'f@{_PIN_WEIGHT} = inpointgroup(0, "{pin_group}", @ptnum);', rec.parms)
    if fine["how"] == "subdivide":
        node = _after(node, "subdivide", "finer_mesh", "finer", rec, hou)
        set_menu(node, "algorithm", "osdbilinear", rec.parms)       # splits faces, keeps the shape
        set_parm(node, "iterations", fine["depth"], rec.parms)
    elif fine["how"] == "remesh":
        node = _after(node, "remesh", "finer_mesh", "finer", rec, hou)
        set_menu(node, "sizing", "uniform", rec.parms)
        set_parm(node, "targetsize", fine["edge"], rec.parms)
        if pin_group and pin != "top":
            set_parm(node, "hard_points", pin_group, rec.parms)     # or the held points could go
    if carry:
        node = _after(node, "attribwrangle", "keep_pins", "keep_pins", rec, hou)
        set_menu(node, "class", "point", rec.parms)
        set_parm(node, "snippet", _KEEP_PINS.format(group=pin_group, weight=_PIN_WEIGHT), rec.parms)
    return _group_top(node, mesh, start, rec, hou) if pin == "top" else node


def _group_top(node, mesh: Mesh, start: int, rec, hou):
    moving = node
    if mesh.moves:          # picked once on the start frame, or the group would change as it moves
        node = _after(node, "timeshift", "start_pose", "start_pose", rec, hou)
        clear_keyframes(node, "frame")
        set_parm(node, "frame", float(start), rec.parms)
    node = _after(node, "groupcreate", "top_edge", "top", rec, hou)
    size = [h - l for l, h in zip(mesh.low, mesh.high)]
    room = 0.1 * mesh.longest
    band = 0.02 * size[1]
    set_parm(node, "groupname", TOP_GROUP, rec.parms)
    set_menu(node, "grouptype", "point", rec.parms)
    set_parm(node, "groupbounding", 1, rec.parms)
    set_menu(node, "boundtype", "usebbox", rec.parms)
    set_parm(node, "size", [size[0] + room, band + room, size[2] + room], rec.parms)
    set_parm(node, "t", [(mesh.low[0] + mesh.high[0]) / 2, mesh.high[1] - band + (band + room) / 2,
                         (mesh.low[2] + mesh.high[2]) / 2], rec.parms)
    if not mesh.moves:
        return node
    copy = _after(moving, "groupcopy", "keep_top_edge", "keep_top", rec, hou)
    copy.setInput(1, node)
    set_parm(copy, "pointgroups", TOP_GROUP, rec.parms)
    return copy


def _radius(edge: float) -> float:
    """What Calculate Uniform with an Edge Length Scale of 0.25 puts on each point: an eighth of
    an edge (0.0045918 for edges of 0.036735, measured in 22.0.508). Vellum's pscale is a radius,
    so the cloth is twice that thick, a quarter of an edge, and neighboring points don't touch."""
    return 0.125 * edge


def _bend_power(hou) -> str:
    """The power of ten for the bend stiffness: the formula in SideFX's Configure Cloth, read in
    22.0.508. It is -4 while a unit is a meter and a kilogram, and rises when the scene's units
    make a weight per area a smaller number. The menu ends at -10 and 10."""
    scale = float(hou.scaleFromMKS("kg1m-2"))
    return str(max(-10, min(10, round(-4 - math.log10(scale)))))


def _simulate(cloth, collider, edge: float, longest: float, pin_group: str, ground: Optional[float],
              start: int, rec, hou):
    """Constraints and solver, with every value set here: a node made from Python gets none
    of what the Tab menu's Configure Cloth sets. The values are that tool's, as read in 22.0.508."""
    home = cloth.parent()
    radius = _radius(edge)
    con = recipes.create(home, "vellumconstraints", "cloth_constraints", rec, "constraints", hou)
    con.setInput(0, cloth)
    set_menu(con, "constrainttype", "cloth", rec.parms)
    set_menu(con, "domass", "calcvarying", rec.parms)
    set_parm(con, "density", 0.1, rec.parms)
    set_menu(con, "dothickness", "calcuniform", rec.parms)      # follows the mesh when it is changed later
    set_parm(con, "thicknessscale", 0.25, rec.parms)
    set_menu(con, "stretchtype", "distance", rec.parms)
    set_parm(con, "stretchstiffness", 1.0, rec.parms)
    set_menu(con, "stretchstiffnessexp", "10", rec.parms)
    set_parm(con, "stretchdampingratio", 0.001, rec.parms)
    # Softer when squeezed than when pulled: a mesh this coarse folds instead of locking up.
    set_parm(con, "docompress", 1, rec.parms)
    set_parm(con, "compressstiffness", 1.0, rec.parms)
    set_menu(con, "compressstiffnessexp", "7", rec.parms)
    # Names for the constraints, so that an artist can change them during the simulation.
    set_parm(con, "dostretchgrp", 1, rec.parms)
    set_parm(con, "stretchgrp", "stretch", rec.parms)
    set_parm(con, "dobendgrp", 1, rec.parms)
    set_parm(con, "bendgrp", "bend", rec.parms)
    set_parm(con, "bendstiffness", 1.0, rec.parms)
    set_menu(con, "bendstiffnessexp", _bend_power(hou), rec.parms)
    set_parm(con, "benddampingratio", 0.01, rec.parms)
    if pin_group:
        set_parm(con, "pingroup", pin_group, rec.parms)
        set_menu(con, "pintype", "hard", rec.parms)
        set_parm(con, "matchanimation", 1, rec.parms)

    solver = recipes.create(home, "vellumsolver", "cloth_solver", rec, "solver", hou)
    solver.setInput(0, con, 0)
    solver.setInput(1, con, 1)
    if collider is not None:
        solver.setInput(2, collider)        # where SideFX documents it
    clear_keyframes(solver, "startframe")
    set_parm(solver, "startframe", start, rec.parms)
    set_parm(solver, "substeps", 5, rec.parms)
    # A correction travels about one edge per iteration, so it has to cross the cloth.
    set_parm(solver, "niter", min(300, max(100, round(1.4 * longest / edge))), rec.parms)
    # The collider's own radius: the default 0.01 would hold a small cloth in the air, and more a large one.
    set_parm(solver, "thickness", min(2.0 * radius, 0.01), rec.parms)
    set_parm(solver, "useground", 0 if ground is None else 1, rec.parms)
    if ground is not None:
        set_parm(solver, "groundpos", [0.0, float(ground), 0.0], rec.parms)
    return con, solver, radius


def _test_scene(home, rec, hou):
    """(sheet, ball): 1.8 m of cloth, 2,500 points, 10 cm above a ball 1 m across."""
    sheet = recipes.create(home, "grid", "sheet", rec, "source", hou)
    set_menu(sheet, "orient", "zx", rec.parms)
    set_parm(sheet, "size", [1.8, 1.8], rec.parms)
    set_parm(sheet, "rows", 50, rec.parms)
    set_parm(sheet, "cols", 50, rec.parms)
    set_parm(sheet, "t", [0.0, 1.1, 0.0], rec.parms)
    set_parm(sheet, "r", [0.0, 20.0, 0.0], rec.parms)
    ball = recipes.create(home, "sphere", "ball", rec, "collider", hou)
    set_menu(ball, "type", "polymesh", rec.parms)
    set_parm(ball, "rad", [0.5, 0.5, 0.5], rec.parms)
    set_parm(ball, "t", [0.0, 0.5, 0.0], rec.parms)
    set_parm(ball, "rows", 25, rec.parms)
    set_parm(ball, "cols", 48, rec.parms)
    return sheet, ball


def _frames(hou) -> Tuple[int, int]:
    start, end = (int(round(float(hou.text.expandString(v)))) for v in ("$FSTART", "$FEND"))
    return start, max(start, end)


def _material(obj, home, hou, rec) -> None:
    """The same material, by its full path: the new object can sit somewhere else."""
    parm = obj.parm("shop_materialpath") if obj is not None else None
    path = parm.evalAsString() if parm is not None else ""
    if path:
        found = obj.node(path)
        set_parm(home, "shop_materialpath", found.path() if found is not None else path, rec.parms)


def make(hou, source: str = "", collider: str = "", pin: str = "") -> Dict[str, Any]:
    """Build the cloth. ``source`` "" is the test scene. ``pin``: "", "top" or "group".
    Raises :class:`ClothRefusal` before anything is built. When a later step fails, what it
    made is removed, the source is shown again and the error is raised."""
    if pin not in ("", "top", "group"):
        raise ValueError(f"pin is {pin!r}")
    start, end = _frames(hou)
    if not source.strip():
        if collider.strip() or pin:
            raise ClothRefusal("Which object should become the cloth? Select it or name it.")
        last = start + TEST_FRAMES - 1
        return _make_test(hou, start, min(end, last) if end > start else last)

    sop, obj = _find_sop(hou, source, "cloth")
    old = _home_of(sop)
    if old is not None:
        first = _about(old).get("source")
        raise ClothRefusal(f"{old.path()} is already a cloth that SYNAPSE made." +
                           (f" To build another, name what it came from: {first}." if first else ""))
    hits = _find_sop(hou, collider, "collider") if collider.strip() else None
    if hits is not None and hits[0].path() == sop.path():
        raise ClothRefusal(f"{sop.path()} can't be both the cloth and what it lands on. Name two different ones.")

    geo, mesh = _read_cloth(sop, obj, hou, start, end)
    fine = _finer(mesh, sop.path())
    pins = _pins(pin, geo, mesh, fine, sop.path())
    body = _read_collider(hits[0], hits[1], hou, start, end) if hits is not None else None
    notes = _notes(mesh, fine, pin, geo, body)
    if pin == "group" and pins.held > pins.chosen:
        notes.append(f"The finer mesh is also held along the edges between the points you chose, about "
                     f"{pins.held:,} points in all.")
    if body is not None:
        notes += [n for n in [_inside_note(mesh, body, hou, start)] if n]
    twin = next((n.path() for n in hou.node("/obj").children()
                 if _about(n).get("source") == sop.path() and n.isDisplayFlagSet()), "")
    if twin:
        notes.append(f"{twin} is a cloth from the same source and is still shown, so the two overlap. Hide one of them.")
    ground = _ground(mesh, 2.0 * _radius(fine["edge"]), body, bool(pin))

    # Hiding the source would also hide a collider that lives in the same object.
    same_object = body is not None and obj is not None and body.obj is not None and body.obj.path() == obj.path()
    shown = obj is not None and obj.isDisplayFlagSet() and obj.displayNode() is not None \
        and obj.displayNode().path() == sop.path()

    def nodes(home, rec):
        _material(obj, home, hou, rec)
        cloth = _prepare_cloth(_merge(home, sop.path(), "cloth_source", "source", rec, hou), mesh, fine, pin,
                               pins.group, start, rec, hou)
        hit = None
        if body is not None:
            hit = _merge(home, body.sop.path(), "collider_source", "collider", rec, hou)
            if body.prepare == "unpack":
                hit = _after(hit, "unpack", "collider_unpacked", "collider", rec, hou)
                set_parm(hit, "limit_iterations", 0, rec.parms)         # packed inside packed too
            elif body.prepare == "convert":
                hit = _after(hit, "convert", "collider_polygons", "collider", rec, hou)
                set_menu(hit, "totype", "poly", rec.parms)
        return cloth, hit

    name = (obj if obj is not None else sop).name() + "_cloth"
    return _build(hou, name, nodes, edge=fine["edge"], longest=mesh.longest, points=fine["points"], ground=ground,
                  pins=pins, frames=(start, end), source=sop.path(),
                  collider=body.sop.path() if body is not None else "", notes=notes,
                  hide=obj if shown and not same_object else None)


def _make_test(hou, start: int, end: int) -> Dict[str, Any]:
    return _build(hou, "cloth_test", lambda home, rec: _test_scene(home, rec, hou), edge=1.8 / 49, longest=1.8,
                  points=2500, ground=0.0, pins=Pins(), frames=(start, end), source="", collider=None,
                  notes=[], hide=None)


def _build(hou, name: str, nodes, *, edge: float, longest: float, points: int, ground: Optional[float],
           pins: Pins, frames: Tuple[int, int], source: str, collider: Optional[str],
           notes: List[str], hide) -> Dict[str, Any]:
    start, end = frames
    rec = recipes._Recorder("vellum_cloth")
    with undo_record.build("SYNAPSE: Vellum cloth", hou.undos) as step:
        home = hou.node("/obj").createNode("geo", name)
        try:
            home.setDisplayFlag(False)          # nothing cooks while it is half built
            cloth, hit = nodes(home, rec)
            con, solver, thickness = _simulate(cloth, hit, edge, longest, pins.group, ground, start, rec, hou)
            made = recipes.cache_sim_versioned(solver, name=home.name() + "_cache", frame_range=frames, cache_type="vellumio",
                                               streams=3, hou_module=hou)
            cache = hou.node(made["cache_node"])
            cache.setDisplayFlag(True)
            cache.setRenderFlag(True)
            home.setUserData(KEY, json.dumps({
                "constraints": con.name(), "solver": solver.name(), "cache": cache.name(),
                "collider": hit.name() if hit is not None else "", "ground": ground, "thickness": thickness,
                "start": start, "source": source,
                "pins": {"group": pins.group, "chosen": pins.chosen if pins.group != TOP_GROUP else None,
                         "held": pins.held, "most": pins.most} if pins.group else None}))
            arrange_children(home)
            place_node(home)
            step.made = undo_record.ids(home)
            # On display past the start frame, Houdini would simulate up to the playhead to
            # draw it, before anyone pressed play.
            shows = hou.frame() <= start
            home.setDisplayFlag(shows)
            if hide is not None and shows:
                hide.setDisplayFlag(False)
        except Exception:
            if hide is not None:                # it was on display, or it would not be hidden
                hide.setDisplayFlag(True)
            home.destroy()
            raise
        capture.step("cloth_make", [home.path()] + ([hide.path()] if hide is not None and shows else []), hou)
        return {"home": home.path(), "source": source, "sim": solver.path(), "constraints": con.path(),
                "solver": solver.path(), "cache": cache.path(), "check": "check the cloth", "frames": [start, end],
                "hidden": not shows, "hid_source": hide is not None and shows, "ground": ground,
                "collider": hit.path() if collider is None else collider, "pinned": pins.chosen, "points": points,
                "notes": notes}


# ------------------------------------------------------------------ the reply


def words(made: Dict[str, Any]) -> str:
    """What was built, what to do next, and what the artist should know about it."""
    a, b = made["frames"]
    if made["source"]:
        first = f"Cloth: {made['source']} is now a light cloth in {made['home']}, as one undo step."
        lands = f" It collides with {made['collider']}." if made["collider"] else ""
    else:
        first = f"Cloth test: a light sheet of {made['points']:,} points falls over a ball in {made['home']}, as one undo step."
        lands = ""
    held = (f" {made['pinned']:,} of the source's points are pinned, and follow it if it moves." if made["pinned"] else "")
    ground = made["ground"]
    floor = (" There is no ground plane." if ground is None else
             f" The ground is at a height of {_height(ground)}.")
    play = (f"Go to frame {a}" + (f", turn on the display flag of {made['home']}" if made["hidden"] else "") +
            " and press play. The simulation starts on that frame, and nothing was simulated or written yet.")
    if made["hid_source"]:
        play += " The source object is hidden so the two don't overlap."
    elif made["hidden"] and made["source"]:
        play += " Hide the source object if the two overlap."
    parts = [first + lands + held + floor, play]
    if made["notes"]:
        parts.append("\n".join("- " + n for n in made["notes"]))
    parts.append(f"To see how it behaves, say \"check the cloth\". To write frames {a} to {b} to disk, say "
                 f"\"cache the sim\". SYNAPSE asks before it writes.")
    return "\n\n".join(parts)


def _height(value: float) -> str:
    return f"{value:.3g}" if value else "0"


def find(hou, path: str = "", key: str = KEY) -> Any:
    """The cloth object (or another setup's, by ``key``) at or above ``path``, else the only one in /obj, else None."""
    node = hou.node(path) if path else None
    home = _home_of(node, key) if node is not None else None
    if home is not None:
        return home
    homes = [n for n in hou.node("/obj").children() if _about(n, key)]
    return homes[0] if len(homes) == 1 else None
