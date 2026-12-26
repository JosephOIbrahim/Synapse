"""Code anywhere in the scene that reads a slider by name, and how deep the answer goes into subnets."""
import random

import pytest

from synapse.dive import facts, reach
from synapse.dive.facts import Budget
from synapse.panel import dive_words
from test_reach import go, names


def knobs(s):
    ctrl = s.geo("knobs")
    s.add_spare(ctrl, "height", 1.0)
    return ctrl


def readers(a):
    return {step.setting for step in a.steps if step.setting}


# -- code in other networks ------------------------------------------------------------------------

@pytest.mark.parametrize("text", ['@P.y += chf("/obj/knobs/height");', '@P.y += ch("../../knobs/height");',
                                  'float h = chf("/obj/./knobs//height"); @P.y += h;'])
def test_a_wrangle_in_another_object_is_found(worlds, text):
    s = worlds
    knobs(s)
    g = s.geo("rock")
    w = s.wrangle(g, "lift", s.node(g, "box", "box1"), snippet=text)
    a = go(s, "/obj/knobs/height")
    assert a.state == facts.PROVEN and names(a) == [w.path()] and readers(a) == {w.path() + "/snippet"}
    assert "Its code reads /obj/knobs/height." in a.steps[0].proof


def test_python_and_expressions_far_away_are_found(worlds):
    s = worlds
    knobs(s)
    g = s.geo("rock")
    s.node(g, "python", "py", python='import hou\nn = hou.node("/obj/knobs")\nh = n.parm("height").eval()')
    s.node(g, "python", "py2", python='h = hou.pwd().parent().parent().parm("knobs/height").eval()')
    s.node(g, "xform", "move").parm("ty").setExpression('ch("../../knobs/height") * 2')
    s.node("/obj", "null", "far").parm("tx").setExpression('ch("../knobs/height")')
    a = go(s, "/obj/knobs/height")
    assert readers(a) == {"/obj/rock/py/python", "/obj/rock/py2/python", "/obj/rock/move/ty", "/obj/far/tx"}
    assert a.state == facts.PROVEN


def test_a_reader_far_away_is_followed_on(worlds):
    s = worlds
    knobs(s)
    s.node("/obj", "null", "mid")
    s.add_spare(s.hou.node("/obj/mid"), "twice", 0.0)
    s.hou.node("/obj/mid").parm("twice").setExpression('ch("../knobs/height") * 2')
    g = s.geo("rock")
    s.wrangle(g, "lift", snippet='@P.y += chf("/obj/mid/twice");')
    assert readers(go(s, "/obj/knobs/height")) == {"/obj/mid/twice", "/obj/rock/lift/snippet"}


def test_another_slider_or_a_comment_is_no_reader(worlds):
    s = worlds
    ctrl = knobs(s)
    s.add_spare(ctrl, "width", 1.0)
    g = s.geo("rock")
    s.add_spare(g, "height", 2.0)
    s.wrangle(g, "a", snippet='// chf("/obj/knobs/height")\n@P.y += chf("/obj/knobs/width");')
    s.wrangle(g, "b", snippet='@P.y += chf("../height");')
    s.wrangle(g, "c", snippet='printf("/obj/knobs/height");')
    a = go(s, "/obj/knobs/height")
    assert not a.steps and a.state == facts.NOT_FOUND and reach.NO_CODE in a.notes


def test_code_for_a_node_is_found_in_other_networks(worlds):
    s = worlds
    g = s.geo("src")
    out = s.display(s.node(g, "box", "OUT"))
    other = s.geo("rock")
    s.wrangle(other, "near", snippet='vector p = point("op:/obj/src/OUT", "P", 0); @P = p;')
    s.node(other, "python", "py", python='g = hou.node("../../src/OUT").geometry()')
    assert {"/obj/rock/near", "/obj/rock/py"} <= set(names(go(s, out)))


# -- what can't be told, or wasn't read ---------------------------------------------------------------

@pytest.mark.parametrize("text", ['string at = "/obj/kn" + "obs/height"; @P.y += chf(at);',
                                  '@P.y += chf(sprintf("/obj/%s/height", s@who));'])
def test_a_path_put_together_is_never_a_plain_nothing(worlds, text):
    s = worlds
    knobs(s)
    s.wrangle(s.geo("rock"), "lift", snippet=text)
    a = go(s, "/obj/knobs/height")
    assert a.state == facts.PARTLY and not a.steps
    assert any(u.path == "/obj/rock/lift/snippet" and "can't be told" in u.why for u in a.unread)
    assert reach.NO_CODE not in a.notes
    assert "in the part that was read" in dive_words.reach(a).headline


def test_python_that_takes_the_node_is_named(worlds):
    s = worlds
    knobs(s)
    s.node(s.geo("rock"), "python", "py", python='for p in hou.node("/obj/knobs").parms():\n    print(p.eval())')
    a = go(s, "/obj/knobs/height")
    assert a.state == facts.PARTLY and any(u.path == "/obj/rock/py/python" for u in a.unread)


def test_a_limit_says_that_code_was_left_unread(scene):
    s = scene
    knobs(s)
    for i in range(12):
        s.wrangle(s.geo(f"g{i:02}"), "w", snippet=f'@P.y += {i} * chf("../amp");')
    s.wrangle(s.geo("last"), "w", snippet='@P.y += chf("/obj/knobs/height");')
    a = go(s, "/obj/knobs/height", budget=Budget(nodes=1))
    assert a.state == facts.PARTLY and not a.steps
    assert any("Code in" in u.why and "was not read" in u.why for u in a.unread)
    assert "in the part that was read" in dive_words.reach(a).headline
    assert go(s, "/obj/knobs/height").state == facts.PROVEN


def test_no_time_at_all_is_not_a_nothing(scene):
    knobs(scene)
    a = go(scene, "/obj/knobs/height", budget=Budget(seconds=0))
    assert a.state == facts.PARTLY and a.unread


def test_what_a_shipped_asset_holds_is_read_when_asked_from_inside(worlds):
    s = worlds

    def inside(node):
        s.add_spare(s.node(node, "null", "dial"), "amount", 1.0)
        s.wrangle(node, "deep", snippet='@P.y += chf("../dial/amount");')
    s.asset(s.geo(), "tool", "tool", inside, library="/opt/hfs/houdini/otls/lib.hda")
    assert readers(go(s, "/obj/geo1/tool/dial/amount")) == {"/obj/geo1/tool/deep/snippet"}


# -- against the truth, on random scenes --------------------------------------------------------------

def _random_scene(s, rng):
    """Sliders on objects and code all over that reads them, with who reads what."""
    objects = [s.geo(f"net{i}") for i in range(rng.randint(2, 4))]
    sliders = []
    for g in objects:
        for name in ("amp", "size"):
            s.add_spare(g, name, 1.0)
            sliders.append((g, name))
    truth = {f"{g.path()}/{name}": set() for g, name in sliders}
    for i in range(rng.randint(6, 12)):
        home = rng.choice(objects)
        if rng.random() < .4:
            home = s.node(home, "subnet", f"sub{i}")
        up = "../" * (len(home.path().split("/")) - 1)      # from a node in ``home`` to /obj
        g, name = rng.choice(sliders)
        path = rng.choice([f"{g.path()}/{name}", f"{up}{g.name()}/{name}"])
        kind = rng.choice(["vex", "python", "expression", "comment", "dead"])
        node = s.node(home, {"python": "python", "expression": "xform"}.get(kind, "attribwrangle"), f"r{i}")
        if kind == "python":
            node.parm("python").set(f'x = hou.pwd().parm("{path}").eval()')
        elif kind == "expression":
            node.parm("tx").setExpression(f'ch("{path}") + {i}')
        else:
            start = "// " if kind == "comment" else "if (@ptnum > 3) " if kind == "dead" else ""
            node.parm("snippet").set(f'{start}@P.y += chf("{path}");')
        if kind != "comment":
            held = {"python": "python", "expression": "tx"}.get(kind, "snippet")
            truth[f"{g.path()}/{name}"].add(f"{node.path()}/{held}")
    return truth


@pytest.mark.parametrize("seed", range(40))
def test_random_scenes_give_every_reader_and_no_other(scene, seed):
    truth = _random_scene(scene, random.Random(seed))
    for slider, wanted in truth.items():
        a = go(scene, slider)
        assert readers(a) == wanted, slider
        assert (a.state == facts.NOT_FOUND) == (not wanted)


# -- a subnet's border is no step -----------------------------------------------------------------------

@pytest.mark.parametrize("deep", [1, 4, 9])
def test_borders_of_subnets_use_up_no_steps(worlds, deep):
    s = worlds
    g = s.geo()
    home = g
    for i in range(deep):
        home = s.display(s.node(home, "subnet", f"in{i}"))
    box = s.display(s.node(home, "box", "box1"))
    last = s.display(s.node(g, "null", "OUT", g.node("in0")))
    a = go(s, box)
    assert last.path() in names(a) and a.state == facts.PROVEN and len(a.steps) == deep + 2       # and the object


@pytest.mark.parametrize("seed", range(15))
def test_six_steps_are_six_wires_however_they_are_nested(scene, seed):
    s, rng, g = scene, random.Random(seed), scene.geo()
    first = at = s.node(g, "box", "box1")
    order, wires = [], 0
    for i in range(10):
        if rng.random() < .5:
            sub = s.node(g, "subnet", f"s{i}", at)
            deep = s.display(s.node(sub, "null", "deep", sub.indirectInputs()[0]))
            order.append((wires + 1, {deep.path(), sub.path()}))
            at = sub
        else:
            at = s.node(g, "null", f"n{i}", at)
            order.append((wires + 1, {at.path()}))
        wires += 1
    a = go(s, first)
    wanted = set().union(*(paths for cost, paths in order if cost <= 6))
    assert set(names(a)) == wanted and a.state == facts.PARTLY


def test_the_nearest_come_first(worlds):
    s = worlds
    g = s.geo()
    box = s.node(g, "box", "box1")
    sub = s.node(g, "subnet", "sub", s.node(g, "null", "one", box))
    s.display(s.node(sub, "null", "deep", sub.indirectInputs()[0]))
    s.node(g, "null", "two", sub)
    got = names(go(s, box))
    assert got[0] == "/obj/geo1/one" and got[-1] == "/obj/geo1/two"


def test_promoted_settings_deep_in_an_asset_are_no_steps(worlds):
    s = worlds
    g = s.geo()
    home = s.node(g, "subnet", "top")
    s.add_spare(home, "heat", 1.0)
    for i in range(8):
        deeper = s.node(home, "subnet", f"in{i}")
        s.add_spare(deeper, "heat", 1.0)
        deeper.parm("heat").setExpression('ch("../heat")')
        home = deeper
    s.wrangle(home, "use", snippet='f@h = chf("../heat");')
    a = go(s, "/obj/geo1/top/heat")
    assert home.path() + "/use/snippet" in readers(a) and a.state == facts.PROVEN
