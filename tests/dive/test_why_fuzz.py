"""Random networks, checked against the only judge that counts: make the change, cook again, and
look at the output. When the output does change, no reason may be called proven."""
import random

import pytest
from synapse.dive import facts
from why_help import ask_why, names

_STOPS = {"bypass", "upstream", "flag", "switch", "merge_off", "unused_input", "disabled", "overwritten", "pattern",
          "driven", "frozen"}


def picture(node):
    geo = node.geometry()
    return (tuple(geo.pointFloatAttribValues("P")),
            tuple(geo.pointFloatAttribValues("Cd")) if geo.findPointAttrib("Cd") else ())


def build(scene, rng):
    """A network of 6 to 14 nodes. Returns (the colors to change, the output)."""
    g = scene.geo()
    home, pool, tints = g, [scene.node(g, "box", "box0")], []
    for i in range(rng.randint(5, 13)):
        up, kind = rng.choice(pool[-4:]), rng.choice(
            ["color", "color", "color", "xform", "null", "switch", "merge", "object_merge", "subnet", "attribwrangle"])
        name = f"{kind}{i}"
        if kind == "color":
            more = {"group": rng.choice(["0-3", "nothing_here"])} if rng.random() < .25 else {}
            made = scene.node(home, kind, name, up, colorr=rng.random(), **more)
            tints.append(made)
            if rng.random() < .15 and len(tints) > 1:
                with scene.building():
                    made.parm("colorg").setExpression(f'ch("{rng.choice(tints[:-1]).path()}/colorr")')
        elif kind == "switch":
            made = scene.node(home, kind, name, up, rng.choice(pool), input=rng.randint(0, 2))
        elif kind == "merge":
            made = scene.node(home, kind, name, up, rng.choice(pool))
        elif kind == "object_merge":
            made = scene.node(home, kind, name, numobj=2, objpath1=up.path(), objpath2=rng.choice(pool).path(),
                              enable2=rng.randint(0, 1))
        elif kind == "subnet":
            made = scene.node(home, kind, name, up)
            inner = scene.node(made, "color", "inner", made.indirectInputs()[0] if rng.random() < .6 else
                               scene.node(made, "box", "own"), colorr=rng.random())
            scene.display(inner)
            tints.append(inner)
        elif kind == "attribwrangle":
            made = scene.node(home, kind, name, up, snippet=rng.choice(
                ["@Cd.x *= 0.5;", f'@P.x += ch("{tints[0].path()}/colorr");' if tints else "@P.y += 1;"]))
        else:
            made = scene.node(home, kind, name, up)
        if rng.random() < .15:
            with scene.building():
                made.bypass(True)
        pool.append(made)
    out = scene.display(rng.choice(pool[-3:]))
    scene.cook_all()
    return tints, out


@pytest.mark.parametrize("seed", range(150))
def test_a_proven_stop_really_stops_it(scene, seed):
    rng = random.Random(seed)
    tints, out = build(scene, rng)
    for tint in tints:
        whole, one = ask_why(scene, tint), ask_why(scene, tint.path() + "/colorr")
        before = picture(out)
        old = tint.parm("colorr").eval()
        scene.set(tint, colorr=old + 0.37)
        scene.cook_all()
        moved = picture(out) != before
        scene.set(tint, colorr=old)
        scene.cook_all()
        assert picture(out) == before
        for answer in (whole, one):
            if moved and answer.state == facts.PROVEN:
                assert not names(answer) & _STOPS, (tint.path(), answer.found, answer.way)
