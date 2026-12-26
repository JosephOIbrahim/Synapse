"""What "why" clears or blames has to be read from the scene: values that are cut away later, a typed value
under a wire, a setting multiplied by 0, an Output node that takes another branch."""
import random

import numpy as np
import pytest

from synapse.dive import facts
from synapse.dive.why_graph import cancelled
from synapse.panel import dive_words
from test_why_data import after, setup
from tracing import ask, maker, refused
from why_help import ask_why, cleared, said_as, state


def of(answer, name):
    return next(c for c in answer.checks if c.name == name)


def expr(s, node, parm, text):
    with s.building():
        node.parm(parm).setExpression(text)


# -- values cut away, still there, replaced after a doubt ----------------------------------------------------


def paint_group(s, g, above, name="chips"):
    """Red on points 0 and 1 only, and a group of the two."""
    def run(geo, _c):
        cd = geo.get("point", "Cd").copy()
        cd[:2] = (1, 0, 0)
        geo.set("point", "Cd", cd, "float")
        geo.set_group("point", name, [0, 1])
    return s.wrangle(g, "paint_chips", above, run=run, snippet="// red on two points")


def chipped(s, negate, grey=.5):
    g = s.geo()
    grey = s.node(g, "color", "grey", s.node(g, "grid", "grid1", rows=3, cols=3), color=(grey, 0, 0))
    red = s.node(g, "color", "red", paint_group(s, g, grey), color=(1, 0, 0), group="chips")
    with s.building():
        red.parm("colorr").set(.9)
    cut = s.node(g, "blast", "cut", red, group="chips", negate=negate, grouptype="points")
    s.display(s.node(g, "null", "OUT", cut))
    s.cook_all()
    return red


def test_elements_that_are_deleted_later_take_the_change_with_them(worlds):
    a = cleared(ask_why(worlds, chipped(worlds, 0).parm("colorr")), "overwritten")
    assert of(a, "overwritten").path == "/obj/geo1/cut" and "is left after" in of(a, "overwritten").says


def test_another_element_with_the_same_value_is_not_the_change(worlds):
    """The rest has the very color the deleted ones got."""
    a = cleared(ask_why(worlds, chipped(worlds, 0, grey=.9).parm("colorr")), "overwritten")
    assert of(a, "overwritten").path == "/obj/geo1/cut"


@pytest.mark.parametrize("negate", [0, 1])
def test_a_color_that_is_new_on_a_group(worlds, negate):
    """Houdini fills the new color in on the others too, and those stay."""
    s, g = worlds, worlds.geo()
    tag = s.wrangle(g, "tag", s.node(g, "grid", "grid1", rows=3, cols=3), run=lambda geo, c: geo.set_group("point", "chips", [0, 1]))
    red = s.node(g, "color", "red", tag, color=(1, 0, 0), group="chips")
    cut = s.node(g, "blast", "cut", red, group="chips", negate=negate, grouptype="points")
    s.display(s.node(g, "null", "OUT", s.node(g, "xform", "place", cut, tx=1.0)))
    s.cook_all()
    a = cleared(ask_why(s, red), *([] if negate else ["overwritten"]))
    assert not negate or "is there at" in said_as(a, "overwritten", facts.RULED_OUT)


def test_code_that_writes_on_some_and_is_cut_away_is_not_called_there(worlds):
    s, g = worlds, worlds.geo()
    def some(geo, _c):
        heat = np.zeros((geo.npoints, 1), np.float32)
        heat[:2] = 1
        geo.set("point", "heat", heat, "float")
        geo.set_group("point", "hot", [0, 1])
    hot = s.wrangle(g, "hot", s.node(g, "grid", "grid1", rows=3, cols=3), run=some, snippet="if(@ptnum < 2) f@heat = 1;")
    cut = s.node(g, "blast", "cut", hot, group="hot", grouptype="points")
    s.display(s.node(g, "null", "OUT", cut))
    s.cook_all()
    assert state(ask_why(s, hot), "overwritten") != facts.RULED_OUT


def test_when_the_others_are_deleted_the_change_is_there(worlds):
    a = cleared(ask_why(worlds, chipped(worlds, 1).parm("colorr")))
    assert "is there at /obj/geo1/OUT" in said_as(a, "overwritten", facts.RULED_OUT)


def test_a_doubt_on_the_way_is_dropped_when_all_of_it_is_replaced_later(worlds):
    s = worlds
    g, _box, tint, out = setup(s)
    mix = s.wrangle(g, "mix", snippet="@Cd *= 0.5;", run=lambda geo, c: geo.set("point", "Cd", geo.get("point", "Cd") * .5, "float"))
    after(s, out, tint, mix, s.node(g, "color", "last", color=(0, 0, 1)))
    a = cleared(ask_why(s, tint), "overwritten")
    assert of(a, "overwritten").path == "/obj/geo1/last"


def test_a_doubt_stays_when_the_change_may_live_on_in_something_else(worlds):
    s = worlds
    g, _box, tint, out = setup(s)
    keep = s.wrangle(g, "keep", snippet="f@heat = @Cd.r;",
                     run=lambda geo, c: geo.set("point", "heat", geo.get("point", "Cd")[:, :1], "float"))
    after(s, out, tint, keep, s.node(g, "color", "last", color=(0, 0, 1)))
    assert state(cleared(ask_why(s, tint)), "overwritten") == facts.NOT_CHECKED


def test_a_color_that_reads_the_change_replaces_nothing(scene):
    s = scene
    g, _box, tint, out = setup(s)
    last = s.node(g, "color", "last")
    after(s, out, tint, last)
    expr(s, last, "colorr", 'point("../tint", 0, "Cd", 0)')
    s.cook_all()
    assert "overwritten" not in {c.name for c in ask_why(s, tint).found}


def test_a_stage_after_geometry_is_not_called_out_of_date(worlds):
    pytest.importorskip("pxr")
    s = worlds
    _g, _box, tint, _out = setup(s)
    s.display(s.node("/stage", "sopimport", "bring", soppath="/obj/geo1/OUT", primpath="/thing"))
    s.cook_all()
    a = ask_why(s, tint, "/stage/bring")
    assert a.state != facts.NEEDS_COOK and "up to date" not in of(a, "overwritten").says


# -- a wire over a typed value ------------------------------------------------------------------------------


@pytest.mark.parametrize("wired", [True, False])
def test_a_shader_setting_with_a_wire_in_it(worlds, wired):
    pytest.importorskip("pxr")
    from test_why_material import assign, look
    from test_why_usd import shown
    s = worlds
    lib, (red,) = look(s, "red")
    tex = s.node(lib, "mtlxconstant", "tex", signature="color3")
    if wired:
        with s.building():
            red.setNamedInput("base_color", tex, 0)
    shown(s, assign(s, "first", lib, "/imp0/mesh_0", "red"))
    a = ask_why(s, red.parm("base_colorr"))
    if not wired:
        assert "driven" not in {c.name for c in a.found}
        return
    c = of(cleared(a, "driven"), "driven")
    assert c.path == red.path() + "/base_colorr" and tex.path() in c.says and tex.path() in c.fix


# -- multiplied by 0 ----------------------------------------------------------------------------------------


def lifted(s, text, use):
    g = s.geo()
    ctrl = s.node(g, "null", "ctrl")
    with s.building():
        s.add_spare(ctrl, "lift", 1.0)
        s.add_spare(ctrl, "use", use)
        s.add_spare(ctrl, "more", 2.0)
    move = s.node(g, "xform", "move", s.node(g, "box", "box1"))
    expr(s, move, "ty", text)
    s.display(s.node(g, "null", "OUT", move))
    s.cook_all()
    return ctrl, move


TIMES = 'ch("../ctrl/lift") * ch("../ctrl/use")'
PICK = 'if(ch("../ctrl/use") == 1, ch("../ctrl/lift"), 0)'


@pytest.mark.parametrize("text", [TIMES, PICK, 'if(ch("../ctrl/use"), ch("../ctrl/lift") * 2, ch("../ctrl/more"))'])
def test_a_setting_that_another_one_switches_off(worlds, text):
    ctrl, _move = lifted(worlds, text, 0)
    c = of(cleared(ask_why(worlds, ctrl.parm("lift")), "cancelled"), "cancelled")
    assert c.path == "/obj/geo1/ctrl/use" and "/obj/geo1/ctrl/use" in c.fix


@pytest.mark.parametrize("text", [TIMES, PICK])
def test_the_same_setting_while_it_counts(worlds, text):
    ctrl, _move = lifted(worlds, text, 1)
    cleared(ask_why(worlds, ctrl.parm("lift")))
    ctrl, _move = lifted(worlds, text, 0)
    cleared(ask_why(worlds, ctrl.parm("use")))


def test_random_expressions_only_what_has_no_say_is_called_so(scene):
    """The stand-in works each expression out before and after the setting is changed."""
    pick, hits = random.Random(5), 0
    reads = ['ch("../ctrl/lift")', 'ch("../ctrl/use")', 'ch("../ctrl/more")', "2", "0"]
    ctrl, move = lifted(scene, TIMES, 0)
    for _ in range(400):
        def term(deep=0):
            if deep > 2 or pick.random() < .5:
                return pick.choice(reads)
            a, b = term(deep + 1), term(deep + 1)
            return pick.choice([f"{a} * {b}", f"({a} + {b})", f"{a} - {b}", f"({a}) * {b}"])
        text = pick.choice([term(), f"if({pick.choice(reads[:3])}{pick.choice(['', ' == 1', ' > 0', ' != 0'])}, {term()}, {term()})"])
        with scene.building():
            move.parm("ty").setExpression(text)
            for name in ("lift", "use", "more"):
                ctrl.parm(name).set(pick.choice([0, 0, 1, 2]))
        if cancelled(move.parm("ty"), ctrl.parm("lift")) is None:
            continue
        hits += 1
        seen = set()
        for value in (0, 1, 3, -2.5):
            with scene.building():
                ctrl.parm("lift").set(value)
            seen.add(move.parm("ty").eval())
        assert len(seen) == 1, text
    assert hits > 25


# -- where a branch stops inside a subnet ----------------------------------------------------------------------


def test_the_output_node_that_takes_another_branch_is_named(worlds):
    s, g = worlds, worlds.geo("panel")
    box = s.node(g, "subnet", "fasteners", s.node(g, "box", "plate"))
    shell = s.node(box, "color", "plate_tint", box.indirectInputs()[0])
    rivet = s.node(box, "color", "rivet_tint", s.node(box, "box", "rivet"))
    s.node(box, "merge", "combine", shell, rivet)
    s.node(box, "output", "output0", shell)
    s.display(s.node(g, "null", "OUT", box))
    s.cook_all()
    c = of(cleared(ask_why(s, rivet), "upstream"), "upstream")
    assert c.path == "/obj/panel/fasteners/output0" and "plate_tint" in c.says
    assert c.fix.startswith("Wire /obj/panel/fasteners/combine into /obj/panel/fasteners/output0")
    view = dive_words.why_view(ask_why(s, rivet)) if hasattr(dive_words, "why_view") else None
    assert view is None or view.stop is None or "output0" in view.rows[view.stop].path


# -- trace: an attribute of one name on other elements ------------------------------------------------------------


@pytest.mark.parametrize("code, sure", [("f@size = 0.5 + 0.1 * @primnum;", True), ('f@size = point(0, "size", 0);', False)])
def test_a_wrangle_that_writes_its_own(worlds, code, sure):
    s, g = worlds, worlds.geo()
    base = s.wrangle(g, "base", s.node(g, "box", "box1"), run=lambda geo, c: geo.set("point", "size", 2.0, "float"))
    own = s.wrangle(g, "own", base, snippet=code, run=lambda geo, c: geo.set("prim", "size", .5, "float"), **{"class": "primitive"})
    s.display(s.node(g, "null", "OUT", own))
    s.cook_all()
    a = ask(s, s.hou.node("/obj/geo1/OUT"), "primitive size")
    assert maker(a) == "/obj/geo1/own" if sure else refused(a)
