"""Random stages, checked against the only judge that counts: make the change, cook again, and look at
the finished stage. When it does change, no reason may be called proven."""
import random

import pytest

pytest.importorskip("pxr")
from stand_in import World  # noqa: E402
from synapse.dive import facts  # noqa: E402
from why_help import ask_why, names  # noqa: E402

EXP, EXP_ON, INT = "xn__inputsexposure_vya", "xn__inputsexposure_control_wcb", "xn__inputsintensity_i0a"
LIGHTS = ["/lights/key", "/lights/rim"]
# Reasons that leave the stage as it was. A light with intensity 0 is hidden from the eye, not from the stage.
_EYE = {"toggle"}


def picture(node):
    """Every value on the finished stage, on what is active and visible."""
    from pxr import UsdGeom
    return sorted((str(p.GetPath()), a.GetName(), str(a.Get())) for p in node.stage().Traverse()
                  if UsdGeom.Imageable(p).ComputeVisibility() != "invisible"
                  for a in p.GetAttributes() if a.HasAuthoredValue())


def script(scene, rng, parent, name, up):
    path, kind = rng.choice(LIGHTS), rng.choice(["set", "double", "off", "hide", "block", "weak"])

    def run(author, _c):
        from pxr import Sdf, UsdGeom
        prim = author.stage.GetPrimAtPath(path)
        if kind == "weak":
            layer = Sdf.Layer.CreateAnonymous("weak.usda")
            layer.ImportFromString('#usda 1.0\nover "lights"\n{\n over "key"\n {\n  float inputs:exposure = 9\n }\n}\n')
            author.base.insert(0, layer)
            return
        if not prim or not prim.IsActive():
            return
        author.touch(prim)
        attr = prim.GetAttribute("inputs:exposure")
        if kind == "set":
            attr.Set(2.25)
        elif kind == "double" and attr.Get() is not None:
            attr.Set(attr.Get() * 2)
        elif kind == "off":
            prim.SetActive(False)
        elif kind == "hide":
            UsdGeom.Imageable(prim).MakeInvisible()
        elif kind == "block":
            attr.Block()
    node = scene.node(parent, "pythonscript", name, up)
    scene.set_python(node, run)
    return node


def light(scene, rng, parent, name, up):
    more = {EXP_ON: "none"} if rng.random() < .2 else {}
    if rng.random() < .15:
        more[INT] = 0.0
    return scene.node(parent, "light", name, up, primpath=rng.choice(LIGHTS),
                      **{EXP: rng.choice([1.0, 2.25, 5.0]), **more})


def build(scene, rng):
    """(the lights to change, the output)"""
    first = light(scene, rng, "/stage", "light0", None)
    pool, lights = [first], [first]
    for i in range(1, rng.randint(5, 12)):
        up = rng.choice(pool[-3:])
        kind = rng.choice(["light", "light", "light", "script", "null", "switch", "merge", "subnet"])
        name = f"{kind}{i}"
        if kind == "light":
            made = light(scene, rng, "/stage", name, up)
            lights.append(made)
            if rng.random() < .15:
                with scene.building():
                    made.parm(EXP).setExpression(f'ch("{rng.choice(lights).path()}/{INT}")')
        elif kind == "script":
            made = script(scene, rng, "/stage", name, up)
        elif kind == "switch":
            made = scene.node("/stage", kind, name, up, rng.choice(pool), input=rng.randint(0, 2))
        elif kind == "merge":
            made = scene.node("/stage", kind, name, up, rng.choice(pool))
        elif kind == "subnet":
            made = scene.node("/stage", kind, name, up)
            with scene.building():
                inner = light(scene, rng, made, "inner", made.indirectInputs()[0] if rng.random() < .7 else None)
            scene.display(inner)
            lights.append(inner)
        else:
            made = scene.node("/stage", kind, name, up)
        if rng.random() < .12:
            with scene.building():
                made.bypass(True)
        pool.append(made)
    out = scene.display(rng.choice(pool[-3:]))
    scene.cook_all()
    return lights, out


def check(scene, seed):
    """How many answers named a reason, and how many changes did show."""
    lights, out = build(scene, random.Random(seed))
    named = showed = 0
    for node in lights:
        whole, one = ask_why(scene, node), ask_why(scene, f"{node.path()}/{EXP}")
        before, parm = picture(out), node.parm(EXP)
        if parm.keyframes():
            continue                    # typing over an expression replaces it: another question
        old = parm.eval()
        scene.set(node, **{EXP: old + 0.37})
        scene.cook_all()
        moved = picture(out) != before
        scene.set(node, **{EXP: old})
        scene.cook_all()
        assert picture(out) == before
        named += one.state == facts.PROVEN
        showed += moved
        for answer in (whole, one):
            if moved and answer.state == facts.PROVEN:
                assert names(answer) <= _EYE, (seed, node.path(), answer.found, answer.way)
    return named, showed


def test_a_proven_reason_is_never_wrong_on_a_stage(make_scene):
    found = [check(make_scene(World()), seed) for seed in range(90)]
    assert sum(n for n, _ in found) > 35 and sum(s for _, s in found) > 35, "the networks test too little"


@pytest.mark.parametrize("world", [World(merge_first_strongest=False), World(active_layer_accumulates=True),
                                   World(data_ids="fresh"), World(indirect_input_node="none")], ids=str)
def test_nor_in_other_worlds(make_scene, world):
    for seed in range(200, 225):
        check(make_scene(world), seed)
