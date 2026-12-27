"""First questions to Houdini 22.0.508 for a "make this break" setup. There is no setup yet: this builds the short chain by hand
(box, RBD Material Fracture, RBD Bullet Solver) and writes down what comes out.

    hython scripts/break_probe.py --out break_probe.json

It runs as scripts/cloth_probe.py does, whose limits it uses. A step is "ok" when it could be measured. Nothing here is a pass mark.
"""
from __future__ import annotations

import collections
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pyro_probe as Q  # noqa: E402 -- it also puts python/ on the path
from pyro_probe import P, R  # noqa: E402

STEPS: list = []
FRAMES = 40                 # two units down take 15 frames at 24 a second, then it lands


def step(letter, seconds, expected):
    def mark(function):
        STEPS.append((letter, seconds, expected, function))
        return function
    return mark


def chain(run, name, size=1.0, height=2.0, kind="box", fracture=None, solver=None, ball=False):
    """An object that falls from ``height`` of its own sizes. Gives the object, the fracture node and the solver."""
    hou = run.hou
    home = hou.node("/obj").createNode("geo", name)
    make = lambda what, called: home.createNode(R.resolve_type("Sop", what, hou), called)     # noqa: E731
    shape = make(kind, "shape")
    if kind == "box":
        shape.parmTuple("size").set((size,) * 3)
        shape.parmTuple("t").set((0.0, size * (0.5 + height), 0.0))
    broken = make("rbdmaterialfracture", "pieces")
    broken.setInput(0, shape)
    for parm, value in (fracture or {}).items():
        R.set_parm(broken, parm, value)
    bullet = make("rbdbulletsolver", "falls")
    for n in range(3):
        bullet.setInput(n, broken, n)
    R.set_parm(bullet, "startframe", 1)
    R.set_parm(bullet, "useground", 1)
    for parm, value in (solver or {}).items():
        R.set_parm(bullet, parm, value)
    if ball:
        hit = make("sphere", "ball")
        R.set_menu(hit, "type", "polymesh")
        hit.parmTuple("rad").set((0.4 * size,) * 3)
        moves = make("xform", "comes_down")
        moves.setInput(0, hit)
        moves.parm("ty").setExpression(f"{4 * size} - ({3.4 * size}) * min(1, ($F - 1) / 12)", hou.exprLanguage.Hscript)
        bullet.setInput(3, moves)
        R.set_menu(bullet, "collision_initialstate", "animatedstatic")
    bullet.setDisplayFlag(True)
    return home, broken, bullet


def pieces(node, output=0):
    """name -> middle of the piece, from the points of a geometry with a name for each face."""
    geo = node.geometry(output)
    if geo is None or geo.findPrimAttrib("name") is None:
        return {}
    sums = collections.defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for prim, name in zip(geo.prims(), geo.primStringAttribValues("name")):
        for point in prim.points():
            at, one = point.position(), sums[name]
            for k in range(3):
                one[k] += at[k]
            one[3] += 1
    return {name: tuple(v / one[3] for v in one[:3]) for name, one in sums.items()}


def holds(node, output=1):
    """How many constraints there are, by name and type, and what they carry."""
    geo = node.geometry(output)
    if geo is None:
        return None
    out = {"prims": len(geo.prims()), "groups": {g.name(): len(g.prims()) for g in geo.primGroups()},
           "attributes": [a.name() for a in geo.primAttribs()]}
    for name in ("constraint_name", "constraint_type"):
        if geo.findPrimAttrib(name) is not None:
            out[name] = dict(collections.Counter(geo.primStringAttribValues(name)))
    for name in ("strength", "propagate_rate", "impulse_halflife"):
        if geo.findPrimAttrib(name) is not None:
            values = geo.primFloatAttribValues(name)
            out[name] = [min(values), sum(values) / len(values), max(values)] if values else []
    return out


def apart(before, after, size):
    """How many pieces lie elsewhere among the others than they did: a piece is loose when its distance to the nearest
    neighbour it had grew by more than a fiftieth of the object."""
    names, loose = [n for n in before if n in after], 0
    for name in names:
        near = min((n for n in names if n != name), key=lambda n: math.dist(before[name], before[n]), default=None)
        if near and abs(math.dist(after[name], after[near]) - math.dist(before[name], before[near])) > 0.02 * size:
            loose += 1
    return loose


def fall(run, name, frames=FRAMES, **about):
    """One run in numbers, kept under ``name``."""
    size = about.get("size", 1.0)
    home, broken, bullet = chain(run, name, **about)
    out = run.seen[name] = {}
    try:
        run.hou.setFrame(1)
        begun = time.perf_counter()
        first = pieces(broken)
        out["seconds to fracture"] = round(time.perf_counter() - begun, 2)
        out["pieces"], out["constraints before"] = len(first), holds(broken)
        seconds, left = [], []
        for frame in range(1, frames + 1):
            run.in_time()
            begun = time.perf_counter()
            run.hou.setFrame(frame)
            bullet.geometry(0)
            seconds.append(round(time.perf_counter() - begun, 3))
            kept = bullet.geometry(1)
            left.append(len(kept.prims()) if kept is not None else None)
        last = pieces(bullet)
        out.update({"seconds a frame": round(sum(seconds) / len(seconds), 3), "worst": max(seconds), "constraints by frame": left,
                    "constraints after": holds(bullet), "loose pieces": apart(first, last, size),
                    "lowest middle": min((p[1] for p in last.values()), default=None),
                    "furthest out": max((math.hypot(p[0], p[2]) for p in last.values()), default=None),
                    "wrong": P.troubles({"pieces": broken, "solver": bullet})})
    finally:
        home.destroy()
        run.write()
    return out


@step("a", 60, "what the fracture node gives for each material, and what the ground menu says")
def materials(run):
    for material in ("concrete", "glass", "wood"):
        home, broken, bullet = chain(run, "look_" + material, fracture={"materialtype": material})
        try:
            run.seen[material] = {"type": broken.type().name(), "outputs": list(broken.type().outputLabels()) if hasattr(broken.type(), "outputLabels") else None,
                                  "pieces": len(pieces(broken)), "constraints": holds(broken), "wrong": P.troubles({"pieces": broken})}
            ground = bullet.parm("useground").parmTemplate()
            run.seen["ground menu"] = dict(zip(ground.menuItems(), ground.menuLabels()))
        finally:
            home.destroy()
            run.write()
    return "ok", run.seen


@step("b", 90, "a crate dropped two of its sizes breaks with the node's own strengths; one standing on the ground stays whole")
def drops(run):
    fall(run, "dropped")
    fall(run, "standing", height=0.0)
    fall(run, "hit_by_a_ball", height=0.0, ball=True)
    return "ok", run.seen


@step("c", 120, "how strong the glue has to be before the same drop breaks nothing")
def strengths(run):
    for value in (0.1, 1.0, 10.0, 100.0, 1000.0):
        fall(run, f"strength_{value:g}".replace(".", "_"), fracture={"concrete_primarystrength": value})
    return "ok", run.seen


@step("d", 90, "whether the same strength breaks a small and a large crate alike")
def sizes(run):
    for size in (0.25, 1.0, 4.0):
        fall(run, f"size_{size:g}".replace(".", "_"), size=size)
    return "ok", run.seen


@step("e", 100, "what more pieces cost")
def many(run):
    for points in (5, 20, 80):
        fall(run, f"cell_points_{points}", fracture={"concrete_scatterpts1": points})
    return "ok", run.seen


def main(argv=None) -> int:
    from synapse.sims import fire  # noqa: PLC0415 -- not used by these steps
    return Q.main(argv, fire, STEPS, "break_probe")


if __name__ == "__main__":
    sys.exit(main())
