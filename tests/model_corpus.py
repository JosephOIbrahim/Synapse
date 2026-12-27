"""Clean models and planted faults for the model check. Every shape is built here, so its truth is known.

``clean(seed)`` gives (family, Mesh) pairs a supervisor would call clean: open cloth, pipes, blades,
hollows and cards are in it on purpose. ``FAULTS`` maps a fault to (planter, words its line must have).
A planter returns the faulty Mesh, or None where that fault can't be planted.
"""
from __future__ import annotations

import math
import random
import struct

from synapse.model.mesh_check import Mesh, newell

TAU = 2 * math.pi


def grid(rows, cols, at, wrap_u=False, wrap_v=False):
    """Quads over ``at(u, v)`` with u and v from 0 to 1."""
    nu, nv = rows + (not wrap_u), cols + (not wrap_v)
    points = [at(i / rows, j / cols) for i in range(nu) for j in range(nv)]
    faces = [[i * nv + j, i * nv + (j + 1) % nv, (i + 1) % nu * nv + (j + 1) % nv, (i + 1) % nu * nv + j]
             for i in range(rows) for j in range(cols)]
    return points, faces


def capped(points, faces, rows, cols):
    """Close both ends of a grid wrapped in v with one face each."""
    last = rows * cols
    return points, faces + [list(range(cols))[::-1], [last + j for j in range(cols)]]


def outward(points, faces):
    total = sum(sum(a * b for a, b in zip(points[f[0]], newell(points, f))) for f in faces)
    return points, faces if total > 0 else [f[::-1] for f in faces]


def joined(*parts):
    points, faces = [], []
    for p, f in parts:
        faces += [[i + len(points) for i in face] for face in f]
        points += p
    return points, faces


def moved(part, x=0.0, y=0.0, z=0.0, scale=1.0):
    return [(p[0] * scale + x, p[1] * scale + y, p[2] * scale + z) for p in part[0]], part[1]


def ball(rows, cols, lumps=0.0, radius=1.0):
    def at(i, j):
        a, b = math.pi * i / rows, TAU * j / cols
        r = radius * (1 + lumps * math.sin(3 * a) * math.cos(2 * b))
        return r * math.sin(a) * math.cos(b), r * math.cos(a), r * math.sin(a) * math.sin(b)
    points = [at(0, 0)] + [at(i, j) for i in range(1, rows) for j in range(cols)] + [at(rows, 0)]
    ring = lambda i, j: 1 + (i - 1) * cols + j % cols  # noqa: E731
    faces = [[0, ring(1, j + 1), ring(1, j)] for j in range(cols)]
    faces += [[ring(i, j), ring(i, j + 1), ring(i + 1, j + 1), ring(i + 1, j)]
              for i in range(1, rows - 1) for j in range(cols)]
    faces += [[len(points) - 1, ring(rows - 1, j), ring(rows - 1, j + 1)] for j in range(cols)]
    return outward(points, faces)


def box(x, y, z):
    points = [(x * a, y * b, z * c) for a in (0, 1) for b in (0, 1) for c in (0, 1)]
    return points, [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]


def pipe(rows, sides, radius=.3, bend=1.0, ends=False):
    def at(u, v):
        a, r = bend * u, 2 + radius * math.cos(TAU * v)
        return r * math.cos(a), r * math.sin(a), radius * math.sin(TAU * v)
    part = grid(rows, sides, at, wrap_v=True)
    return outward(*capped(*part, rows, sides)) if ends else part


def turned(profile, sides):
    """A profile of (radius, height) around y, closed at both poles."""
    points, rings, faces = [], [], []
    for r, y in profile:
        if r == 0:
            rings.append([len(points)] * sides)
            points.append((0.0, y, 0.0))
        else:
            rings.append(list(range(len(points), len(points) + sides)))
            points += [(r * math.cos(TAU * k / sides), y, r * math.sin(TAU * k / sides)) for k in range(sides)]
    for a, b in zip(rings, rings[1:]):
        faces += [list(dict.fromkeys([a[k], a[(k + 1) % sides], b[(k + 1) % sides], b[k]])) for k in range(sides)]
    return outward(points, faces)


def star(arms, inner, height):
    ring = [((1 if k % 2 else inner) * math.cos(TAU * k / (2 * arms)), (1 if k % 2 else inner)
             * math.sin(TAU * k / (2 * arms))) for k in range(2 * arms)]
    points = [(x, 0.0, z) for x, z in ring] + [(x, height, z) for x, z in ring]
    n = len(ring)
    faces = [[k, (k + 1) % n, n + (k + 1) % n, n + k] for k in range(n)]
    return outward(points, faces + [list(range(n))[::-1], list(range(n, 2 * n))])


def without(part, drop):
    points, faces = part[0], [f for i, f in enumerate(part[1]) if i not in drop]
    keep = {p: n for n, p in enumerate(sorted({p for f in faces for p in f}))}
    return [points[p] for p in keep], [[keep[p] for p in f] for f in faces]


def smooth_normals(points, faces):
    total = [[0.0, 0.0, 0.0] for _ in points]
    for f in faces:
        v = newell(points, f)
        for p in f:
            for a in range(3):
                total[p][a] += v[a]
    return [tuple(total[p]) for f in faces for p in f]


def clean(seed):
    rng = random.Random(seed)
    r, u = rng.randint, rng.uniform
    rows, cols = r(8, 20), r(8, 24)
    wave = u(.02, .3)

    def cloth(a, b):
        return a * 2, wave * math.sin(5 * a) * math.cos(4 * b), b * 2

    def lip(a, b):                          # a sheet that turns back on itself, as an eyelid does
        s = 2 * a - 1
        return abs(s), math.copysign(thin * abs(s), s), b * 2
    thin = u(.01, .06)
    lid_rows = 2 * r(4, 9)
    eyes = {cols * 3 + 1, cols * 3 + 2, cols * 4 + 1, cols * 4 + 2, cols * 3 + 5, cols * 3 + 6, cols * 4 + 5,
            cols * 4 + 6}
    body = ball(rows, cols, u(0, .15))
    inside = moved(body, scale=u(.6, .95))
    one = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 3.0), (0.0, 0.0, 3.0)]
    blade_h = u(.02, .08)
    blade = ([(0, 0, 0), (2, blade_h, 0), (2, -blade_h, 0), (0, 0, 4), (2, blade_h, 4), (2, -blade_h, 4)],
             [[0, 1, 2], [3, 5, 4], [0, 3, 4, 1], [1, 4, 5, 2], [2, 5, 3, 0]])
    wall, h = u(.01, .05), u(1, 4)
    cup = turned([(0, 0), (1, 0), (1, h), (1 - wall, h), (1 - wall, .3), (0, .3)], r(24, 96))
    sheet = grid(rows, cols, cloth)
    window = r(4, 9)
    made = [
        ("ball", body), ("cloth", sheet), ("box", box(u(.1, 3), u(.1, 3), u(.1, 3))),
        ("ring", grid(rows, cols, lambda a, b: ((2 + .5 * math.cos(TAU * b)) * math.cos(TAU * a),
                                                .5 * math.sin(TAU * b),
                                                (2 + .5 * math.cos(TAU * b)) * math.sin(TAU * a)), True, True)),
        ("open pipe", pipe(r(8, 40), r(3, 6))), ("thin closed wire", pipe(r(20, 60), r(3, 5), .005, 3, True)),
        ("cup with a wall", cup), ("hollow ball", joined(body, (inside[0], [f[::-1] for f in inside[1]]))),
        ("blade", outward(*blade)), ("eyelid", grid(lid_rows, cols, lip)), ("star", star(r(3, 12), u(.2, .8), u(.05, 2))),
        ("double-sided leaves", joined(*[moved((one, [[0, 1, 2, 3], [3, 2, 1, 0]]), x=2 * k) for k in range(r(3, 30))])),
        ("double-sided cloth", (sheet[0], sheet[1] + [f[::-1] for f in sheet[1]])),
        ("hair cards", joined(*[moved(grid(r(3, 9), 1, cloth), x=3 * k) for k in range(r(5, 30))])),
        ("head with eye holes", without(ball(max(rows, 10), max(cols, 10)),
                                        {max(cols, 10) + e for e in eyes} if cols >= 10 else set(range(10, 22)))),
        ("box with no lid", without(joined(box(1, 1, 1)), {r(0, 5)})),
        ("bolts on a slab", joined(box(20, 1, 1), *[moved(turned([(0, 0), (.3, 0), (.3, .4), (0, .4)], 6), k + 1, 1, .5)
                                                    for k in range(r(2, 18))])),
        ("wall with a window", without(sheet, {cols * 3 + k + cols * j for k in range(window) for j in range(3)}
                                       if cols > window + 1 else {cols * 3 + 2, cols * 3 + 3, cols * 3 + 4, cols * 4 + 3,
                                                                 cols * 4 + 2, cols * 4 + 4})),
    ]
    panels = joined(grid(rows, 6, cloth), moved(grid(rows, 6, lambda a, b: cloth(a, 1 - b)), z=2))
    folds = 2 * r(4, 12)
    pleats = grid(folds, r(1, 4), lambda a, b: (a, .5 * (round(a * folds) % 2), b))
    card = grid(4, 2, cloth)
    n = len(card[0])
    made += [
        ("pleats", pleats), ("long thin sheet", box(1000, .001, 1)),
        ("card with its own back", (card[0] * 2, card[1] + [[p + n for p in f[::-1]] for f in card[1]])),
        ("plate with a hex hole", without(grid(6, 8, cloth), {18, 19})),
        ("table", joined(moved(box(4, .2, 2), y=2), *[moved(box(.2, 2, .2), x=x, z=z) for x in (0, 3.8) for z in (0, 1.8)])),
        ("palette UVs", box(1, 2, 3)), ("leaves with bent normals", joined(*[
            moved(grid(1, 1, cloth), x=u(-9, 9), y=u(-9, 9), z=u(-9, 9)) for _ in range(20)])),
    ]
    size, at = 10 ** u(-3, 3), [u(-50, 50) for _ in range(3)]
    for family, part in made + [("named panels that touch", panels)]:
        points, faces = moved(part, *[size * c for c in at], scale=size)
        faces = [list(f) for f in faces]
        uv = None
        if family == "cloth":
            uv = [(points[p][0], points[p][2]) for f in faces for p in f]
        if family == "palette UVs":
            uv = [(.5, .5)] * sum(map(len, faces))
        names = None
        if family == "named panels that touch":
            names = ["left"] * (len(faces) // 2) + ["right"] * (len(faces) // 2)
        smooth = "double-sided" not in family and family != "blade"
        normals = smooth_normals(points, faces) if smooth else None
        if family == "leaves with bent normals":
            normals = [tuple(a - b for a, b in zip(points[p], at)) for f in faces for p in f]
        # Houdini keeps positions as 32-bit floats
        yield family, Mesh([struct.unpack("3f", struct.pack("3f", *p)) for p in points], faces, sign=1, uv=uv,
                           names=names, normals=normals)


# ------------------------------------------------------------------ faults

def again(mesh, points=None, faces=None, **more):
    return Mesh(points or list(mesh.points), faces or [list(f) for f in mesh.faces], sign=1, names=mesh.names
                if faces is None or len(faces) == len(mesh.faces) else None, **more)


def edges_of(mesh):
    seen = {}
    for i, f in enumerate(mesh.faces):
        for k, a in enumerate(f):
            seen.setdefault(frozenset((a, f[k - 1])), []).append(i)
    return seen


def inner_faces(mesh):
    """Faces with a neighbor on every edge."""
    shared = edges_of(mesh)
    return [i for i, f in enumerate(mesh.faces)
            if all(len(shared[frozenset((a, f[k - 1]))]) == 2 for k, a in enumerate(f))]


def inner_points(mesh):
    rim = {p for e, owners in edges_of(mesh).items() if len(owners) == 1 for p in e}
    return sorted({p for f in mesh.faces for p in f} - rim)


def doubled(mesh):
    """Faces back to back: turning them over or taking a pair apart gives the same thing."""
    return len({frozenset(f) for f in mesh.faces}) < len(mesh.faces)


def turn_a_face(mesh, rng):
    faces, inner = [list(f) for f in mesh.faces], inner_faces(mesh)
    if not inner:
        return None
    i = rng.choice(inner)
    faces[i].reverse()
    return again(mesh, faces=faces)


def turn_it_all(mesh, rng):
    if any(len(o) != 2 for o in edges_of(mesh).values()) or doubled(mesh):
        return None
    return again(mesh, faces=[f[::-1] for f in mesh.faces])


def lose_a_face(mesh, rng):
    inner = [i for i in inner_faces(mesh) if len(mesh.faces[i]) <= 6]
    if not inner:
        return None
    i = rng.choice(inner)
    return again(mesh, faces=[list(f) for k, f in enumerate(mesh.faces) if k != i])


def double_a_face(mesh, rng):
    inner = inner_faces(mesh)
    return again(mesh, faces=[list(f) for f in mesh.faces] + [list(mesh.faces[rng.choice(inner)])]) if inner else None


def split_a_seam(mesh, rng):
    """Some faces get points of their own, in the same places."""
    inner = inner_faces(mesh)
    if not inner or doubled(mesh):
        return None
    start = rng.choice(inner)
    near = {i for i, f in enumerate(mesh.faces) if set(f) & set(mesh.faces[start])}
    if len(near) == len(mesh.faces):
        near = {start}
    points, own, faces = list(mesh.points), {}, []
    for i, f in enumerate(mesh.faces):
        if i in near:
            for p in f:
                if p not in own:
                    own[p] = len(points)
                    points.append(points[p])
            f = [own[p] for p in f]
        faces.append(list(f))
    return again(mesh, points, faces)


def pull_a_point_over(mesh, rng):
    """One point is dragged past a neighbor, so faces lie back over the others."""
    inside = inner_points(mesh)
    if not inside:
        return None
    p = rng.choice(inside)
    f = next(f for f in mesh.faces if p in f)
    k = f.index(p)
    a, b = mesh.points[p], mesh.points[f[(k + 1) % len(f)]]
    points = list(mesh.points)
    points[p] = tuple(x + 2.5 * (y - x) for x, y in zip(a, b))
    return again(mesh, points)


def crush_a_face(mesh, rng):
    f = rng.choice([f for f in mesh.faces])
    points = list(mesh.points)
    for p in f[1:]:
        points[p] = points[f[0]]
    return again(mesh, points)


def double_it_all(mesh, rng):
    if doubled(mesh):
        return None
    n = len(mesh.points)
    return Mesh(list(mesh.points) * 2, [list(f) for f in mesh.faces] + [[p + n for p in f] for f in mesh.faces], sign=1)


def leave_a_point(mesh, rng):
    return again(mesh, list(mesh.points) + [tuple(c + .1 for c in mesh.points[0])])


def weld_far_points(mesh, rng):
    inside = inner_points(mesh)
    around = {p: {q for f in mesh.faces if p in f for q in f} for p in inside[:1] + inside[-1:]}
    if len(around) < 2 or around[inside[0]] & around[inside[-1]]:
        return None
    a, b = inside[0], inside[-1]
    faces = [[a if p == b else p for p in f] for f in mesh.faces]
    return Mesh([p for k, p in enumerate(mesh.points) if k != b],
                [[p - (p > b) for p in f] for f in faces], sign=1)


def add_a_fin(mesh, rng):
    a, b = sorted(rng.choice(sorted(tuple(sorted(e)) for e, o in edges_of(mesh).items() if len(o) == 2) or [(0, 0)]))
    if a == b:
        return None
    n, up = len(mesh.points), math.dist(mesh.points[a], mesh.points[b])
    points = list(mesh.points) + [tuple(c + up * d for c, d in zip(mesh.points[q], (.3, 1, .2))) for q in (b, a)]
    return again(mesh, points, [list(f) for f in mesh.faces] + [[a, b, n, n + 1]])


def lose_a_position(mesh, rng):
    points = list(mesh.points)
    points[rng.randrange(len(points))] = (float("nan"), 0.0, 0.0)
    return again(mesh, points)


def turn_the_shading(mesh, rng):
    if mesh.normals is None or any(len(o) != 2 for o in edges_of(mesh).values()) or doubled(mesh):
        return None                             # on open sheets it is only noted
    i = rng.randrange(len(mesh.faces))
    start = sum(len(f) for f in mesh.faces[:i])
    normals = list(mesh.normals)
    for k in range(start, start + len(mesh.faces[i])):
        normals[k] = tuple(-c for c in normals[k])
    return again(mesh, normals=normals)


def flatten_the_uv(mesh, rng):
    if mesh.uv is None:
        return None
    uv = list(mesh.uv)
    uv[0:len(mesh.faces[0])] = [uv[0]] * len(mesh.faces[0])
    return again(mesh, uv=uv)


#: Only noted, because a good model can have them.
NOTED = {"a face missing", "a face with no area in UV"}

FAULTS = {
    "one face turned over": (turn_a_face, "disagree about which side"),
    "whole object inside out": (turn_it_all, "inside out"),
    "a face missing": (lose_a_face, "no bigger than a face"),
    "a face twice": (double_a_face, "more than two faces"),
    "faces not joined": (split_a_seam, "without being joined"),
    "a point pulled over its neighbors": (pull_a_point_over, ("folded back", "bow tie")),
    "a face crushed to a point": (crush_a_face, "almost no area"),
    "a stray point": (leave_a_point, "no face"),
    "two far points welded": (weld_far_points, "pinch"),
    "a fin on an edge": (add_a_fin, "more than two faces"),
    "a position lost": (lose_a_position, "no usable position"),
    "shading turned": (turn_the_shading, "normals pointing behind"),
    "everything there twice": (double_it_all, "exactly on another face"),
    "a face with no area in UV": (flatten_the_uv, "no area in UV"),
}
