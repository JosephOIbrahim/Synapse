"""Checks a polygon mesh: edges, face order, pinched points, slivers, folds, closed pieces.

No ``hou`` import. ``read_houdini`` is the only part that talks to Houdini, through the node or
geometry it is given, and it changes nothing. Given ``hou`` too, it reads a big mesh much faster. Points are (x, y, z); a face is a list of point
numbers in the order Houdini gives its vertices.

Face order: Houdini runs a face clockwise seen from outside (``HOUDINI_SIGN``), so the textbook
signed volume is negative there. ``face_order_sign`` measures that on the mesh's own faces
instead of trusting it. The order is a rule of the program, so an inside-out mesh gives the same
sign and is still caught by its volume.
"""
from __future__ import annotations

import itertools
import logging
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

HOUDINI_SIGN = -1
FACE_BUDGET = 200_000
CORNERS_PER_FACE = 8          # budget on corners, so a few enormous faces can't stall the read
FOLD_DEGREES = 150.0          # good shapes start to be caught at 120
CROSS_MARGIN = 0.05              # two edges of a face cross only this far in from their ends
CROSS_BENT = 0.2                 # a face with more than four corners is searched only when about this flat
CROSS_PAIRS = 6_000_000           # most pairs of edges compared in the search for crossed faces, a few seconds
JOIN = 1e-6                   # open edges this close, against the mesh's size, meet but aren't joined
HOLE_EDGES = 6                # an opening this small, level with the faces around it, is noted by itself
HOLE_FACES = 24               # ... unless its piece has fewer faces than this
INSIDE_FACES = 1_000_000      # most faces looked at to tell a hollow from a piece that is inside out
BOX_PAIRS = 5_000_000         # most pairs of piece bounds compared for that, a second or two
SLIVER = 1e-7                 # area <= SLIVER * the face's own longest edge, squared

#: Attributes of the bulk read, on a copy only.
POINT_NUMBER, FACE_NUMBER, FACE_NORMAL = OUR_NAMES = "synapse_point", "synapse_face", "synapse_normal"
#: Settings of the bulk read's nodes. All that it rests on are given, none left to a default.
#: Sort: points and faces stay, corners are stored in the order they run around each face.
ORDER = {"ptsort": 0, "pointreverse": 0, "usepointindices": 0, "primsort": 0, "primreverse": 0,
         "useprimindices": 0, "vertexprimorder": 1}
#: Normal: one per face, Houdini's own.
NORMAL = {"overridenormal": 1, "normalattrib": FACE_NORMAL, "docompute": 1, "type": 2, "origifzero": 0,
          "normalize": 1, "reverse": 0}
#: Attribute Promote to corners.
PROMOTE = {"outclass": 3, "method": 8, "usepieceattrib": 0, "doindexattrib": 0, "useoutname": 0, "deletein": 1}
ASKED = 20_000                # most faces asked one by one when their normal can't settle the order, about 3 s
NOT_ASKED, MIXED = "not asked for", "there is more here than closed polygons"      # no fault


@dataclass
class Mesh:
    """What was read. Only ``points`` and ``faces`` are needed."""

    points: Sequence = ()
    faces: Sequence = ()
    names: Optional[Sequence[str]] = None      # piece name per face, "" for none
    normals: Optional[Sequence] = None         # shading normal per corner, in face order
    uv: Optional[Sequence] = None              # (u, v, ...) per corner, in face order
    sign: Optional[int] = HOUDINI_SIGN         # +1 counter-clockwise from outside, -1 clockwise
    numbers: Optional[Sequence[int]] = None    # the program's number for each face
    unsettled: Sequence[str] = ()              # corner attributes there but not read
    unread_faces: int = 0
    unread: List[str] = field(default_factory=list)    # what was left out, in plain words
    way: str = ""                              # "bulk", or "face by face: " and why


# ------------------------------------------------------------------ math

def newell(points, face):
    """Area vector of a flat face (length = area). Right for concave and keyhole faces."""
    ax, ay, az = points[face[0]]          # relative to a corner, so far-off objects keep precision
    n = len(face)
    if n == 3 or n == 4:                  # half the cross product of the edges or the diagonals
        bx, by, bz = points[face[1]]
        cx, cy, cz = points[face[2]]
        if n == 3:
            ux, uy, uz = bx - ax, by - ay, bz - az
            vx, vy, vz = cx - ax, cy - ay, cz - az
        else:
            dx, dy, dz = points[face[3]]
            ux, uy, uz = cx - ax, cy - ay, cz - az
            vx, vy, vz = dx - bx, dy - by, dz - bz
        return (uy * vz - uz * vy) / 2, (uz * vx - ux * vz) / 2, (ux * vy - uy * vx) / 2
    x = y = z = px = py = pz = 0.0
    for i in range(1, n + 1):
        qx, qy, qz = points[face[i % n]]
        qx, qy, qz = qx - ax, qy - ay, qz - az
        x += py * qz - pz * qy
        y += pz * qx - px * qz
        z += px * qy - py * qx
        px, py, pz = qx, qy, qz
    return x / 2, y / 2, z / 2


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def largest_faces(vectors, count=9):
    """Indices of the faces with the biggest area vectors."""
    return sorted(range(len(vectors)), key=lambda i: -_dot(vectors[i], vectors[i]))[:count]


def face_order_sign(points, faces, face_normals):
    """+1 when faces run counter-clockwise from their front, -1 when clockwise, None if unclear.

    ``face_normals`` maps a face index to the program's own normal for it (unit length).
    Every face given must agree.
    """
    votes = set()
    for i, theirs in face_normals.items():
        ours = newell(points, faces[i])
        size = math.sqrt(_dot(ours, ours))
        agree = _dot(ours, theirs)
        if size and abs(agree) > 0.5 * size:
            votes.add(1 if agree > 0 else -1)
    return votes.pop() if len(votes) == 1 else None


def _backed(faces):
    """Faces with another face right behind them: the same corners, run the other way."""
    same: Dict[Any, List[int]] = {}
    for i, face in enumerate(faces):
        same.setdefault(frozenset(face), []).append(i)
    found = set()
    for corners, ids in same.items():
        if len(ids) == 2 and len(corners) > 2:
            front, back = faces[ids[0]], list(faces[ids[1]])[::-1]
            at = back.index(front[0])
            if back[at:] + back[:at] == list(front):
                found.update(ids)
    return found


def _find(up, a):
    while up[a] != a:
        up[a] = up[up[a]]
        a = up[a]
    return a


def measure(points, faces, sign=HOUDINI_SIGN):
    """Facts about the whole mesh plus ``shells``, one for each piece joined by edges.

    Element lists hold face indices, point numbers, or edges as (point, point).
    A shell's ``volume`` and ``holes`` are None unless it is closed.
    """
    if not faces:
        raise ValueError("no faces")
    flat, face_of, after = [], [], []
    for i, face in enumerate(faces):
        start, n = len(flat), len(face)
        flat.extend(face)
        face_of.extend([i] * n)
        after.extend(range(start + 1, start + n))
        if n:
            after.append(start)
    count = len(points)
    used = set(flat)
    if not used or min(used) < 0 or max(used) >= count:
        raise ValueError("a face names a point that is not there")
    columns = list(zip(*[points[p] for p in used]))
    low, high = [min(c) for c in columns], [max(c) for c in columns]
    size = math.dist(low, high)

    vectors = [newell(points, f) if len(f) > 2 else (0.0, 0.0, 0.0) for f in faces]
    areas = [math.hypot(*v) for v in vectors]

    head, extra, repeated = {}, {}, set()      # edge -> first corner, and any later corners
    for c, a in enumerate(flat):
        b = flat[after[c]]
        if a == b:
            repeated.add(face_of[c])
            continue
        key = a * count + b if a < b else b * count + a
        if head.setdefault(key, c) != c:
            extra.setdefault(key, []).append(c)
    repeated.update(i for i, f in enumerate(faces) if len(set(f)) < 3)

    shells = list(range(len(faces)))           # faces joined across edges
    fans = list(range(len(flat)))              # corners of one point joined across edges
    open_edges, crowded, disagree = [], [], []
    bad_faces = set()                          # faces touching a crowded or disagreeing edge
    backed = None                              # worked out only when an edge has four faces
    angles = []                                # (cosine, edge, face, face) where two faces meet
    for key, c in head.items():
        more = extra.get(key)
        if more is None:
            open_edges.append(c)
            continue
        i, a, b = face_of[c], flat[c], flat[after[c]]
        for d in more:
            j = face_of[d]
            x, y = _find(shells, i), _find(shells, j)
            if x != y:
                shells[y] = x
            # join the two corners at each end of the edge
            same = flat[d] == a
            for mine, theirs in ((c, d if same else after[d]), (after[c], after[d] if same else d)):
                x, y = _find(fans, mine), _find(fans, theirs)
                if x != y:
                    fans[y] = x
        if len(more) > 1:
            around = [i] + [face_of[d] for d in more]
            if len(more) == 3 and backed is None:
                backed = _backed(faces)
            if len(more) == 3 and backed.issuperset(around):       # inside a double-sided sheet
                continue
            crowded.append((a, b))
            bad_faces.update(around)
            continue
        j = face_of[more[0]]
        if i == j:                             # a keyhole face walks its bridge both ways
            if flat[more[0]] == a:
                disagree.append((a, b))
                bad_faces.add(i)
            continue
        if flat[more[0]] == a:                 # both faces run the edge the same way
            disagree.append((a, b))
            bad_faces.update((i, j))
            continue
        if areas[i] and areas[j]:
            angles.append((_dot(vectors[i], vectors[j]) / (areas[i] * areas[j]), (a, b), i, j))

    first_fan, pinched = {}, set()
    for c, p in enumerate(flat):
        fan = _find(fans, c)
        if first_fan.setdefault(p, fan) != fan:
            pinched.add(p)

    crossed, not_searched, pairs_left = [], 0, CROSS_PAIRS
    for i, f in enumerate(faces):
        n = len(f)
        if n < 4 or not areas[i] or i in repeated:
            continue
        if n > 4:                              # every pair of edges may have to be compared
            if n * n // 2 > pairs_left:
                not_searched += 1
                continue
            pairs_left -= n * n // 2
        if _crosses_itself(points, f, vectors[i]):
            crossed.append(i)
    slivers = []
    for i, area in enumerate(areas):
        if area <= SLIVER * size * size and i not in repeated:    # no edge is longer than ``size``
            f = faces[i]
            longest = max(math.dist(points[a], points[f[k - 1]]) for k, a in enumerate(f))
            if area <= SLIVER * longest * longest:
                slivers.append(i)

    pieces = {}
    for i in range(len(faces)):
        pieces.setdefault(_find(shells, i), []).append(i)
    open_in = Counter(_find(shells, face_of[c]) for c in open_edges)
    edges_in = Counter(_find(shells, face_of[c]) for c in head.values())
    out_shells = []
    for root, ids in pieces.items():
        pts = {p for i in ids for p in faces[i]}
        shell = dict(faces=ids, open=open_in[root], volume=None, holes=None, low=None, high=None,
                     card=False)
        cols = list(zip(*[points[p] for p in pts]))
        if cols:
            shell["low"], shell["high"] = [min(c) for c in cols], [max(c) for c in cols]
        sound = not (open_in[root] or bad_faces.intersection(ids) or repeated.intersection(ids))
        if sound:
            ox, oy, oz = points[faces[ids[0]][0]]
            total = 0.0
            for i in ids:
                x, y, z = points[min(faces[i])]      # the same corner for a face and its back
                v = vectors[i]
                total += (x - ox) * v[0] + (y - oy) * v[1] + (z - oz) * v[2]
            shell["volume"] = (sign or 1) * total / 3
            # encloses nothing: volume is lost in rounding beside area times size
            shell["flat"] = abs(total) / 3 <= 1e-9 * size * sum(areas[i] for i in ids)
            # every face has a twin on the same points: a double-sided card
            shell["card"] = shell["flat"] and set(
                Counter(frozenset(faces[i]) for i in ids).values()) == {2}
            holes = 2 - (len(pts) - edges_in[root] + len(ids))
            if not pinched.intersection(pts) and holes >= 0 and holes % 2 == 0:
                shell["holes"] = holes // 2
        out_shells.append(shell)

    card_faces = {i for shell in out_shells if shell["card"] for i in shell["faces"]}
    fold_cos = math.cos(math.radians(FOLD_DEGREES))
    sharp_cos, sharp_edge = 1.0, None
    turned = Counter()                         # each face's edges that fold back
    for cosine, pair, i, j in angles:
        if i in card_faces:        # the rim of a card is not a fold
            continue
        if cosine < sharp_cos:
            sharp_cos, sharp_edge = cosine, pair
        if cosine < fold_cos:
            turned.update((i, j))
    # One edge folds back on every thin lip, blade and eyelid, and two on a pleat. A face that lies
    # the wrong way over its neighbors does so on more than half of its edges.
    folded = sorted(i for i, n in turned.items() if 2 * n > len(faces[i]))

    open_pairs = [(flat[c], flat[after[c]]) for c in open_edges]
    open_faces = [face_of[c] for c in open_edges]
    openings = _openings(points, open_pairs, open_faces, vectors,
                         {i: n for ids in pieces.values() for n in [len(ids)] for i in ids})
    return dict(
        points=len(used), faces=len(faces), loose=[p for p in range(count) if p not in used],
        open=open_pairs, open_faces=open_faces, openings=openings[0], small_holes=openings[1],
        unjoined=_unjoined(points, open_pairs, open_faces, vectors, size),
        doubled=_doubled(points, faces, vectors),
        crowded=crowded, disagree=disagree, folded=folded, crossed=crossed, not_searched=not_searched, repeated=sorted(repeated),
        pinched=sorted(pinched), slivers=slivers, low=low, high=high, size=size,
        sharpest=math.degrees(math.acos(max(-1.0, min(1.0, sharp_cos)))), sharpest_edge=sharp_edge,
        shells=out_shells)


def _crosses_itself(points, face, normal):
    """Whether two edges of a face cross when it is seen along its normal, as in a bow tie.

    A concave face doesn't cross itself, and neither does a face with a hole cut to its rim. Edges
    that meet close to their ends don't count. A four-sided face on a sharp wrinkle can look crossed
    too, so its two halves must also fold back on each other, whichever way it is split.
    """
    n, (nx, ny, nz) = len(face), normal
    corners = [points[p] for p in face]
    back, turned = 0, 0.0
    for k, (x, y, z) in enumerate(corners):
        a, b = corners[k - 1], corners[(k + 1) % n]
        ax, ay, az, bx, by, bz = x - a[0], y - a[1], z - a[2], b[0] - x, b[1] - y, b[2] - z
        if (ay * bz - az * by) * nx + (az * bx - ax * bz) * ny + (ax * by - ay * bx) * nz < 0:
            back += 1
        if n > 4:
            turned += math.atan2(math.hypot(ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx),
                                 ax * bx + ay * by + az * bz)
    if n == 4 and back != 2:                   # with one such corner a four-sided face is concave
        return False
    if not back and turned < 3 * math.pi:      # once around is 2 pi, a five-pointed star is 4 pi
        return False
    if n == 4:
        fold = math.cos(math.radians(FOLD_DEGREES))
        for k in (0, 1):
            one = newell(corners, (k, k + 1, k + 2))
            two = newell(corners, (k, k + 2, (k + 3) % 4))
            if _dot(one, two) > fold * math.hypot(*one) * math.hypot(*two):
                return False
    # the face's own plane: two directions across the normal
    u = (0.0, nz, -ny) if abs(nx) <= max(abs(ny), abs(nz)) else (-nz, 0.0, nx)
    v = (ny * u[2] - nz * u[1], nz * u[0] - nx * u[2], nx * u[1] - ny * u[0])
    un, vn = math.hypot(*u), math.hypot(*v)
    flat = [(_dot(c, u) / un, _dot(c, v) / vn) for c in corners]
    if n > 4:                                  # a face bent this far may only look crossed
        off = [_dot(c, normal) / math.hypot(nx, ny, nz) for c in corners]
        wide = max(max(p[k] for p in flat) - min(p[k] for p in flat) for k in (0, 1))
        if max(off) - min(off) > CROSS_BENT * wide:
            return False
    edges = [(flat[k], flat[(k + 1) % n]) for k in range(n)]
    low, high = CROSS_MARGIN, 1 - CROSS_MARGIN
    for i, ((ax, ay), (bx, by)) in enumerate(edges):
        rx, ry = bx - ax, by - ay
        for (cx, cy), (dx, dy) in edges[i + 2:n - (i == 0)]:
            qx, qy = dx - cx, dy - cy
            across = rx * qy - ry * qx
            if across * across <= 1e-12 * (rx * rx + ry * ry) * (qx * qx + qy * qy):    # parallel
                continue
            t = ((cx - ax) * qy - (cy - ay) * qx) / across
            w = ((cx - ax) * ry - (cy - ay) * rx) / across
            if low < t < high and low < w < high:
                return True
    return False


def _openings(points, pairs, owners, vectors, piece_faces):
    """How many openings the open edges make, and the ones that look like a lost face.

    A pipe's end runs across the faces around it. A lost face's opening lies level with them.
    """
    up, at = {}, Counter(p for pair in pairs for p in pair)
    for a, b in pairs:
        up.setdefault(a, a)
        up.setdefault(b, b)
        a, b = _find(up, a), _find(up, b)
        if a != b:
            up[b] = a
    loops: Dict[int, List[int]] = {}
    for n, (a, _) in enumerate(pairs):
        loops.setdefault(_find(up, a), []).append(n)
    small = []
    for ids in loops.values():
        if not 3 <= len(ids) <= HOLE_EDGES or piece_faces[owners[ids[0]]] < HOLE_FACES:
            continue
        after = {pairs[n][0]: pairs[n][1] for n in ids}
        if len(after) != len(ids) or any(at[p] != 2 for p in after):
            continue
        ring = [pairs[ids[0]][0]]
        while len(ring) < len(ids) and after.get(ring[-1]) not in (None, ring[0]):
            ring.append(after[ring[-1]])
        across = newell(points, ring) if len(ring) == len(ids) else (0.0, 0.0, 0.0)
        area = math.hypot(*across)
        around = [vectors[owners[n]] for n in ids if math.hypot(*vectors[owners[n]])]
        if not area or not around:
            continue
        level = [-_dot(across, v) / (area * math.hypot(*v)) for v in around]
        if sum(v > .8 for v in level) > 1 and sum(level) > .45 * len(level):
            small.append(pairs[ids[0]])
    return len(loops), small


def _unjoined(points, pairs, owners, vectors, size):
    """Pairs of (edge, face) for open edges of two faces that lie on each other with points of their own.

    The front and back of a card do so too, as two faces that look opposite ways, and are left out.
    So are two edges that share a point: that is a tip drawn together, as on a leaf.
    """
    if not size or not pairs:
        return []
    step = JOIN * size
    ox, oy, oz = points[pairs[0][0]]
    spot = {p: (round((points[p][0] - ox) / step), round((points[p][1] - oy) / step),
                round((points[p][2] - oz) / step)) for pair in pairs for p in pair}
    lies: Dict[Any, List] = {}
    for pair, i in zip(pairs, owners):
        ends = frozenset((spot[pair[0]], spot[pair[1]]))
        if len(ends) == 2 and math.dist(points[pair[0]], points[pair[1]]) > 100 * step:
            lies.setdefault(ends, []).append((pair, i))
    found = []
    for same in lies.values():
        if len(same) == 2:
            (one, i), (two, j) = same
            facing = math.hypot(*vectors[i]) * math.hypot(*vectors[j])
            if i == j or set(one) & set(two) or _dot(vectors[i], vectors[j]) < -.999 * facing:
                continue
        elif len(same) == 1:
            continue
        found.append(same)
    return found


def _doubled(points, faces, vectors):
    """Faces that lie exactly on an earlier one and look the same way."""
    at: Dict[Any, int] = {}
    spot = [at.setdefault(tuple(p), n) for n, p in enumerate(points)]
    if len(at) == len(points):                  # every point is alone, so only welded copies are possible
        return []
    first: Dict[Any, List[int]] = {}
    found = []
    for i, face in enumerate(faces):
        key = frozenset(spot[p] for p in face)
        if len(key) < 3:
            continue
        for j in first.setdefault(key, []):
            if len(faces[j]) == len(face) and set(faces[j]) != set(face) and _dot(vectors[i], vectors[j]) > 0:
                found.append(i)
                break
        else:
            first[key].append(i)
    return found


def _inside(point, points, faces):
    """Is the point inside this closed surface? The angle its faces fill, seen from the point, tells."""
    total = 0.0
    for face in faces:
        rays = [tuple(c - o for c, o in zip(points[p], point)) for p in face]
        size = [math.hypot(*r) for r in rays]
        a, la = rays[0], size[0]
        for k in range(1, len(rays) - 1):
            b, c, lb, lc = rays[k], rays[k + 1], size[k], size[k + 1]
            solid = (a[0] * (b[1] * c[2] - b[2] * c[1]) + a[1] * (b[2] * c[0] - b[0] * c[2])
                     + a[2] * (b[0] * c[1] - b[1] * c[0]))
            total += 2 * math.atan2(solid, la * lb * lc + _dot(a, b) * lc + _dot(a, c) * lb + _dot(b, c) * la)
    return abs(total) > 2 * math.pi


# ------------------------------------------------------------------ Houdini

def _verb(hou, name, parms, geo):
    """What a node's verb makes of this geometry, as a new geometry that belongs to no node."""
    verb = hou.sopNodeTypeCategory().nodeVerb(name)
    verb.setParms(parms)
    done = hou.Geometry()
    verb.execute(done, [geo])
    return done


def _corner_points(hou, geo, total, points):
    """Each face's point numbers read in bulk, a copy with its corners in that order, and "".

    Else None, None and why it wasn't done. Asking each face for its points took 26 s on 200,000 faces.
    Here every point and face writes its own number on a copy, and Attribute Promote hands those numbers
    to the corners. Houdini lists corner values in the order the corners are stored, which isn't the
    order around the face once a face was reversed, so Sort puts the stored order right first. The copy
    belongs to no node, so nothing is made, cooked, selected or put in the undo list, also when this fails.
    """
    if hou is None:
        return None, None, NOT_ASKED
    try:
        if geo.countPrimType(hou.primType.Polygon) != total or not all(p.isClosed() for p in geo.iterPrims()):
            return None, None, MIXED
        if any(find(name) for find in (geo.findPointAttrib, geo.findPrimAttrib, geo.findVertexAttrib)
               for name in OUR_NAMES):
            return None, None, "the mesh already has an attribute named %s, %s or %s" % OUR_NAMES
        copy = hou.Geometry(geo)
        copy.addAttrib(hou.attribType.Point, POINT_NUMBER, 0)
        copy.setPointIntAttribValues(POINT_NUMBER, tuple(range(len(points))))
        copy.addAttrib(hou.attribType.Prim, FACE_NUMBER, 0)
        copy.setPrimIntAttribValues(FACE_NUMBER, tuple(range(total)))
        copy = _verb(hou, "sort", ORDER, copy)
        for name, level in ((POINT_NUMBER, 2), (FACE_NUMBER, 1)):              # points, faces
            copy = _verb(hou, "attribpromote", dict(PROMOTE, inname=name, inclass=level), copy)
        corners, owners = copy.vertexIntAttribValues(POINT_NUMBER), copy.vertexIntAttribValues(FACE_NUMBER)
        faces = [[] for _ in range(total)]
        for face, point in zip(owners, corners):
            faces[face].append(point)
        if len(corners) != geo.intrinsicValue("vertexcount") or list(owners) != sorted(owners):
            raise ValueError("the numbers don't match the faces")
        normals = _verb(hou, "normal", NORMAL, geo).primFloatAttribValues(FACE_NORMAL)
        if len(normals) != 3 * total:
            raise ValueError("the normals don't match the faces")
        ask = _unsettled_order(points, faces, normals)
        if len(ask) > ASKED:
            raise ValueError("the corner order of %s faces couldn't be settled" % _num(len(ask)))
        ask.update((total - 1) * step // 20 for step in range(21))             # and some that look right
        if any(faces[k] != [p.number() for p in geo.prim(k).points()] for k in ask):
            raise ValueError("the numbers don't match the faces")
    except Exception as error:  # noqa: BLE001 -- the slow way is right too, and the reply says it was used
        if _stopped(hou, error):               # Esc must not start the slow read
            raise
        logger.warning("the corners were not read in bulk", exc_info=True)
        return None, None, "%s: %s" % (type(error).__name__, error)
    return faces, copy, ""


def _unsettled_order(points, faces, normals):
    """The faces whose corners, in the order read, don't clearly give Houdini's own normal.

    Every face is compared, so a turned one can't pass: its normal points the other way. Faces with no
    area, or bent so far that the two normals differ, land here too and have to be asked.
    """
    ask = set()
    for i, face in enumerate(faces):
        ours = newell(points, face) if len(face) > 2 else (0.0, 0.0, 0.0)
        along = HOUDINI_SIGN * _dot(ours, normals[3 * i:3 * i + 3])
        if not along > 0.5 * math.sqrt(_dot(ours, ours)):       # also when it isn't a number
            ask.add(i)
    return ask


def _stopped(hou, error):
    """Whether the artist cancelled it."""
    kind = getattr(hou, "OperationInterrupted", None)
    return kind is not None and isinstance(error, kind)


def read_houdini(source, budget=FACE_BUDGET, hou=None):
    """A Mesh from a cooked hou node or hou.Geometry. Says what it left out in ``unread``."""
    try:
        geo = source.geometry() if hasattr(source, "geometry") else source
        if geo is None:
            return Mesh(unread=["The node gave no geometry."])
        return _read_geometry(geo, budget, hou)
    except Exception as error:                 # a read that fails is reported, never passed
        if _stopped(hou, error):
            return Mesh(unread=["The read was stopped before it finished."])
        logger.debug("the mesh was not read", exc_info=True)
        return Mesh(unread=["The geometry could not be read: %s" % error])


def _read_geometry(geo, budget, hou):
    total = geo.intrinsicValue("primitivecount")
    if not total:
        points = geo.intrinsicValue("pointcount")
        return Mesh(unread=["The geometry has no faces (%s points, nothing else)." % _num(points)])
    corners = geo.intrinsicValue("vertexcount")
    if total > budget or corners > budget * CORNERS_PER_FACE:
        return Mesh(unread_faces=total, unread=[
            "The mesh has %s faces and %s corners, over the budget of %s faces. None of the %s "
            "faces were read." % (_num(total), _num(corners), _num(budget), _num(total))])

    xyz = geo.pointFloatAttribValues("P")
    points = list(zip(xyz[0::3], xyz[1::3], xyz[2::3]))
    names = geo.primStringAttribValues("name") if geo.findPrimAttrib("name") else None

    faces, numbers, stored, skipped, at = [], [], [], Counter(), 0
    kept = [attr for attr in ("N", "uv") if geo.findVertexAttrib(attr) is not None]
    soup, shifted = False, False       # a face after a PolySoup has corners we can't count to
    whole, ordered, why = _corner_points(hou, geo, total, points)
    if whole is not None:
        faces, numbers, stored, at = whole, range(total), range(corners), corners
    for number, prim in enumerate(() if whole is not None else geo.iterPrims()):
        kind = prim.type().name()
        verts = [p.number() for p in prim.points()]
        if kind == "Polygon" and prim.isClosed():
            shifted = shifted or soup
            faces.append(verts)
            numbers.append(number)
            if kept and not shifted:           # where Houdini stores each corner: a reversed face runs backwards
                stored.extend(v.linearNumber() for v in prim.vertices())
        elif kind in ("Polygon", "BezierCurve", "NURBSCurve"):
            skipped["curves"] += 1
        elif "Packed" in kind or "Alembic" in kind:
            skipped["packed pieces (unpack them to check inside)"] += 1
        elif kind in ("Volume", "VDB"):
            skipped["volumes"] += 1
        else:
            skipped["%s primitives" % kind] += 1
        soup = soup or kind == "PolySoup"
        at += len(verts)

    mesh = Mesh(points=points, faces=faces, numbers=numbers, sign=None,
                way="face by face: " + why if why else "bulk",
                names=None if names is None else [names[n] for n in numbers],
                unread=["Not read: %s %s." % (_num(n), what) for what, n in skipped.items()])
    lost = shifted or at != corners    # where each corner's values are is unknown
    unsettled = []
    for attr, key, word in (("N", "normals", "Shading normals"), ("uv", "uv", "UVs")):
        if lost and geo.findVertexAttrib(attr) is not None:
            unsettled.append(word)
        else:
            setattr(mesh, key, _per_corner(geo, attr, faces, ordered or geo, stored))
    if unsettled:
        mesh.unsettled = tuple(unsettled)
        both = " and ".join([unsettled[0]] + ["UVs"] * (len(unsettled) - 1))
        mesh.unread.append("%s: not read, because the corners past a PolySoup or other primitive "
                           "can't be counted." % both)
    if faces:
        vectors = [newell(points, f) if len(f) > 2 else (0.0, 0.0, 0.0) for f in faces]
        theirs = {i: tuple(geo.prim(numbers[i]).normal()) for i in largest_faces(vectors)}
        mesh.sign = face_order_sign(points, faces, theirs)
    return mesh


def _per_corner(geo, name, faces, ordered, stored):
    """A float attribute as one tuple per face corner, from vertices or else points.

    ``stored`` says where each corner's vertex values are in ``ordered``, which is geo or a copy of it.
    """
    attr = geo.findVertexAttrib(name)
    if attr is not None:
        flat, width = ordered.vertexFloatAttribValues(name), attr.size()
        return [tuple(flat[c * width:(c + 1) * width]) for c in stored]
    attr = geo.findPointAttrib(name)
    if attr is None:
        return None
    flat, width = geo.pointFloatAttribValues(name), attr.size()
    return [tuple(flat[p * width:(p + 1) * width]) for f in faces for p in f]


# ------------------------------------------------------------------ report

def check_model(geometry, budget=FACE_BUDGET, hou=None) -> Dict[str, Any]:
    """Check a Mesh, hou node or hou.Geometry.

    Returns lines under ``failed``, ``unsure``, ``notes`` (true of many good models, so no warning),
    ``passed`` and ``not_checked``, one ``read`` line, ``complete`` (False when anything was
    left out), ``way`` (how Houdini's mesh was read) and ``facts`` (from ``measure``, or None).
    """
    mesh = geometry if isinstance(geometry, Mesh) else read_houdini(geometry, budget, hou)
    out: Dict[str, Any] = dict(passed=[], failed=[], unsure=[], notes=[], not_checked=list(mesh.unread),
                               read="", complete=not (mesh.unread or mesh.unread_faces),
                               way=mesh.way, facts=None)
    if len(mesh.faces) > budget:
        mesh = Mesh(unread_faces=len(mesh.faces))
        out["complete"] = False
        out["not_checked"].append("%s faces is over the budget of %s. None of them were read."
                                  % (_num(mesh.unread_faces), _num(budget)))
    if not mesh.faces:
        out["read"] = "No faces were read."
        if not out["not_checked"]:
            out["not_checked"].append("There are no faces to check.")
        out["complete"] = False
        out["unsure"].append("The mesh was not checked.")
        return out

    numbers = mesh.numbers if mesh.numbers is not None else range(len(mesh.faces))
    bad = [p for p, xyz in enumerate(mesh.points) if not all(map(math.isfinite, xyz))]
    if bad:
        out["read"] = "Read %s points; the faces were not measured." % _num(len(mesh.points))
        out["failed"].append("%s no usable position (not a number), such as point %s."
                             % (_count(len(bad), "point has", "points have"), _first(bad, str)))
        out["not_checked"].append("Everything else, until those points are fixed.")
        out["complete"] = False
        return out

    m = out["facts"] = measure(mesh.points, mesh.faces, mesh.sign)
    out["read"] = "Read %s, %s, %s. Bounds %s to %s." % (
        _count(m["faces"], "face"), _count(m["points"], "point"),
        _count(len(m["shells"]), "piece"), _xyz(m["low"]), _xyz(m["high"]))

    def face(i):
        return "face %d" % numbers[i]

    def edge(pair):
        a, b = (mesh.points[p] for p in pair)
        return "points %d-%d at %s" % (min(pair), max(pair), _xyz([(x + y) / 2 for x, y in zip(a, b)]))

    def point(p):
        return "point %d at %s" % (p, _xyz(mesh.points[p]))

    def say(items, one, many, show, clean, bucket="failed"):
        if items:
            out[bucket].append("%s: %s." % (_count(len(items), one, many), _first(items, show)))
        elif clean:
            out["passed"].append(clean)

    say(m["crowded"], "edge is shared by more than two faces", "edges are shared by more than two faces",
        edge, "No edge is shared by more than two faces.")
    say(m["disagree"], "edge has faces that disagree about which side is out",
        "edges have faces that disagree about which side is out", edge,
        "Neighboring faces agree about which side is out.")
    say(m["pinched"], "point pinches separate fans of faces together",
        "points pinch separate fans of faces together", point, "No pinched points.")
    say(m["repeated"], "face has fewer than three different points or repeats one in a row",
        "faces have fewer than three different points or repeat one in a row", face, "")
    say(m["slivers"], "face is a sliver with almost no area", "faces are slivers with almost no area",
        face, "" if m["repeated"] else "No slivers or zero-area faces.")
    say(m["doubled"], "face lies exactly on another face", "faces lie exactly on another face", face, "", "unsure")
    say(m["folded"], "face lies folded back over its neighbors", "faces lie folded back over their neighbors",
        face, "" if any(s["card"] for s in m["shells"]) else "No faces folded back.", "unsure")
    if m["folded"] and 1000 * len(m["folded"]) < m["faces"]:
        out["unsure"][-1] += " Scans and reduced meshes often have a few small ones."
    say(m["crossed"], "face crosses itself like a bow tie", "faces cross themselves like a bow tie", face,
        "", "unsure")
    if m["not_searched"]:
        out["not_checked"].append("Whether %s with many corners %s." % (
            _count(m["not_searched"], "face", "faces"),
            "crosses itself" if m["not_searched"] == 1 else "cross themselves"))
    say(m["loose"] if not mesh.unread else [], "point belongs to no face", "points belong to no face",
        point, "", "unsure")

    piece_of = _piece_labels(m, mesh.names, face)
    _say_open(out, m, piece_of, edge, mesh.names)
    _say_inside_out(out, m, piece_of, mesh, face)
    if mesh.names and any(mesh.names):
        say([i for i, name in enumerate(mesh.names) if not name],
            "face has no piece name while others do", "faces have no piece name while others do",
            face, "Every face has a piece name.", "notes")
    if m["sharpest_edge"]:
        out["passed"].append("Sharpest edge: %.0f degrees, %s."
                             % (m["sharpest"], edge(m["sharpest_edge"])))
    _say_attributes(out, mesh, face, m["shells"])
    out["not_checked"].append("Whether faces pass through each other, points out of place that don't fold or cross "
                              "a face, UV overlap and stretch, and real-world scale.")
    return out


def _piece_labels(m, names, face):
    """How to call each shell: its piece name, else its place in the list."""
    labels = []
    for number, shell in enumerate(m["shells"], 1):
        found = sorted({names[i] for i in shell["faces"] if names[i]}) if names else []
        if found:
            labels.append(", ".join(repr(n) for n in found[:3]))
        else:
            labels.append("piece %d (with %s)" % (number, face(shell["faces"][0]))
                          if len(m["shells"]) > 1 else "the mesh")
    return labels


def _say_open(out, m, labels, edge, names):
    """Open edges are a fact, not a fault: many models are meant to be open.

    Faces that meet without being joined are worth a look. A small hole is noted by itself, because
    a lost face and a bolt hole look the same.
    """
    if not m["open"]:
        out["passed"].append("No open edges.")
        return
    # named parts that touch are meant to be apart
    loose = [pair for same in m["unjoined"] if not names or len({names[i] for _, i in same}) == 1
             for pair, _ in same]
    if loose:
        out["unsure"].append("%s on another open edge, so faces meet there without being joined: %s."
                             % (_count(len(loose), "open edge lies", "open edges lie"), _first(loose, edge)))
    where = {i: n for n, shell in enumerate(m["shells"]) for i in shell["faces"]}
    per_piece = Counter(where[i] for i in m["open_faces"])
    named = ["%s in %s" % (_count(n, "open edge"), labels[piece])
             for piece, n in per_piece.most_common(3)]
    if len(per_piece) > 3:
        named.append("the rest in %s more" % _count(len(per_piece) - 3, "piece"))
    out["notes"].append("Open: %s, around %s." % (", ".join(named), _count(m["openings"], "opening")))
    holes = m["small_holes"]
    if holes:
        out["notes"].append("%s no bigger than a face, meant or a missing face: %s." % (
            _count(len(holes), "hole is", "holes are"), _first(holes, edge)))


def _width(shell):
    return sum(h - low for low, h in zip(shell["low"], shell["high"]))


class _Boxes:
    """Which piece bounds hold another's, without comparing every pair.

    A box goes on a grid whose cells are at least as big as it is, so it fills at most eight,
    and a box inside it is found by looking up one corner on each grid. In a cell the widest come
    first, so the look ends at the first that is no wider: pieces heaped on one spot are mostly alike.
    """

    def __init__(self, shells):
        self.looked = 0         # pairs compared so far
        self.grids: Dict[float, Dict] = {}
        for s in shells:
            size = 2.0 ** math.frexp(max(h - low for low, h in zip(s["low"], s["high"])))[1]
            spans = [range(math.floor(low / size), math.floor(h / size) + 1)
                     for low, h in zip(s["low"], s["high"])]
            cells = self.grids.setdefault(size, {})
            for key in itertools.product(*spans):
                cells.setdefault(key, []).append((_width(s), s))
        for cells in self.grids.values():
            for there in cells.values():
                there.sort(key=lambda pair: -pair[0])

    def around(self, shell):
        """The pieces whose box holds this one's with room on every side. None once ``BOX_PAIRS`` is used up."""
        # Like pieces differ in the last digits, by where they stand: positions have 24 bits, a width has six of them.
        least = _width(shell) + 2.0 ** -20 * max(map(abs, (*shell["low"], *shell["high"])))
        for size, cells in self.grids.items():
            key = tuple(math.floor(v / size) for v in shell["low"])
            for width, o in cells.get(key, ()):
                if width <= least:
                    break
                self.looked += 1
                if self.looked > BOX_PAIRS:
                    yield None
                    return
                if all(o["low"][a] < shell["low"][a] and shell["high"][a] < o["high"][a]
                       for a in range(3)):
                    yield o


def _say_inside_out(out, m, labels, mesh, face):
    cards = [n for n, s in enumerate(m["shells"]) if s["card"]]
    if cards:
        what = (labels[cards[0]] if len(cards) == 1
                else "%s pieces, such as %s," % (_num(len(cards)), labels[cards[0]]))
        out["notes"].append("%s %s double-sided (faces back to back)."
                             % (_cap(what), "is" if len(cards) == 1 else "are"))
    closed = [(n, s) for n, s in enumerate(m["shells"])
              if s["volume"] is not None and not s["card"]]
    if cards and not closed:
        return
    if not closed:
        out["not_checked"].append("Inside-out: there is no closed, consistent piece to measure.")
        return
    if mesh.sign is None:
        out["not_checked"].append("Inside-out: the face order could not be told.")
        return
    others = len(m["shells"]) - len(closed) - len(cards)
    if others:
        out["not_checked"].append("Inside-out: %s not closed and consistent." % _count(
            others, "piece is", "pieces are"))
    around = _Boxes([s for _, s in closed if s["volume"] > 0 and not s["flat"]])
    hollow: List[str] = []
    unknown: List[str] = []
    wrong, left = 0, INSIDE_FACES

    def held(shell):
        """True inside another piece, False outside them all, None when that is too much to work out."""
        nonlocal left
        point = mesh.points[mesh.faces[shell["faces"][0]][0]]
        for outer in around.around(shell):
            if outer is None:
                return None
            left -= len(outer["faces"])
            if left < 0:
                return None
            if _inside(point, mesh.points, [mesh.faces[i] for i in outer["faces"]]):
                return True
        return False

    for n, shell in closed:
        if shell["flat"]:
            out["unsure"].append("%s is closed but encloses no volume." % _cap(labels[n]))
        elif shell["volume"] < 0:
            wrong += 1
            inside = held(shell)
            if inside is None:
                unknown.append(labels[n])
            elif inside:
                hollow.append(labels[n])
            else:
                out["failed"].append("%s is inside out (its faces point inward), for example %s. "
                                     "That is right only for a room or sky seen from inside."
                                     % (_cap(labels[n]), face(shell["faces"][0])))
    if hollow:
        out["notes"].append("%s inward, inside another piece: %s. That is right for the inner wall of a "
                            "hollow object. A separate part would be inside out." % (
                                _count(len(hollow), "piece faces", "pieces face"), ", ".join(hollow[:3])))
    if unknown:
        out["not_checked"].append("Inside-out: %s inward, such as %s, and too much lies around to tell whether "
                                  "that is the inner wall of a hollow object." % (
                                      _count(len(unknown), "piece faces", "pieces face"), unknown[0]))
    if not wrong:
        out["passed"].append("%s not inside out." % _count(len(closed), "closed piece is",
                                                           "closed pieces are"))
    through = [(labels[n], s["holes"]) for n, s in closed if s["holes"]]
    if through:
        out["passed"].append("Holes right through: %s." % ", ".join(
            "%d in %s" % (holes, label) for label, holes in through[:3]))


def _say_attributes(out, mesh, face, shells):
    """Normals that point behind their face, and faces with no area in UV."""
    # normals bent on purpose are common on open leaves and cards, not on closed pieces
    solid = {i for s in shells if s["volume"] is not None and not s["flat"] for i in s["faces"]}
    backwards, no_uv, c = [], [], 0
    for i, f in enumerate(mesh.faces):
        end = c + len(f)
        if mesh.normals is not None and mesh.sign is not None and len(f) > 2:
            v = newell(mesh.points, f)
            # one corner can point behind on a sharp, smooth-shaded edge; a turned face has them all
            if all(_dot(v, mesh.normals[k]) * mesh.sign < 0 for k in range(c, end)):
                backwards.append(i)
        if mesh.uv is not None and len(f) > 2:
            u = [mesh.uv[k] for k in range(c, end)]
            if not sum(u[k - 1][0] * u[k][1] - u[k][0] * u[k - 1][1] for k in range(len(u))):
                no_uv.append(i)
        c = end
    if mesh.normals is None:
        if "Shading normals" not in mesh.unsettled:
            out["not_checked"].append("Shading normals: the mesh has none.")
    elif mesh.sign is None:
        out["not_checked"].append("Shading normals: the face order could not be told.")
    else:
        for key, some in (("unsure", [i for i in backwards if i in solid]),
                          ("notes", [i for i in backwards if i not in solid])):
            if some:
                out[key].append("%s: %s." % (_count(
                    len(some), "face has all its normals pointing behind it",
                    "faces have all their normals pointing behind them"), _first(some, face)))
    if mesh.uv is None:
        if "UVs" not in mesh.unsettled:
            out["not_checked"].append("UVs: the mesh has none.")
    elif no_uv:
        out["notes"].append("%s: %s." % (_count(len(no_uv), "face has no area in UV",
                                                 "faces have no area in UV"), _first(no_uv, face)))


def _num(n):
    return format(n, ",")


def _count(n, one, many=None):
    return "%s %s" % (_num(n), one if n == 1 else many or one + "s")


def _first(items, show):
    return "; ".join(show(item) for item in items[:3])


def _xyz(p):
    return "(%s)" % ", ".join("%.4g" % v for v in p)


def _cap(text):
    return text[:1].upper() + text[1:]
