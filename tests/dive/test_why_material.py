"""A shader change that doesn't show because another material was assigned later, and what is said to be
checked on a stage."""
import random

import pytest

pytest.importorskip("pxr")
from synapse.dive import facts  # noqa: E402
from synapse.panel import dive_words  # noqa: E402
from test_why_true import agrees, of  # noqa: E402
from test_why_usd import EXPOSURE, edit, hide, light, shown  # noqa: E402
from why_help import ask_why, cleared, names, state  # noqa: E402

FOLLOWED = ("no_effect", "overwritten", "opinion", "toggle", "light", "pattern")


def look(s, *colors, objects=1):
    """(the library, its shaders) after ``objects`` boxes that come in as /imp0, /imp1..."""
    last = None
    for i in range(objects):
        g = s.geo(f"geo{i}")
        s.display(s.node(g, "box", "OUT"))
        last = s.node("/stage", "sopimport", f"imp{i}", last, soppath=f"/obj/geo{i}/OUT", primpath=f"/imp{i}")
    lib = s.node("/stage", "materiallibrary", "mats", last)
    return lib, [s.node(lib, "mtlxstandard_surface", c, base_color=(1, 0, 0)) for c in colors]


def assign(s, name, above, prims, material):
    return s.node("/stage", "assignmaterial", name, above, primpattern1=prims, matspecpath1=f"/materials/{material}")


def test_a_later_assign_is_named_with_what_it_assigns(worlds):
    s = worlds
    lib, (red, _blue) = look(s, "red", "blue")
    shown(s, assign(s, "second", assign(s, "first", lib, "/imp0/mesh_0", "red"), "/imp0/mesh_0", "blue"))
    for changed in (red, red.parm("base_colorr")):
        a = cleared(ask_why(s, changed), "material")
        c = of(a, "material")
        assert c.path == "/stage/second" and "/materials/blue" in c.says and "/imp0/mesh_0" in c.says
        assert "/stage/second" in c.fix


def test_an_assign_on_the_child_beats_the_one_above(worlds):
    s = worlds
    lib, (red, _blue) = look(s, "red", "blue")
    shown(s, assign(s, "all", assign(s, "one", lib, "/imp0/mesh_0", "blue"), "/imp0", "red"))
    a = cleared(ask_why(s, red), "material")
    assert of(a, "material").path == "/stage/one" and "/materials/blue" in of(a, "material").says


def test_a_binding_taken_off_later_is_named(worlds):
    s = worlds
    lib, (red,) = look(s, "red")

    def clear(author, _c):
        from pxr import UsdShade
        UsdShade.MaterialBindingAPI(author.touch(author.stage.OverridePrim("/imp0/mesh_0"))).UnbindAllBindings()
    shown(s, edit(s, "strip", assign(s, "first", lib, "/imp0/mesh_0", "red"), clear))
    a = cleared(ask_why(s, red), "material")
    assert of(a, "material").path == "/stage/strip" and "takes the material off" in of(a, "material").says


def test_another_object_that_keeps_it_does_not_hide_the_one_that_lost_it(worlds):
    s = worlds
    lib, (red, _blue) = look(s, "red", "blue", objects=2)
    both = assign(s, "both", lib, "/imp0/mesh_0 /imp1/mesh_0", "red")
    shown(s, assign(s, "second", both, "/imp1/mesh_0", "blue"))
    a = cleared(ask_why(s, red))
    lost = [c for c in a.checks if c.name == "material" and c.state == facts.NOT_CHECKED]
    assert len(lost) == 1 and lost[0].path == "/stage/second" and "/imp1/mesh_0" in lost[0].says
    assert "/stage/second" in agrees(a)
    assert "second" in dive_words.why(a).headline


def test_a_hidden_object_that_lost_it_is_not_the_reason(scene):
    s = scene
    lib, (red, _blue) = look(s, "red", "blue")
    second = assign(s, "second", assign(s, "first", lib, "/imp0/mesh_0", "red"), "/imp0/mesh_0", "blue")
    shown(s, edit(s, "drop", second, hide("/imp0", "hide")))
    assert "/stage/second" not in of(ask_why(s, red), "material").says


def test_the_rows_for_a_shader_setting_say_not_checked(worlds):
    s = worlds
    lib, (red, _blue) = look(s, "red", "blue")
    shown(s, assign(s, "first", lib, "/imp0/mesh_0", "red"))
    a = cleared(ask_why(s, red.parm("base_colorr")))
    assert {n: state(a, n) for n in FOLLOWED} == dict.fromkeys(FOLLOWED, facts.NOT_CHECKED)
    assert state(a, "material") == facts.RULED_OUT


@pytest.mark.parametrize("seed", range(25))
def test_random_assignments_against_the_final_stage(scene, seed):
    s, rng = scene, random.Random(seed)
    count = rng.randint(1, 3)
    colors = ["red", "blue", "green"]
    lib, shaders = look(s, *colors, objects=count)
    last, wears, who, ever = lib, {}, {}, {c: set() for c in colors}
    for i in range(rng.randint(1, 5)):
        prims = rng.sample(range(count), rng.randint(1, count))
        color = rng.choice(colors)
        last = assign(s, f"a{i}", last, " ".join(f"/imp{n}/mesh_0" for n in prims), color)
        for n in prims:
            if wears.get(n) != color:
                who[n] = last.path()
            wears[n] = color
            ever[color].add(n)
    shown(s, last)
    for color, shader in zip(colors, shaders):
        a = ask_why(s, shader)
        users = {n for n in wears if wears[n] == color}
        lost = {n for n in ever[color] if wears[n] != color}
        assert ("material" in names(a)) == (not users)
        rows = [c for c in a.checks if c.name == "material" and " assigns " in c.says]
        assert bool(rows) == bool(lost)
        for c in rows:
            assert any(c.path == who[n] and f"/materials/{wears[n]} to /imp{n}/mesh_0" in c.says for n in lost)


# -- values on the stage ---------------------------------------------------------------------------------------

def test_a_value_worked_out_from_it_is_pointed_at(worlds):
    s = worlds
    key = light(s, "key", exposure=3.0)

    def half(author, _c):
        attr = author.touch(author.stage.OverridePrim("/lights/key")).GetAttribute("inputs:exposure")
        attr.Set(attr.Get() * .5)
    shown(s, edit(s, "half", key, half))
    a = cleared(ask_why(s, key.parm(EXPOSURE)))
    assert "1.5 is what counts" in agrees(a) and "1.5" in dive_words.why(a).headline


def test_a_primitive_that_moved_is_pointed_at(worlds):
    s = worlds
    key = light(s, "key", exposure=3.0)

    def move(author, _c):
        from pxr import UsdLux
        author.stage.OverridePrim("/lights/key").SetActive(False)
        author.touch(author.stage.GetPrimAtPath("/lights/key"))
        author.touch(UsdLux.SphereLight.Define(author.stage, "/rig/key").GetPrim())
    shown(s, edit(s, "move", key, move))
    a = cleared(ask_why(s, key.parm(EXPOSURE)))
    assert "moved" in agrees(a)
    assert state(a, "opinion") == state(a, "no_effect") == facts.NOT_CHECKED


def test_values_that_were_followed_are_ruled_out_and_others_are_not(worlds):
    s = worlds
    key = light(s, "key", exposure=3.0)
    shown(s, key)
    a = cleared(ask_why(s, key.parm(EXPOSURE)))
    assert state(a, "opinion") == state(a, "overwritten") == state(a, "toggle") == facts.RULED_OUT
    cam = s.node("/stage", "camera", "cam", key, primpath="/cam", focalLength=30.0)
    shown(s, cam)
    a = cleared(ask_why(s, cam.parm("focalLength")))
    assert state(a, "opinion") == facts.RULED_OUT and state(a, "toggle") == facts.NOT_CHECKED
    assert "not a light" in of(a, "light").says
