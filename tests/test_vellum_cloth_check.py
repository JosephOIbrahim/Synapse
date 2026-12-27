"""What an artist reads when they ask for a check of a cloth, on cloths with a planted fault.

No Houdini here. ``Geo`` answers the few HOM calls the check makes, and does the ray and nearest
face maths for real, so a cloth inside a ball is found the way it would be found in a scene.
"""
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import pytest

from synapse.sims import cloth_check as C

POLYGON, SPHERE = "Polygon", "Sphere"
SIDE = 11                                   # points along one side of the sheet, 1 unit long


# ----------------------------------------------------------------------------- shapes

def sheet(y=1.0, scale=1.0, at=(0.0, 0.0)):
    step = scale / (SIDE - 1)
    return [(at[0] + i * step - scale / 2, y, at[1] + j * step - scale / 2)
            for j in range(SIDE) for i in range(SIDE)]


def edges():
    out = []
    for j in range(SIDE):
        for i in range(SIDE):
            n = j * SIDE + i
            out += [(n, n + 1)] if i + 1 < SIDE else []
            out += [(n, n + SIDE)] if j + 1 < SIDE else []
    return out


def ball(radius=0.5, center=(0.0, 0.0, 0.0), rings=8, around=12):
    points = [(0.0, radius, 0.0)]
    for r in range(1, rings):
        a = math.pi * r / rings
        points += [(radius * math.sin(a) * math.cos(2 * math.pi * k / around), radius * math.cos(a),
                    radius * math.sin(a) * math.sin(2 * math.pi * k / around)) for k in range(around)]
    points.append((0.0, -radius, 0.0))
    last, faces = len(points) - 1, []
    for k in range(around):
        n = (k + 1) % around
        faces.append((0, 1 + k, 1 + n))
        for r in range(rings - 2):
            a, b = 1 + r * around, 1 + (r + 1) * around
            faces += [(a + k, b + k, b + n), (a + k, b + n, a + n)]
        faces.append((last, 1 + (rings - 2) * around + n, 1 + (rings - 2) * around + k))
    return [tuple(c + o for c, o in zip(p, center)) for p in points], faces


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def closest(p, a, b, c):
    """Closest place on a triangle: the plane when it falls inside, else the nearest edge."""
    n = cross(sub(b, a), sub(c, a))
    q = sub(p, tuple(x * dot(sub(p, a), n) / dot(n, n) for x in n))
    if all(dot(cross(sub(e, s), sub(q, s)), n) >= 0 for s, e in ((a, b), (b, c), (c, a))):
        return math.dist(p, q)
    best = math.inf
    for s, e in ((a, b), (b, c), (c, a)):
        d = sub(e, s)
        t = min(1.0, max(0.0, dot(sub(p, s), d) / dot(d, d)))
        best = min(best, math.dist(p, tuple(x + t * y for x, y in zip(s, d))))
    return best


class Vector(list):
    def __init__(self, values=(0.0, 0.0, 0.0)):
        super().__init__(values)


class Geo:
    def __init__(self, points, faces=(), kind=POLYGON, prim=None, v=None):
        self.points, self.faces, self.kind, self.pscale = list(points), list(faces), kind, None
        self.per_prim, self.v = prim or {}, v

    def pointFloatAttribValues(self, name):
        if name == "pscale":
            return tuple(self.pscale for _ in self.points)
        return tuple(c for p in (self.points if name == "P" else self.v) for c in p)

    def findPointAttrib(self, name):
        there = {"P": True, "v": self.v is not None, "pscale": self.pscale is not None}
        return name if there.get(name) else None

    def findPrimAttrib(self, name):
        return name if name in self.per_prim else None

    def primFloatAttribValues(self, name):
        return tuple(self.per_prim[name])

    primStringAttribValues = primFloatAttribValues

    def intrinsicValue(self, name):
        return {"pointcount": len(self.points), "primitivecount": len(self.faces)}[name]

    def prim(self, index):
        return SimpleNamespace(type=lambda: self.kind, points=lambda: tuple(
            SimpleNamespace(number=lambda n=n: n) for n in self.faces[index]))

    def boundingBox(self):
        lo, hi = ([f(p[i] for p in self.points) for i in range(3)] for f in (min, max))
        return SimpleNamespace(minvec=lambda: lo, maxvec=lambda: hi)

    def nearestPrim(self, position):
        where = [closest(tuple(position), *(self.points[n] for n in f)) for f in self.faces]
        return self.prim(where.index(min(where))), 0.5, 0.5, min(where)

    def intersect(self, origin, direction, position, normal, uvw, min_hit=0.01, max_hit=1e18, tolerance=0.01):
        best = None
        for number, face in enumerate(self.faces):
            a, b, c = (self.points[n] for n in face)
            e1, e2 = sub(b, a), sub(c, a)
            h = cross(direction, e2)
            det = dot(e1, h)
            if abs(det) < 1e-12:
                continue
            s = sub(origin, a)
            u, q = dot(s, h) / det, cross(s, e1)
            v, t = dot(direction, q) / det, dot(e2, q) / det
            if u >= 0 and v >= 0 and u + v <= 1 and min_hit < t < max_hit and (best is None or t < best[0]):
                best = (t, number)
        if best is None:
            return -1
        position[:] = [o + best[0] * d for o, d in zip(origin, direction)]
        return best[1]


# ----------------------------------------------------------------------------- the scene

class Node:
    def __init__(self, *outputs, needs=False, parms=None):
        self.outputs, self.needs, self.values, self.read = outputs, needs, parms or {}, 0
        self.moves, self.said = False, ()

    def needsToCook(self):
        return self.needs

    def geometry(self, output=0):
        assert not self.needs, "reading this node would cook it"
        self.read += 1
        return self.outputs[output] if output < len(self.outputs) else None

    def parm(self, name):
        return SimpleNamespace(eval=lambda: self.values[name]) if name in self.values else None

    def parmTuple(self, name):
        if name in self.values:
            return [SimpleNamespace(eval=lambda v=v: v) for v in self.values[name]]

    def isTimeDependent(self):
        return self.moves

    def name(self):
        return "cloth_solver"

    def errors(self):
        return self.said


class Home:
    def __init__(self, nodes, shown=True, **facts):
        self.nodes, self.shown = nodes, shown
        self.facts = dict({"constraints": "constraints", "solver": "solver", "cache": "cache", "collider": "",
                           "ground": None, "thickness": 0.01, "start": 1}, **facts)

    def userData(self, key):
        return json.dumps(self.facts) if key == "synapse_cloth" else None

    def node(self, path):
        return self.nodes.get(path)

    def path(self):
        return "/obj/napkin_cloth"

    def isDisplayFlagSet(self):
        return self.shown


REST = sheet()


def streams(points=None, count=None, kinds=None):
    """The solver's constraint stream: a distance prim on each edge, and one bend prim."""
    pairs = edges()
    return Geo(points or REST, pairs + [(0, 1, 2)], prim={
        "type": ["distance"] * len(pairs) + ["bend"],
        "restlength": [0.1] * len(pairs) + [170.0]})


def scene(now, frame=24, constraints="same", collider=None, needs=(), loaded=0, v=None, **facts):
    lines = streams(now) if constraints == "same" else constraints
    nodes = {"constraints": Node(Geo(REST), needs="constraints" in needs),
             "solver": Node(Geo(now, v=v), lines, needs="solver" in needs),
             "cache": Node(Geo(now, v=v), lines, needs="cache" in needs, parms={"loadfromdisk": loaded})}
    if collider is not None:
        nodes["collider"] = Node(collider)
        facts["collider"] = "collider"
    home = Home(nodes, **facts)
    hou = SimpleNamespace(frame=lambda: float(frame), Vector3=Vector, primType=SimpleNamespace(Polygon=POLYGON))
    return home, hou


def ask(*args, **kwargs):
    home, hou = scene(*args, **kwargs)
    answer = C.check(home, hou)
    return answer, {r["name"]: r for r in answer["rows"]}


# ----------------------------------------------------------------------------- the tests

def test_a_healthy_cloth_on_a_ball_passes_and_the_first_line_counts():
    answer, rows = ask(sheet(y=0.52), collider=Geo(*ball()), ground=-1.0, frame=10)
    assert {r["state"] for r in rows.values()} == {"passed"}
    first, *rest = answer["says"].splitlines()
    assert first == f"Frame 10: {len(rows)} checks passed, none failed."
    assert len(rest) == len(rows)


def test_one_point_at_nan_is_the_only_thing_said():
    now = sheet(y=0.6)
    now[7] = (math.nan, 0.0, 0.0)
    answer, rows = ask(now, collider=Geo(*ball()), ground=0.0)
    assert list(rows) == ["positions"] and rows["positions"]["state"] == "failed"
    assert "1 of 121" in rows["positions"]["says"]


@pytest.mark.parametrize("scale,state", [(1.02, "passed"), (1.07, "unsure"), (1.15, "failed")])
def test_stretch_is_graded_by_how_far_the_edges_pulled(scale, state):
    _, rows = ask(sheet(scale=scale))
    assert rows["stretch"]["state"] == state
    assert f"{(scale - 1) * 100:.1f} %" in rows["stretch"]["says"]


def test_one_edge_pulled_very_far_fails_though_the_rest_is_fine():
    now = sheet()
    now[0] = (now[0][0] - 0.05, now[0][1], now[0][2])
    _, rows = ask(now)
    assert rows["stretch"]["state"] == "failed"


def test_a_cloth_that_shrank_is_not_called_stretched():
    assert ask(sheet(scale=0.9))[1]["stretch"]["state"] == "passed"
    crumpled = ask(sheet(scale=0.3))[1]["stretch"]
    assert crumpled["state"] == "unsure" and "squashed by 70 %" in crumpled["says"]


def test_a_cloth_that_slid_off_onto_the_ground_is_not_said_to_be_on_the_ball():
    _, rows = ask(sheet(y=0.01, scale=0.99, at=(3.0, 0.0)), collider=Geo(*ball(center=(0.0, 0.45, 0.0), radius=0.45)), ground=0.0)
    assert rows["fell past"]["state"] == "unsure" and "slid off" in rows["fell past"]["says"]


def test_a_cloth_hanging_over_a_thin_table_did_not_fall_past():
    hanging = [(x * 0.2, 0.5 if abs(x) < 0.15 else 0.2, z) for x, _, z in REST]
    thin = [(x, y * 0.05 + 0.45, z) for x, y, z in ball()[0]]
    assert ask(hanging, collider=Geo(thin, ball()[1]))[1]["fell past"]["state"] == "passed"


def test_a_cape_that_starts_below_the_head_is_not_said_to_have_slid_off():
    tall = Geo(*ball(center=(0.0, 1.5, 3.0), radius=1.5))
    assert ask(sheet(y=0.9), collider=tall)[1]["fell past"]["state"] == "passed"


def test_the_ground_and_thickness_are_the_ones_in_the_scene_now():
    home, hou = scene(sheet(y=-1.0), ground=0.0)
    home.nodes["solver"].values = {"useground": 1, "groundpos": (0.0, -1.0, 0.0)}
    assert {r["name"]: r for r in C.check(home, hou)["rows"]}["ground"]["state"] == "passed"
    home.nodes["solver"].values["useground"] = 0
    assert {r["name"]: r for r in C.check(home, hou)["rows"]}["ground"]["state"] == "not checked"
    home, hou = scene(sheet(y=-0.03), ground=0.0)
    home.nodes["cache"].outputs[0].pscale = 0.05
    assert {r["name"]: r for r in C.check(home, hou)["rows"]}["ground"]["state"] == "passed"


def test_a_source_that_moves_does_not_hide_a_cloth_that_stands_still():
    home, hou = scene(REST, frame=5, v=[(0.0, 0.0, 0.0)] * len(REST))
    home.nodes["constraints"].outputs = (Geo(sheet(y=1.2)),)
    home.nodes["constraints"].moves = True
    assert {r["name"]: r for r in C.check(home, hou)["rows"]}["moving"]["state"] == "failed"


def test_a_cloth_that_blew_up_without_constraints_is_not_all_passed():
    rows = ask(sheet(scale=500.0), constraints=Geo([]))[1]
    assert rows["stretch"]["state"] == "not checked" and rows["size"]["state"] == "unsure"


def test_a_solver_error_and_manual_update_are_said_instead_of_let_it_finish():
    home, hou = scene(REST, needs=("cache", "solver"))
    hou.updateModeSetting = lambda: "updateMode.Manual"
    assert "Manual update" in C.check(home, hou)["says"]
    home.nodes["solver"].said = ("No OpenCL device.",)
    assert "No OpenCL device." in C.check(home, hou)["says"]


def test_falling_through_the_ground_fails_with_the_depth():
    _, rows = ask(sheet(y=-0.5), ground=0.0)
    assert rows["ground"]["state"] == "failed" and "0.5" in rows["ground"]["says"]


def test_lying_in_the_ground_by_less_than_the_thickness_passes():
    assert ask(sheet(y=-0.005), ground=0.0)[1]["ground"]["state"] == "passed"


def test_no_ground_is_not_a_pass():
    assert ask(sheet())[1]["ground"]["state"] == "not checked"


def test_half_inside_a_ball_fails_with_the_share():
    # A sheet through the middle of a ball wider than half of it.
    _, rows = ask(sheet(y=0.0), collider=Geo(*ball(radius=0.4)))
    row = rows["collider"]
    assert row["state"] == "failed"
    share = sum(math.hypot(p[0], p[2]) < 0.38 for p in REST) / len(REST) * 100
    said = float(row["says"].split(" %")[0].split()[-1])
    assert abs(said - share) < 8


def test_an_open_collider_and_a_ball_that_is_no_mesh_are_not_checked():
    points, faces = ball()
    _, rows = ask(sheet(y=0.0), collider=Geo(points, faces[1:]))
    assert rows["collider"]["state"] == "not checked" and "open" in rows["collider"]["says"]
    _, rows = ask(sheet(y=0.0), collider=Geo(points[:1], [(0,)], kind=SPHERE))
    assert rows["collider"]["state"] == "not checked"


def test_fell_past_the_collider_is_unsure():
    _, rows = ask(sheet(y=-3.0), collider=Geo(*ball()))
    assert rows["collider"]["state"] == "passed"
    assert rows["fell past"]["state"] == "unsure" and "may have fallen past" in rows["fell past"]["says"]


def test_stuck_early_fails_and_settled_late_does_not():
    assert ask(REST, frame=5)[1]["moving"]["state"] == "failed"
    assert ask(REST, frame=60)[1]["moving"]["state"] == "not checked"
    assert ask(REST, frame=1)[1]["moving"]["state"] == "not checked"
    assert ask(sheet(y=0.9), frame=5)[1]["moving"]["state"] == "passed"


def test_early_frames_count_from_where_the_shot_starts():
    assert ask(REST, frame=1005, start=1001)[1]["moving"]["state"] == "failed"
    assert ask(REST, frame=1060, start=1001)[1]["moving"]["state"] == "not checked"


def test_without_the_rest_mesh_the_speed_says_if_it_moves():
    kw = {"frame": 5, "needs": ("constraints",)}
    assert ask(REST, v=[(0.0, -2.0, 0.0)] * len(REST), **kw)[1]["moving"]["state"] == "passed"
    assert ask(REST, v=[(0.0, 0.0, 0.0)] * len(REST), **kw)[1]["moving"]["state"] == "failed"
    assert ask(REST, **kw)[1]["moving"]["state"] == "not checked"


def test_a_loaded_cache_without_constraints_leaves_stretch_unchecked():
    for nothing in (None, Geo([])):
        home, hou = scene(sheet(y=0.6), constraints=nothing, loaded=1, needs=("solver",))
        rows = {r["name"]: r for r in C.check(home, hou)["rows"]}
        assert rows["stretch"]["state"] == "not checked"
        assert home.nodes["solver"].read == 0


def test_constraints_that_do_not_line_up_are_not_guessed_at():
    # Same count, another order: every length would come out wild, though the cloth is fine.
    shuffled = streams(REST[::-1])
    shuffled.faces = [((a * 37) % 121, (b * 53) % 121) for a, b in edges()] + [(0, 1, 2)]
    assert ask(sheet(y=0.4), constraints=shuffled)[1]["stretch"]["state"] == "not checked"
    # Fewer points, somewhere else.
    assert ask(sheet(y=0.4), constraints=Geo(sheet(y=9)[:50], [(0, 1)], prim={
        "type": ["distance"], "restlength": [0.1]}))[1]["stretch"]["state"] == "not checked"


def test_extra_points_after_the_cloths_own_are_measured_at_their_own_places():
    now = sheet(scale=1.15)
    more = streams(now + [(0.0, 5.0, 0.0)])
    assert ask(now, constraints=more)[1]["stretch"]["state"] == "failed"


def test_a_rest_pose_constraint_stream_is_read_at_the_cloths_places():
    assert ask(sheet(scale=1.15), constraints=streams(REST))[1]["stretch"]["state"] == "failed"


def test_a_cloth_that_blew_up_is_stretched_not_unreadable():
    assert ask(sheet(scale=6.0), constraints=streams(REST))[1]["stretch"]["state"] == "failed"


def test_a_big_constraint_stream_is_sampled_and_says_so(monkeypatch):
    monkeypatch.setattr(C, "MOST_EDGES", 50)
    says = ask(sheet(scale=1.15))[1]["stretch"]
    assert says["state"] == "failed" and "of 220" in says["says"]


@pytest.mark.parametrize("node", ["solver", "cache"])
def test_an_uncooked_frame_is_said_and_nothing_is_read(node):
    home, hou = scene(REST, needs=(node,))
    answer = C.check(home, hou)
    assert "go to the frame" in answer["says"].lower() and answer["rows"] == []
    assert not any(n.read for n in home.nodes.values())
    assert C.sample(home, hou)["needs_cook"] is True


def test_a_hidden_cloth_is_said_to_be_hidden():
    home, hou = scene(REST)
    home.shown = False
    answer = C.check(home, hou)
    assert "hidden" in answer["says"] and answer["rows"] == []


def test_an_empty_cloth_fails():
    answer, rows = ask([], constraints=None)
    assert rows["positions"]["state"] == "failed"


PINS = {"group": "pins", "chosen": 2, "held": 11, "most": 16}


def pinned(held, source=2, group="pins", **facts):
    home, hou = scene(sheet(y=0.9), pins=PINS, **facts)
    mesh, start = Geo(REST), Geo(REST)
    for geo, count in ((mesh, held), (start, source)):
        geo.findPointGroup = lambda name, count=count: SimpleNamespace(points=lambda: [0] * count) if name == "pins" else None
    home.nodes["constraints"] = Node(mesh, needs="constraints" in facts.get("needs", ()), parms={"pingroup": group})
    home.nodes["cloth_source"] = Node(start)
    return {r["name"]: r for r in C.check(home, hou)["rows"]}["pins"]


@pytest.mark.parametrize("held, state, words", [(11, "passed", "11 of"), (90, "failed", "about 11 were chosen"),
                                                (0, "failed", "nothing holds")])
def test_pins_that_spread_or_are_lost_fail(held, state, words):
    row = pinned(held)
    assert row["state"] == state and words in row["says"]


def test_pins_the_artist_changed_since_are_not_judged():
    assert "Build the cloth again" in pinned(90, source=40)["says"]
    assert "another pin group" in pinned(90, group="mine")["says"]
    assert pinned(90, source=40)["state"] == pinned(90, group="mine")["state"] == "not checked"


def test_lost_points_are_said():
    now = sheet()[:-3]
    _, rows = ask(now, constraints=None)
    assert rows["points"]["state"] == "failed" and "118" in rows["points"]["says"] and "121" in rows["points"]["says"]


def test_a_slow_collider_stops_at_the_time_limit(monkeypatch):
    monkeypatch.setattr(C, "SECONDS", 0.0)
    assert ask(sheet(y=0.0), collider=Geo(*ball()))[1]["collider"]["state"] == "not checked"


def test_the_words_promise_nothing_about_looks():
    says = ask(sheet(y=0.52), collider=Geo(*ball()), ground=-1.0)[0]["says"]
    assert not any(w in says.lower() for w in (" good", "perfect", "looks", " - ", "\u2014", "\u2013"))
    for line in says.splitlines():
        assert line.endswith(".")


# ----------------------------------------------------------------------------- scripts/cloth_probe.py
# Its flow against a stand-in, with node types and parameters from the 22.0.508 catalogue. The cloth here
# just sinks, so this finds typing mistakes and shows that a fault is reported. It proves nothing about Houdini.

import importlib.util
import os
import sys
from pathlib import Path

import synapse.sims
import test_sims_h22 as S

_spec = importlib.util.spec_from_file_location(
    "cloth_probe", Path(__file__).resolve().parents[1] / "scripts/cloth_probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def named(names):
    return [SimpleNamespace(name=lambda n=n: n) for n in names]


class FullGeo(Geo):
    groups, uv, sizes = {}, False, ()

    def pointFloatAttribValues(self, name):
        return self.sizes if name == "pscale" else super().pointFloatAttribValues(name)

    def pointAttribs(self):
        return named(["P", "uv"] if self.uv else ["P"])

    def primAttribs(self):
        return named(self.per_prim)

    def primGroups(self):
        return named(["stretch", "bend"])

    def vertexAttribs(self):
        return []

    globalAttribs = vertexAttribs

    def pointGroups(self):
        return named(self.groups)

    def findPointGroup(self, name):
        if name in self.groups:
            return SimpleNamespace(points=lambda: [SimpleNamespace(number=lambda n=n: n) for n in self.groups[name]])


class Round(FullGeo):
    """A ball whose rays and distances are worked out from its radius, for speed."""

    def __init__(self, radius, center):
        super().__init__(*ball(radius, center))
        self.radius, self.center = radius, center

    def nearestPrim(self, position):
        return self.prim(0), 0.5, 0.5, abs(math.dist(position, self.center) - self.radius)

    def intersect(self, origin, direction, position, normal, uvw, min_hit=0.01, max_hit=1e18, tolerance=0.01):
        away = sub(origin, self.center)
        half = dot(away, direction)
        under = half * half - dot(away, away) + self.radius ** 2
        for t in (-half - math.sqrt(max(under, 0)), -half + math.sqrt(max(under, 0))):
            if under > 0 and t > min_hit:
                position[:] = [o + t * d for o, d in zip(origin, direction)]
                return 0
        return -1


class ProbeNode(S.FakeNode):
    """A source node, with geometry worked out from its parameters."""

    def createNode(self, type_name, name):
        node = ProbeNode(self.hou, self.childTypeCategory(), type_name, name, self,
                         self.childTypeCategory().spec(type_name))
        self._children.append(node)
        return node

    skipped = False

    def bypass(self, on):
        self.skipped = on

    def errors(self):
        return ()

    def needsToCook(self):
        return False

    def isTimeDependent(self):
        return False

    def values(self, name):
        return [p.eval() for p in self.parmTuple(name)]

    def worldTransform(self):
        t, s = self.values("t"), self.values("s")
        return lambda p: tuple(a * b + c for a, b, c in zip(p, s, t))

    def geometry(self, output=0):
        kind = self.type_name
        if kind in ("attribwrangle", "xform"):
            source = self.inputs()[0].geometry()
            up = 0.02 * (self.hou.frame() - 1) if kind == "xform" else 0.0
            geo = FullGeo([(x, y + up, z) for x, y, z in source.points], source.faces)
            geo.groups, geo.uv = dict(source.groups), source.uv
            if kind == "attribwrangle":
                code = self.parm("snippet").eval()
                geo.uv = "v@uv" in code
                keep = (lambda n: n < 2) if "< 2" in code else (lambda n: n in (0, 3)) if "== 3" in code else (lambda n: n % 30 == 0)
                if "pins" in code:
                    geo.groups["pins"] = [n for n in range(len(geo.points)) if keep(n)]
            return geo
        t = self.values("t")
        if kind == "sphere":
            return Round(self.values("rad")[0], t)
        elif kind == "circle":
            points = [(math.cos(k / 40 * 6.283), t[1], math.sin(k / 40 * 6.283)) for k in range(40)]
            faces = [tuple(range(40))]
        else:
            rows, cols, (w, h) = self.values("rows")[0], self.values("cols")[0], self.values("size")
            flat = [(w * (i / (cols - 1) - 0.5), h * (j / (rows - 1) - 0.5)) for j in range(rows) for i in range(cols)]
            upright = self.parm("orient").evalAsString() == "xy"
            points = [(a + t[0], b + t[1], t[2]) if upright else (a + t[0], t[1], b + t[2]) for a, b in flat]
            faces = [(0, 1, cols)]
        return FullGeo(points, faces)


def drape(p, share):
    """A point of a flat sheet, part of the way to where it hangs over a ball of 0.5 at a height of 0.5."""
    share, out = min(1.0, max(0.0, share)), math.hypot(p[0], p[2])
    turn = min(out / 0.52, math.pi / 2)
    wide, high = 0.52 * math.sin(turn), 0.516 + 0.52 * math.cos(turn) - max(0.0, out - 0.52 * math.pi / 2)
    end = (p[0] * wide / (out or 1.0), max(high, 0.02), p[2] * wide / (out or 1.0))
    return tuple(a + share * (b - a) for a, b in zip(p, end))


class ClothNode(ProbeNode):
    """Constraints, solver or cache of the stand-in cloth."""

    sim = None
    done = 0

    def cookCount(self):
        return self.done

    def needsToCook(self):
        if self.hou.never_clean:
            return True
        return self.type_name != "vellumconstraints" and self.sim["cooked"] != self.hou.frame()

    def geometry(self, output=0):
        sim = self.sim
        sim["cooked"] = self.hou.frame()
        if output == 2:
            return FullGeo(*ball(0.5, (0, 0.5, 0)))
        start, sink = sim["start"], 0.0
        if self.type_name != "vellumconstraints":
            sink = 0.002 * (self.hou.frame() - 1)
        held = () if self.hou.pins_fall else sim["pins"]
        if sim["lands"] and self.type_name != "vellumconstraints":
            start = [drape(p, (self.hou.frame() - (1 if self.hou.jumps else 4)) / 16) for p in start]
            sink = min(sink, 0.006)
        lift = 0.02 * (self.hou.frame() - 1) if sim["moves"] else 0.0
        if self.hou.misses:
            sink *= 25
        points = [(x, y + lift, z) if n in held else (x, y - sink, z) for n, (x, y, z) in enumerate(start)]
        if output == 0:
            geo = FullGeo(points)
            keep = self.hou.node(self.parent().path() + "/keep_pins")
            spread = self.hou.pins_spread or (keep is not None and keep.skipped)
            geo.groups, geo.uv = {"pins": sim["spread"] if spread else sim["pins"]}, True
            geo.sizes = [0.01] * len(points)
            return geo
        pairs = [(n, n + 1) for n in range(len(start) - 1)]
        lengths = [math.dist(start[a], start[b]) for a, b in pairs]
        return FullGeo(points, pairs + [(0, 1, 2)], prim={
            "type": ["distance"] * len(pairs) + ["bend"], "restlength": lengths + [180.0],
            "compressstiffness": [1e7] * (len(pairs) + 1), "stiffness": [1e10] * len(pairs) + [self.hou.bend], "dampingratio": [0.001] * len(pairs) + [0.01]})


def finer(ring, chosen):
    """One face made finer, corners first: (points, the ones held, the ones a Subdivide puts in the group).
    Each new point is a blend of the corners. It is held when only chosen corners are in the blend, and the
    Subdivide in 22.0.508 puts it in their group when one of them is."""
    n, steps = len(ring), 8
    blends = [{k: 1.0} for k in range(n)]
    for k in range(n):
        for i in range(steps):
            for j in range(steps):
                u, v, blend = i / steps, j / steps, {}
                for corner, part in ((k, u), ((k + 1) % n, 1 - u)):
                    blend[corner] = blend.get(corner, 0) + part * (1 - v)
                for corner in range(n):         # the way to the center
                    blend[corner] = blend.get(corner, 0) + v / n
                blend = {c: part for c, part in blend.items() if part > 0}
                if len(blend) > 1:
                    blends.append(blend)
    points = [tuple(sum(part * ring[c][axis] for c, part in b.items()) for axis in range(3)) for b in blends]
    return (points, [k for k, b in enumerate(blends) if chosen.issuperset(b)],
            [k for k, b in enumerate(blends) if chosen.intersection(b)])


def no_playbar(*_range):
    raise RuntimeError("NotAvailable: no playbar without a window")     # what the HOM page says


class ProbeHou(S.CatalogHou):
    primType = SimpleNamespace(Polygon=POLYGON)

    def scaleFromMKS(self, units):
        return 1.0

    class Vector3(Vector):
        def __mul__(self, matrix):
            return matrix(self)

    def __init__(self):
        super().__init__()
        self.obj = ProbeNode(self, self.cats["Object"], "subnet", "obj", None, {"parms": []})
        self.now, self.pins_fall, self.bend = 1.0, False, 1e-4
        self.never_clean = self.misses = self.jumps = self.pins_spread = False
        self.range = [1, 240]
        self.hipFile = SimpleNamespace(isNewFile=lambda: True, save=lambda path=None: None)
        self.playbar = SimpleNamespace(setFrameRange=lambda a, b: self.range.__setitem__(slice(None), (a, b)), setPlaybackRange=no_playbar)
        self.text = SimpleNamespace(expandString=lambda v: str({"$FSTART": self.range[0], "$FEND": self.range[1]}[v]))
        script = "node.parm('constrainttype').set('cloth')\nnode.parm('bendstiffnessexp').set('-2')\nnode.parm('x').set(1)"
        self.shelves = SimpleNamespace(tools=lambda: {"sop_vellumcloth": SimpleNamespace(script=lambda: script)})

    applicationVersionString = staticmethod(lambda: "22.0.508")
    isUIAvailable = staticmethod(lambda: False)
    putenv = staticmethod(lambda name, value: None)
    hscriptExpression = staticmethod(lambda text: "2")

    def node(self, path):
        return self.obj if path == "/obj" else self.registry.get(path)

    def frame(self):
        return self.now

    def setFrame(self, frame):
        self.now = float(frame)

    def sopNodeTypeCategory(self):
        return self.cats["Sop"]

    def nodeType(self, cat, name):
        return SimpleNamespace(definition=lambda: None)


def make(hou, source="", collider="", pin=""):
    """What cloth.make gives back, around a cloth that sinks 2 mm a frame."""
    assert hou.frame() == 1
    home = hou.obj.createNode("geo", f"cloth{len(hou.obj.children())}")
    home.isDisplayFlagSet = lambda: True
    start, pins, spread, moves = [(x * 1.8, 1.1, z * 1.8) for x, _, z in REST], [], [], False
    if source:
        obj = hou.node(source)
        shape = obj.children()[-1]
        geo, put = shape.geometry(), obj.worldTransform()
        start, moves = [put(p) for p in geo.points], shape.type_name == "xform"
        pins = geo.groups.get("pins", [])
        if pin == "top":
            pins = [n for n, p in enumerate(start) if p[1] >= max(q[1] for q in start) - 0.02]
        chosen = len(pins)
        if len(start) < 100:
            around = [0, 1, 3, 2] if len(start) == 4 else list(range(len(start)))
            start, pins, spread = finer([start[n] for n in around], {around.index(n) for n in pins})
            if len(around) == 4:                # the corners keep their numbers
                start[2], start[3] = start[3], start[2]
                pins, spread = ([{2: 3, 3: 2}.get(n, n) for n in group] for group in (pins, spread))
            home.createNode("attribwrangle", "keep_pins")
    sim, nodes = {"start": start, "pins": pins, "spread": spread or pins, "moves": moves, "cooked": 0, "lands": bool(collider or not source)}, {}
    for role, kind in (("constraints", "vellumconstraints"), ("solver", "vellumsolver"), ("cache", "vellumio::2.0")):
        node = ClothNode(hou, hou.cats["Sop"], kind, role, home, hou.cats["Sop"].spec(kind))
        node.sim, nodes[role] = sim, node.path()
        node.evalParm = lambda name, node=node: node.parm(name).evalAsString() if name == "cachedir" else node.parm(name).eval()
        home._children.append(node)
    hou.node(nodes["constraints"]).parm("constrainttype").set("cloth")
    hou.node(nodes["constraints"]).parm("bendstiffnessexp").set("-4")
    hou.node(nodes["constraints"]).parm("pingroup").set({"group": "pins", "top": "synapse_top"}.get(pin, ""))
    hou.node(nodes["solver"]).parm("useground").set(1)
    round_ball = home.createNode("sphere", "ball")
    round_ball.parmTuple("t").set((0.0, 0.5, 0.0))
    round_ball.parmTuple("rad").set((0.5, 0.5, 0.5))
    facts = {"constraints": "constraints", "solver": "solver", "cache": "cache", "collider": "ball",
             "ground": 0.0, "thickness": 0.01, "start": 1}
    if pin == "group":
        facts["pins"] = {"group": "pins", "chosen": chosen, "held": len(pins), "most": math.ceil(1.2 * len(pins)) + 2}
    home.userData, home.node = lambda key: json.dumps(facts), lambda path: hou.node(f"{home.path()}/{path}")
    return dict(nodes, home=home.path(), collider="ball", pinned=len(pins), points=len(start), notes=[])


class Child:
    """The hython that step x starts, with a script that has none of our code."""

    returncode = 139

    def __init__(self, command, **_how):
        script = Path(command[-1]).read_text(encoding="utf-8")
        compile(script, "bare", "exec")
        assert "import synapse" not in script and "from synapse" not in script

    def communicate(self, timeout=None):
        return "cooked 100 points, synapse loaded: False\n", None


@pytest.fixture()
def houdini(monkeypatch, tmp_path):
    hou = ProbeHou()
    hou.hip = str(tmp_path / "scene")
    stub = SimpleNamespace(make=make)
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setitem(sys.modules, "synapse.sims.cloth", stub)
    monkeypatch.setattr(synapse.sims, "cloth", stub, raising=False)
    monkeypatch.setenv("HOUDINI_USER_PREF_DIR", str(tmp_path / "prefs"))
    monkeypatch.setattr(S.FakeParm, "setExpression", lambda self, text: None, raising=False)
    monkeypatch.setattr(S.FakeParm, "pressButton", lambda self: None, raising=False)
    monkeypatch.setattr(probe.subprocess, "Popen", Child)
    monkeypatch.setenv("HFS", str(tmp_path / "hfs"))

    def start(path, confirmed=False):
        if not confirmed:
            return {"state": "needs_yes"}
        folder = hou.node(path).parm("cachedir").evalAsString()
        os.makedirs(folder)
        for frame in range(probe.CACHE_FRAMES):
            Path(folder, f"c.{frame}.bgeo.sc").write_text("x")
        return {"state": "running"}

    monkeypatch.setattr(probe.CC, "estimate", lambda path: {"says": "about 1 MB"})
    monkeypatch.setattr(probe.CC, "start", start)
    monkeypatch.setattr(probe.CC, "status", lambda path: {"state": "complete", "says": "done"})
    monkeypatch.setattr(probe.time, "sleep", lambda seconds: None)
    return hou


def run_probe(tmp_path, *more):
    out = tmp_path / "probe.json"
    code = probe.main(["--out", str(out), *more])
    return code, {s["step"]: s for s in json.loads(out.read_text())["steps"]} if out.exists() else None


def test_the_probe_runs_every_step_and_a_sound_cloth_passes(houdini, tmp_path):
    code, steps = run_probe(tmp_path)
    states = {k: v["status"] for k, v in steps.items()}
    # f: the stand-in has no remesh node. h: the planted tool script bends a hundred times stiffer.
    assert states == dict.fromkeys("abcdegijkx", "ok") | {"f": "differ", "h": "differ"}, steps
    assert code == 0
    assert steps["h"]["seen"]["differs"] == ["tool sop_vellumcloth: bendstiffnessexp is ['-2'] there and -4 here"]
    assert steps["k"]["seen"]["test scene"]["passed"] == "3 of 3 runs reached frame 48"
    assert steps["a"]["seen"]["runs"][0]["on the ball at the end"]["lowest"] < 0.5


def test_the_probe_does_not_pass_a_sheet_that_pushes_itself_apart(houdini, tmp_path):
    houdini.jumps = True
    assert "pushes itself apart" in str(run_probe(tmp_path, "--only", "b")[1]["b"]["seen"]["problems"])


def test_the_probe_does_not_pass_a_cloth_that_misses_the_ball(houdini, tmp_path):
    houdini.misses = True
    code, steps = run_probe(tmp_path, "--only", "a")
    assert code == 1 and "doesn't lie on top of the ball" in str(steps["a"]["seen"]["problems"])


def test_the_probe_still_measures_when_needs_to_cook_is_never_false(houdini, tmp_path):
    houdini.never_clean = True
    code, steps = run_probe(tmp_path, "--only", "a")
    assert code == 1 and "needsToCook() is True" in str(steps["a"]["seen"]["problems"])
    assert "stretch, passed" in str(steps["a"]["seen"]["runs"][0]["checks"]["48"])


def test_the_probe_leaves_the_graphics_card_alone_when_the_processor_was_asked_for(houdini, tmp_path, monkeypatch):
    monkeypatch.setenv("HOUDINI_OCL_DEVICETYPE", "CPU")
    houdini.hscriptExpression = lambda text: "4"
    assert run_probe(tmp_path) == (2, {})
    assert "device type is '4'" in json.loads((tmp_path / "probe.json").read_text())["ended"]


def test_a_reset_button_that_cannot_run_is_noted_and_the_simulation_still_starts_over(houdini, tmp_path, monkeypatch):
    def broken(self, *keys):
        raise RuntimeError("no hdefereval")
    monkeypatch.setattr(S.FakeParm, "pressButton", broken)
    assert run_probe(tmp_path, "--only", "a")[0] == 0
    notes = json.loads((tmp_path / "probe.json").read_text())["notes"]
    assert any("no hdefereval" in n for n in notes)


def test_the_probe_reports_pins_that_fall_and_goes_on(houdini, tmp_path):
    houdini.pins_fall = True
    code, steps = run_probe(tmp_path, "--only", "c,e,j")
    assert code == 1
    assert [steps[k]["status"] for k in "cej"] == ["failed", "failed", "ok"]


def test_the_probe_fails_when_the_finer_mesh_is_held_all_over(houdini, tmp_path):
    houdini.pins_spread = True
    code, steps = run_probe(tmp_path, "--only", "d")
    assert code == 1 and "points are held, not the" in str(steps["d"]["seen"]["problems"])


def test_a_crash_that_is_not_explained_is_said_and_does_not_fail_the_run(houdini, tmp_path, monkeypatch):
    monkeypatch.setattr(Child, "returncode", 0)
    code, steps = run_probe(tmp_path, "--only", "x")
    assert code == 0 and steps["x"]["status"] == "differ" and "not explained" in str(steps["x"]["seen"]["differs"])


def test_sidefx_s_formula_for_the_bend_stiffness_counts_as_ours(houdini, tmp_path):
    script = ("scale = hou.scaleFromMKS('kg1m-2')\nbendexp = int(round(-4 - math.log10(scale)))\n"
              "node.parm('constrainttype').set('cloth')\nnode.parm('bendstiffnessexp').set(bendexp)")
    houdini.shelves = SimpleNamespace(tools=lambda: {"sop_vellumcloth": SimpleNamespace(script=lambda: script)})
    steps = run_probe(tmp_path, "--only", "h")[1]
    assert steps["h"]["status"] == "ok" and steps["h"]["seen"]["differs"] == []


def test_a_value_a_tool_works_out_is_looked_up():
    script = "bendexp = '-4'\nif thick:\n    bendexp = '-2'\nnode.parm('bendstiffnessexp').set(bendexp)\n"
    assert probe.settings_in(script) == {"bendstiffnessexp": "bendexp"}
    assert probe.worked_out(script, "bendexp") == ["-4", "-2"] and probe.worked_out(script, "True") == ["True"]


def test_the_probe_says_what_the_bend_stiffness_really_is(houdini, tmp_path):
    houdini.bend = 1.0
    steps = run_probe(tmp_path, "--only", "b")[1]
    assert steps["b"]["status"] == "differ" and "not 0.0001" in str(steps["b"]["seen"]["differs"])


def test_a_step_that_breaks_or_runs_over_is_kept_in_the_file(houdini, tmp_path, monkeypatch):
    def breaks(run):
        raise RuntimeError("no such node")

    def slow(run):
        run.seen["frames"] = 7
        run.end = 0.0
        run.in_time()

    round_ball = [s for s in probe.STEPS if s[0] == "j"]
    monkeypatch.setattr(probe, "STEPS", [("x", 5, "", breaks), ("y", 5, "", slow)] + round_ball)
    code, steps = run_probe(tmp_path)
    assert code == 1 and "no such node" in steps["x"]["why"]
    assert "out of time" in steps["y"]["why"] and steps["y"]["seen"] == {"frames": 7}
    assert steps["j"]["status"] == "ok"


@pytest.mark.parametrize("why", ["window", "prefs", "build", "scene"])
def test_the_probe_refuses_a_houdini_somebody_works_in(houdini, tmp_path, monkeypatch, why):
    if why == "window":
        houdini.isUIAvailable = lambda: True
    elif why == "prefs":
        monkeypatch.delenv("HOUDINI_USER_PREF_DIR")
    elif why == "build":
        houdini.applicationVersionString = lambda: "22.0.429"
    else:
        houdini.obj.createNode("geo", "mine")
    assert run_probe(tmp_path) == (2, None)
