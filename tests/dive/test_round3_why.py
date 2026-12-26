"""Real stops that were left unproven, and stops that must not be claimed."""
import pytest

from synapse.dive import facts, walk
from synapse.dive.why_data import leaves_alone
from test_attack_sop import grid
from why_help import ask_why, cleared, names, state


@pytest.fixture
def net(worlds):
    s = worlds
    g = s.geo()
    return s, g, s.node(g, "color", "tint", grid(s, g), color=(1, 0, 0))


def shown(s, g, last):
    out = s.display(s.node(g, "null", "OUT", last))
    s.cook_all()
    return out


def final(s, g, up, name="final", **more):
    return s.node(g, "color", name, up, color=(0, 0, 1), **more)


def gone(s, tint, last="final"):
    a = cleared(ask_why(s, tint), "overwritten")
    assert a.found[0].path == f"/obj/geo1/{last}" and a.state == facts.PROVEN
    return a


@pytest.mark.parametrize("kind, values", [("xform", {"t": (0, 1, 0)}), ("wrangle", "f@mask = @P.y;"),
                                          ("attribcreate", {"name1": "heat"})])
def test_other_attributes_change_on_the_way(net, kind, values):
    s, g, tint = net
    if kind == "wrangle":
        mid = s.wrangle(g, "mid", tint, snippet=values, run=lambda geo, _c: geo.set("point", "mask", 1.0, "float"))
    else:
        mid = s.node(g, kind, "mid", tint, **values)
    shown(s, g, final(s, g, mid))
    gone(s, tint)


@pytest.mark.parametrize("code", [
    "f@mask = @Cd.r;", 'f@mask = point(0, "Cd", 0);', 'f@mask = point(0, chs("which"), 0);', 'string a = "C"; f@mask = '
    'point(0, a + "d", 0);', 'f@mask = vector(point(0, sprintf("%s", "C"), 0));', '#include "look.h"',
    'f@mask = point(0, point(0, "which", 0), 0);', 'f@mask = point(0, "C" "d", 0);', 'f@mask = point(0, s@which, 0);',
    'f@mask = point(0, "\\x43d", 0);'])
def test_a_wrangle_that_may_use_it_is_not_passed_over(net, code):
    s, g, tint = net
    mid = s.wrangle(g, "mid", tint, snippet=code,
                    run=lambda geo, _c: geo.set("point", "mask", geo.get("point", "Cd")[:, 0], "float"))
    shown(s, g, final(s, g, mid))
    assert state(cleared(ask_why(s, tint)), "overwritten") == facts.NOT_CHECKED


def test_a_group_made_from_the_color_uses_it(net):
    s, g, tint = net
    mid = s.node(g, "xform", "mid", tint, t=(0, 1, 0), group="@Cd.r>0.5")
    assert not leaves_alone(mid, "Cd", walk.Meter()) and not leaves_alone(mid, "P", walk.Meter())
    mid2 = s.node(g, "xform", "mid2", tint, t=(0, 1, 0))
    assert leaves_alone(mid2, "Cd", walk.Meter())
    with s.building():
        mid2.parm("tx").setExpression("$CR")
    assert not leaves_alone(mid2, "Cd", walk.Meter())


def test_a_merge_on_the_way(net):
    s, g, tint = net
    join = s.node(g, "merge", "join", tint, s.node(g, "box", "ball"))
    shown(s, g, final(s, g, join))
    gone(s, tint)


def test_a_merge_and_no_replacement(net):
    s, g, tint = net
    join = s.node(g, "merge", "join", tint, s.node(g, "box", "ball"))
    shown(s, g, final(s, g, join, group="0-3"))
    cleared(ask_why(s, tint))


def test_two_ways_that_both_replace_it(net):
    s, g, tint = net
    join = s.node(g, "merge", "join", final(s, g, tint, "one"), final(s, g, tint, "two"))
    shown(s, g, join)
    a = cleared(ask_why(s, tint), "overwritten")
    assert {c.path for c in a.found} == {"/obj/geo1/one", "/obj/geo1/two"}
    s.set(s.hou.node("/obj/geo1/two"), group="0-3")
    s.cook_all()
    cleared(ask_why(s, tint))


@pytest.mark.parametrize("code, replaces", [
    ("v@Cd = {0, 0, 1};", True), ("@Cd = 0.5; f@a = 1;", True), ("v@Cd = v@Cd * 0.5;", False), ("v@Cd *= 0.5;", False),
    ("if (@ptnum > 3) v@Cd = {0, 0, 1};", False), ("v@Cd.r = 1;", False), ("@Cd == 1;", False),
    ("v@Cd = {0, 0, 1}; // once more than the old Cd", True)])
def test_a_wrangle_that_sets_it_anew(net, code, replaces):
    s, g, tint = net
    mid = s.wrangle(g, "mid", tint, snippet=code, run=lambda geo, _c: geo.set("point", "Cd", (0, 0, 1), "float"))
    shown(s, g, mid)
    if replaces:
        gone(s, tint, "mid")
    else:
        assert state(cleared(ask_why(s, tint)), "overwritten") == facts.NOT_CHECKED


def test_a_bypassed_replacement_replaces_nothing(net):
    s, g, tint = net
    late = final(s, g, s.node(g, "merge", "join", tint, s.node(g, "box", "ball")))
    with s.building():
        late.bypass(True)
    shown(s, g, late)
    a = ask_why(s, tint)
    assert "overwritten" not in names(a)


# -- versions behind a switch ----------------------------------------------------------------------


@pytest.fixture
def versions(net):
    s, g, tint = net
    other = s.node(g, "color", "blue", grid(s, g, "grid2"), color=(0, 0, 1))
    return s, g, tint, other


def test_a_switch_whose_choice_is_only_seen_in_the_data(versions):
    s, g, tint, other = versions
    pick = s.node(g, "switchif", "pick", tint, other)
    s.set_python(pick, lambda _geo, _c: 1)
    shown(s, g, pick)
    a = cleared(ask_why(s, tint), "switch")
    assert "first input" in a.found[0].says
    cleared(ask_why(s, other))


def test_a_switch_with_two_equal_versions_is_not_told_from_the_data(net):
    s, g, tint = net
    same = s.node(g, "color", "same", grid(s, g, "grid2"), color=(1, 0, 0))
    pick = s.node(g, "switchif", "pick", tint, same)
    s.set_python(pick, lambda _geo, _c: 1)
    shown(s, g, pick)
    assert "switch" not in names(ask_why(s, tint)) and "switch" not in names(ask_why(s, same))


def test_a_version_that_an_expression_picks(versions):
    s, g, tint, other = versions
    ctrl = s.node(g, "box", "ctrl", scale=1.0)
    pick = s.node(g, "switch", "pick", tint, other)
    with s.building():
        pick.parm("input").setExpression('ch("../ctrl/scale")')
    shown(s, g, s.node(g, "xform", "move", pick, t=(1, 0, 0)))
    a = cleared(ask_why(s, tint), "switch")
    assert a.found[0].fix.startswith("Set Uniform Scale on /obj/geo1/ctrl to 0 to see")


def test_the_words_of_a_switch(versions):
    s, g, tint, other = versions
    shown(s, g, s.node(g, "switch", "pick", tint, other, input=1))
    c = cleared(ask_why(s, tint), "switch").found[0]
    assert c.says == "/obj/geo1/pick shows its second input. This comes in on its first input."
    assert c.fix == "Set Select Input on /obj/geo1/pick to 0 to see this branch. 0 picks the first input."
    assert "0 is the first input" in c.proof and "/obj/geo1/pick/input" in c.proof


def test_a_comment_in_an_expression_is_no_way(net):
    """"tint" is not wired to anything. That a Python expression mentions it in a comment changes nothing."""
    s, g, tint = net
    end = s.node(g, "xform", "move", grid(s, g, "grid2"))
    with s.building():
        end.parm("tx").setExpression("# was hou.ch('../tint/colorr')\nreturn 2", s.hou.exprLanguage.Python)
    shown(s, g, end)
    assert "upstream" in names(ask_why(s, tint))


@pytest.mark.parametrize("fallback", [0, 1])
def test_a_stash_stops_what_comes_in(net, fallback):
    s, g, tint = net
    keep = s.node(g, "stash", "keep", tint, useinputwhenempty=fallback)
    s.set_python(keep, lambda geo, _c: geo.set("point", "Cd", (0, 1, 0), "float"))
    shown(s, g, keep)
    a = ask_why(s, tint)
    assert ("frozen" in names(a)) == (not fallback)
    assert (a.state == facts.PROVEN) == (not fallback)
