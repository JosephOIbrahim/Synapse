"""Where a branch ends, and switches and entries that decide on the way."""
import pytest

from synapse.dive import facts, walk
from why_help import ask_why, cleared, state

NOT_READ = "0 if hou.pwd().name() else 1"       # always 0, and nothing but a cook tells


def of(answer, name):
    return next(c for c in answer.checks if c.name == name)


# -- the branch goes on out of a subnet ------------------------------------------------------------------


def nest(s, g, name, above, outputs):
    """A color two subnets down, with Output nodes at both levels or display flags."""
    outer = s.node(g, "subnet", name, above)
    inner = s.node(outer, "subnet", "part", outer.indirectInputs()[0])
    tone = s.node(inner, "color", "tone", inner.indirectInputs()[0], color=(.2, .2, .2))
    if outputs:
        s.node(inner, "output", "result", tone)
        s.node(outer, "output", "result", inner)
    else:
        s.display(tone)
        s.display(inner)
    return outer, tone


@pytest.mark.parametrize("outputs", [True, False])
def test_a_branch_is_followed_out_of_its_subnets(worlds, outputs):
    s, g = worlds, worlds.geo("yard")
    box = s.node(g, "box", "box1")
    east, tone = nest(s, g, "east", box, outputs)
    west, _tone = nest(s, g, "west", box, outputs)
    s.node(g, "null", "SPARE", east)
    s.display(s.node(g, "null", "OUT", west))
    s.cook_all()
    a = cleared(ask_why(s, tone.parm("colorr")), "flag", "upstream")
    assert "end at /obj/yard/SPARE." in of(a, "upstream").says
    assert of(a, "upstream").fix == "Connect /obj/yard/SPARE to the branch of /obj/yard/OUT."
    assert of(a, "flag").fix == "Put the display flag on /obj/yard/SPARE to see it."


def test_a_branch_that_really_ends_inside(worlds):
    s, g = worlds, worlds.geo("yard")
    sub = s.node(g, "subnet", "sub", s.node(g, "box", "box1"))
    tone = s.node(sub, "color", "tone", sub.indirectInputs()[0], color=(.2, .2, .2))
    s.node(sub, "null", "loose", tone)
    s.node(sub, "output", "result", sub.indirectInputs()[0])
    s.display(s.node(g, "null", "OUT", sub))
    s.cook_all()
    assert "end at /obj/yard/sub/loose." in of(cleared(ask_why(s, tone), "upstream"), "upstream").says


def test_every_end_is_named_and_who_takes_it_from_there(worlds):
    s, g = worlds, worlds.geo("yard")
    box = s.node(g, "box", "box1")
    tone = s.node(g, "color", "tone", box, color=(.2, .2, .2))
    for name in ("A", "B"):
        s.node(g, "null", name, tone)
    s.display(s.node(g, "null", "OUT", box))
    s.node(s.geo("copy"), "object_merge", "take", objpath1="/obj/yard/B")
    s.cook_all()
    a = cleared(ask_why(s, tone), "flag", "upstream")
    assert "end at /obj/yard/A and /obj/yard/B. /obj/copy/take takes it from /obj/yard/B by name" in of(a, "upstream").says


# -- a switch inside that an expression drives ------------------------------------------------------------


def swing(s, expression, language=None):
    s.set_frame(8)
    g = s.geo("gate")

    def inside(node):
        first = node.indirectInputs()[0]
        hinge = s.node(node, "xform", "hinge", first)
        hinge.parm("rx").setExpression('ch("../turn")')
        pick = s.node(node, "switch", "choose", first, hinge)
        pick.parm("input").setExpression(expression, *([language] if language else []))
        s.display(pick)
    node = s.asset(g, "swing", "demo::swing", inside, s.node(g, "box", "slab"), spare={"turn": 30.0})
    s.display(s.node(g, "null", "OUT", node))
    s.cook_all()
    return node


@pytest.mark.parametrize("expression", ["$F > 20", "0"])
def test_a_switch_that_reads_only_the_frame_is_read(worlds, expression):
    node = swing(worlds, expression)
    a = cleared(ask_why(worlds, node.parm("turn")), "switch")
    assert "first input" in a.found[0].says and a.found[0].path == "/obj/gate/swing/choose"


def test_a_switch_that_was_not_read_leaves_nothing_proven(worlds, monkeypatch):
    node = swing(worlds, NOT_READ, worlds.hou.exprLanguage.Python)
    real = walk.cooked
    monkeypatch.setattr(walk, "cooked", lambda n: n.name() != "choose" and real(n))
    for asked in (node, node.parm("turn")):
        a = cleared(ask_why(worlds, asked))
        c = of(a, "no_effect")
        assert c.state == facts.NOT_CHECKED and "/obj/gate/swing/choose" in c.says and c.fix == "Look at /obj/gate/swing/choose."


def test_an_asset_that_changes_nothing_names_what_shuts_it_off(worlds):
    a = cleared(ask_why(worlds, swing(worlds, "$F > 20")), "no_effect")
    assert "/obj/gate/swing/choose shows its first input on frame 8" in a.found[0].fix


@pytest.mark.parametrize("text, alone", [
    ("$F > 20", True), ("if($FF >= 20.5, 1, 0)", True), ("fit($FF, 1, 24, 0, 1) * 1e-3", True), ("bezier()", True), ("$F % 2 == 0 && $T < 3", True),
    ('ch("../knob/colorr") > 0.5', True), ('ch("../knob/colorg")', False), ('ch("../gone/x")', False),
    ("$NPT > 4", False), ('npoints("../box1") > 4', False), ("$MINE", False), ('strcmp("a", "b")', False), ("", False)])
def test_which_expressions_need_nothing_but_the_frame(scene, text, alone):
    g = scene.geo()
    knob = scene.node(g, "color", "knob")
    pick = scene.node(g, "switch", "pick")
    with scene.building():
        knob.parm("colorg").setExpression('npoints("../box1")')
        pick.parm("input").setExpression(text)
    assert walk.works_alone(pick.parm("input")) is alone
    assert walk.works_alone(pick.parm("input"), follow=False) is (alone and "ch(" not in text)


# -- entries that are off, on other nodes than a merge ----------------------------------------------------


def test_a_setting_in_an_entry_that_is_off(worlds):
    s, g = worlds, worlds.geo()
    ctrl = s.node(g, "null", "ctrl")
    s.add_spare(ctrl, "which", "a")
    take = s.node(g, "object_merge", "take", objpath1="../box1", group1='`chs("../ctrl/which")`')
    s.node(g, "box", "box1")
    s.display(take)
    s.cook_all()
    assert state(cleared(ask_why(s, ctrl.parm("which"))), "merge_off") == facts.RULED_OUT
    s.set(take, enable1=0)
    s.cook_all()
    cleared(ask_why(s, ctrl.parm("which")), "merge_off")
