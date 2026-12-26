"""A reason is only named when it is true of the scene, and only ruled out when it was looked at."""
import random

import numpy as np
import pytest
from synapse.dive import facts
from synapse.dive import why as W
from synapse.panel import dive_words
from test_attack_sop import paint
from why_help import ask_why, cleared, names, state


def of(answer, name):
    return next(c for c in answer.checks if c.name == name)


def tool(s, g, above, read, name="tool", kind="subnet"):
    """A subnet with a slider ``heat``. ``read``: "yes", "no", or "aside" when what reads it dangles."""
    def inside(node):
        first = s.node(node, "xform", "move", node.indirectInputs()[0])
        paint = s.node(node, "color", "paint", first, color=(.2, .2, .2))
        if read != "no":
            paint.parm("colorr").setExpression('ch("../heat")')
        s.display(first if read == "aside" else paint)
    if kind == "asset":
        return s.asset(g, name, "tool", inside, above, spare={"heat": .5})
    node = s.node(g, "subnet", name, above)
    s.add_spare(node, "heat", .5)
    inside(node)
    return node


# -- the setting isn't read, and the node is there all the same ------------------------------------------

@pytest.mark.parametrize("kind", ["subnet", "asset"])
def test_the_flag_is_not_blamed_for_a_slider_nothing_reads(worlds, kind):
    s, g = worlds, worlds.geo()
    node = tool(s, g, s.node(g, "box", "box1"), "no", kind=kind)
    s.display(s.node(g, "null", "OUT", node))
    s.cook_all()
    a = cleared(ask_why(s, node.parm("heat")), "upstream")
    assert "Nothing inside /obj/geo1/tool that makes the result reads" in of(a, "upstream").says
    assert state(a, "flag") == facts.RULED_OUT and "is on the way" in of(a, "flag").says


def test_what_reads_the_slider_beside_the_way_is_named(worlds):
    s, g = worlds, worlds.geo()
    node = tool(s, g, s.node(g, "box", "box1"), "aside")
    s.display(s.node(g, "null", "OUT", node))
    s.cook_all()
    a = cleared(ask_why(s, node.parm("heat")), "upstream")
    assert "/obj/geo1/tool/paint reads it, but isn't on the way" in of(a, "upstream").says
    assert "/obj/geo1/tool/paint" in of(a, "upstream").fix


def test_a_subnet_in_a_subnet_above_the_output(worlds):
    s, g = worlds, worlds.geo()
    outer = s.node(g, "subnet", "outer", s.node(g, "box", "box1"))
    node = tool(s, outer, outer.indirectInputs()[0], "no")
    s.display(node)
    s.display(s.node(g, "null", "OUT", outer))
    s.cook_all()
    cleared(ask_why(s, node.parm("heat")), "upstream")


# -- the flag is what separates them ------------------------------------------------------------------

def test_the_flag_on_another_branch_is_named_and_moving_it_helps(worlds):
    s, g = worlds, worlds.geo()
    box = s.node(g, "box", "box1")
    node = tool(s, g, box, "yes")
    s.node(g, "null", "END", node)
    s.display(s.node(g, "null", "OUT", box))
    s.cook_all()
    a = cleared(ask_why(s, node.parm("heat")), "flag", "upstream")
    assert of(a, "flag").fix == "Put the display flag on /obj/geo1/END to see it."


def test_moving_the_flag_is_no_help_for_a_slider_nothing_reads(worlds):
    s, g = worlds, worlds.geo()
    box = s.node(g, "box", "box1")
    node = tool(s, g, box, "no")
    s.display(s.node(g, "null", "OUT", box))
    s.cook_all()
    a = cleared(ask_why(s, node.parm("heat")), "upstream")
    assert "reads the setting either" in of(a, "upstream").says and "alone would not" in of(a, "flag").says


def test_moving_the_flag_is_not_all_when_something_else_stops_it(worlds):
    s, g = worlds, worlds.geo()
    box = s.node(g, "box", "box1")
    tint = s.node(g, "color", "tint", box, colorr=1.0)
    stop = s.node(g, "null", "stop", tint)
    s.display(s.node(g, "null", "OUT", box))
    s.cook_all()
    with s.building():
        stop.setHardLocked(True)
    a = ask_why(s, tint)
    assert "flag" in names(a) and "alone isn't enough" in of(a, "flag").fix and stop.path() in of(a, "flag").fix


def test_a_flag_inside_a_subnet_is_seen(worlds):
    s, g = worlds, worlds.geo()
    sub = s.node(g, "subnet", "sub", s.node(g, "box", "box1"))
    first = sub.indirectInputs()[0]
    tint = s.node(sub, "color", "tint", first, colorr=1.0)
    s.display(s.node(sub, "null", "shown", first))
    s.display(s.node(g, "null", "OUT", sub))
    s.cook_all()
    a = cleared(ask_why(s, tint), "flag", "upstream")
    assert of(a, "flag").path == "/obj/geo1/sub/shown" and tint.path() in of(a, "flag").fix


def test_a_lock_on_a_setting_beside_the_way_is_told_too(worlds):
    s, g = worlds, worlds.geo()
    box = s.node(g, "box", "box1")
    tint = s.node(g, "color", "tint", box, colorr=1.0)
    s.display(s.node(g, "null", "OUT", box))
    with s.building():
        tint.parm("colorr").lock(True)
    s.cook_all()
    assert {"locked", "flag", "upstream"} <= names(ask_why(s, tint.parm("colorr")))


def _colors(node):
    return node.geometry().pointFloatAttribValues("Cd") if node.geometry().findPointAttrib("Cd") else ()


@pytest.mark.parametrize("seed", range(60))
def test_random_layouts_against_what_really_changes(scene, seed):
    """Move the slider and look: a promise to "see it" must come true, a named flag must be elsewhere."""
    s, rng, g = scene, random.Random(seed), scene.geo()
    last = s.node(g, "box", "box1")
    tools = []
    for i in range(rng.randint(2, 4)):
        above = rng.choice([last, g.node("box1")])
        last = tool(s, g, above, rng.choice(["yes", "no", "aside"]), f"tool{i}")
        tools.append(last)
    ends = [s.node(g, "null", f"end{i}", node) for i, node in enumerate(tools) if rng.random() < .6]
    out = s.display(rng.choice(tools + ends))
    s.cook_all()
    node = rng.choice(tools)
    a = ask_why(s, node.parm("heat"))
    before = {n.path(): _colors(n) for n in tools + ends}
    s.set(node, heat=.9)
    s.cook_all()
    moved = {n.path() for n in tools + ends if _colors(n) != before[n.path()]}
    above, todo = set(), [out]
    while todo:
        here = todo.pop()
        above.add(here.path())
        todo += [n for n in here.inputs() if n is not None]
    if "flag" in names(a):
        assert node.path() not in above
        fix = of(a, "flag").fix
        if fix.endswith("to see it."):
            assert fix.split(" on ")[1].split(" to ")[0] in moved
    if out.path() in moved:
        assert not {"flag", "upstream"} & names(a)
    if node.path() in above and "upstream" in names(a):
        assert out.path() not in moved
    if node.path() not in above and node.path() in moved:
        assert "flag" in names(a)


# -- ruled out means looked at -----------------------------------------------------------------------------

def test_nothing_is_ruled_out_along_a_way_that_was_not_found(worlds):
    s, g = worlds, worlds.geo()
    box = s.node(g, "box", "box1")
    tint = s.node(g, "color", "tint", box, colorr=1.0)
    s.display(s.node(g, "null", "OUT", box))
    s.cook_all()
    a = ask_why(s, tint.parm("colorr"))
    for name in ("bypass", "frozen", "switch", "merge_off", "unused_input", "disk", "no_effect", "overwritten"):
        assert state(a, name) == facts.NOT_CHECKED, name


def test_a_greyed_out_slider_on_a_subnet_is_not_called_free(worlds, monkeypatch):
    s, g = worlds, worlds.geo()
    node = tool(s, g, s.node(g, "box", "box1"), "yes")
    s.display(node)
    s.cook_all()
    assert state(ask_why(s, node.parm("heat")), "disabled") == facts.RULED_OUT
    real = type(node.parm("heat")).isDisabled
    monkeypatch.setattr(type(node.parm("heat")), "isDisabled",
                        lambda p: p.path() == "/obj/geo1/tool/heat" or real(p))
    a = ask_why(s, node.parm("heat"))
    assert state(a, "disabled") == facts.NOT_CHECKED and "greyed out" in of(a, "disabled").says


def test_a_node_whose_settings_others_read_is_not_cleared_by_its_own_geometry(worlds):
    s, g = worlds, worlds.geo()
    ctrl = s.node(g, "null", "ctrl")
    s.add_spare(ctrl, "heat", .5)
    paint = s.node(g, "color", "paint", s.node(g, "box", "box1"))
    paint.parm("colorr").setExpression('ch("../ctrl/heat")')
    s.display(paint)
    s.cook_all()
    a = ask_why(s, ctrl.parm("heat"))
    assert state(a, "no_effect") == state(a, "overwritten") == state(a, "pattern") == facts.NOT_CHECKED


# -- the note agrees with the rows ---------------------------------------------------------------------------

def agrees(a):
    """Never "nothing stops it" beside a row that points somewhere."""
    said = [n for n in a.notes if n.startswith(W.MAY_BE)]
    assert said and not any(n.startswith("Nothing that was looked at") for n in a.notes)
    view = dive_words.why(a)
    assert not view.headline.startswith("None of the reasons") and "proven" in view.more
    return said[0]


def test_a_group_that_matches_nothing_is_pointed_at(worlds):
    s, g = worlds, worlds.geo()
    node = s.wrangle(g, "w", s.node(g, "box", "box1"), snippet="@Cd = 1;", run=paint("Cd"), group="nope")
    s.set(node, **{"class": "detail"})
    s.display(node)
    s.cook_all()
    a = cleared(ask_why(s, node))
    assert "matches nothing" in agrees(a)


def test_a_clear_answer_still_says_that_nothing_was_found(worlds):
    s, g = worlds, worlds.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    s.display(tint)
    s.cook_all()
    a = cleared(ask_why(s, tint))
    assert any(n.startswith("Nothing that was looked at stops") for n in a.notes)
    assert not any(n.startswith(W.MAY_BE) for n in a.notes)


# -- a second thing in the way, and what a group does --------------------------------------------------

def test_a_bypassed_color_whose_result_is_deleted_later_names_both(worlds):
    s, g = worlds, worlds.geo()
    moss = s.node(g, "color", "moss", s.node(g, "box", "box1"), color=(0, 1, 0))
    moss.bypass(True)
    clean = s.node(g, "attribdelete", "clean", moss, ptdel="Cd")
    s.display(s.node(g, "null", "OUT", clean))
    s.cook_all()
    a = ask_why(s, moss)
    assert {"/obj/geo1/moss", "/obj/geo1/clean"} <= {c.path for c in a.found}, [(c.name, c.says) for c in a.found]
    assert "/obj/geo1/clean" in a.found[0].fix and "deletes Cd" in a.found[0].fix


@pytest.mark.parametrize("change", ["on", "other", "bypassed"])
def test_a_later_delete_is_not_named_when_it_would_not_stop_the_color(worlds, change):
    s, g = worlds, worlds.geo()
    moss = s.node(g, "color", "moss", s.node(g, "box", "box1"), color=(0, 1, 0))
    moss.bypass(change != "on")
    clean = s.node(g, "attribdelete", "clean", moss, ptdel="uv" if change in ("other", "on") else "Cd")
    clean.bypass(change == "bypassed")
    s.display(s.node(g, "null", "OUT", clean))
    s.cook_all()
    assert "/obj/geo1/clean" not in {c.path for c in ask_why(s, moss).found}


def test_an_empty_group_is_said_to_be_there_and_empty(worlds):
    s, g = worlds, worlds.geo()
    tops = s.node(g, "groupcreate", "tops_grp", s.node(g, "box", "box1"), groupname="tops", groupbase=1, basegroup="cap_*")
    cap = s.node(g, "color", "cap", tops, group="tops", color=(1, 0, 0))
    s.display(s.node(g, "null", "OUT", cap))
    s.cook_all()
    one = of(ask_why(s, cap), "pattern")
    if one.state == facts.FOUND:
        assert "nothing is in it" in one.proof and "/obj/geo1/tops_grp" in one.fix, (one.proof, one.fix)
    else:
        pytest.fail("%s %s" % (one.state, one.says))


def test_a_group_made_later_does_not_rebuild_the_geometry(worlds):
    s, g = worlds, worlds.geo()
    board = s.node(g, "color", "board", s.node(g, "box", "box1"), color=(1, 0, 0))
    pole = s.node(g, "groupcreate", "pole_grp", board, groupname="pole")
    s.display(s.node(g, "null", "OUT", pole))
    s.cook_all()
    a = ask_why(s, board)
    assert not any("rebuilds" in c.says for c in a.checks), [c.says for c in a.checks]
    assert not a.found


def test_a_display_flag_inside_a_subnet_is_not_ruled_out(worlds):
    s, g = worlds, worlds.geo()
    paint = s.node(g, "color", "paint", s.node(g, "box", "box1"), color=(1, 0, 0))
    trim = s.node(g, "subnet", "trim", paint)
    s.display(s.node(trim, "box", "spare"))
    s.display(s.node(g, "null", "OUT", trim))
    s.cook_all()
    a = ask_why(s, paint)
    one = of(a, "flag")
    assert one.state == facts.NOT_CHECKED and "/obj/geo1/trim" in one.says, (one.state, one.says)


def test_a_hidden_object_that_another_reads_is_left_open(worlds):
    s, g = worlds, worlds.geo()
    paint = s.node(g, "color", "paint", s.node(g, "box", "box1"), color=(1, 0, 0))
    s.display(s.node(g, "null", "OUT", paint))
    with s.building():
        g.setDisplayFlag(False)
    other = s.geo("dress")
    s.display(s.node(other, "object_merge", "bring_in", objpath1="/obj/geo1/OUT"))
    s.cook_all()
    a = ask_why(s, paint)
    one = of(a, "object_off")
    assert not a.found and "wasn't followed" in one.says and "may show it" not in one.says, one.says
    rows = dive_words.story("why", a).rows
    assert rows[-1].did == "Looked at up to here", rows


def test_a_group_that_a_later_node_emptied_is_not_blamed_on_its_maker(worlds):
    s, g = worlds, worlds.geo()
    tops = s.node(g, "groupcreate", "tops_grp", s.node(g, "box", "box1"), groupname="tops")

    def run(geo, _cook):
        for held in geo.groups.values():
            if "tops" in held:
                held["tops"] = (held["tops"][0] & False, held["tops"][1] + 1)
    empty = s.node(g, "attribwrangle", "emptied", tops, snippet='setprimgroup(0, "tops", @primnum, 0);')
    s.set_python(empty, run)
    cap = s.node(g, "color", "cap", empty, group="tops", color=(1, 0, 0))
    s.display(s.node(g, "null", "OUT", cap))
    s.cook_all()
    one = of(ask_why(s, cap), "pattern")
    assert "tops_grp" not in one.fix, one


@pytest.mark.parametrize("text", ['bbox(opinputpath("..", 1), D_XSIZE)', 'npoints(opinputpath("..",1))'])
def test_an_input_that_an_expression_looks_up_is_not_called_unused(worlds, text):
    s, g = worlds, worlds.geo()
    extra = s.node(g, "box", "extra")
    sub = s.node(g, "subnet", "sub", s.node(g, "box", "box1"), extra)
    with s.building():
        move = sub.createNode("xform", "move")
        move.setInput(0, sub.indirectInputs()[0])
        move.parm("tx").setExpression(text, None)
    s.display(move)
    s.display(s.node(g, "null", "OUT", sub))
    a = ask_why(s, extra)
    assert not [c for c in a.found if c.name == "unused_input"], [(c.name, c.says) for c in a.found]


def test_a_later_color_on_the_same_group_is_not_passed_over(worlds):
    s, g = worlds, worlds.geo()

    def run(geo, _cook):
        rows = np.zeros((geo.count("point"), 3))
        rows[5] = (1, 0, 0)                     # the same red stands somewhere else already
        geo.set("point", "Cd", rows, "float")
        geo.set_group("point", "chips", [0, 1])
    base = s.wrangle(g, "base", s.node(g, "grid", "grid1", rows=3, cols=3), run=run, snippet="// marks the chips")
    red = s.node(g, "color", "red", base, group="chips", grouptype="points", color=(1, 0, 0))
    blue = s.node(g, "color", "blue", red, group="chips", grouptype="points", color=(0, 0, 1))
    s.display(s.node(g, "null", "OUT", blue))
    s.cook_all()
    a = ask_why(s, red.parm("colorr"))
    assert not any(c.state == facts.RULED_OUT and "is there at" in c.says for c in a.checks), [c.says for c in a.checks]


def test_an_uncooked_lop_is_not_asked_what_it_greys_out():
    from types import SimpleNamespace as N
    from synapse.dive import walk
    asked = []
    node = N(path=lambda: "/stage/a", needsToCook=lambda *a: True, cookCount=lambda: 0, parms=lambda: (), updateParmStates=lambda: asked.append(1),
             type=lambda: N(name=lambda: "light", category=lambda: N(name=lambda: "Lop")))
    assert walk.refresh(node, set()) is False and not asked


def test_a_node_that_deletes_the_color_is_named_past_another_color(worlds):
    s, g = worlds, worlds.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    other = s.node(g, "color", "other", tint, group="0", color=(0, 0, 1))
    wipe = s.node(g, "attribdelete", "wipe", other, ptdel="Cd")
    with s.building():
        tint.bypass(True)
    s.display(s.node(g, "null", "OUT", wipe))
    s.cook_all()
    assert "wipe" in " ".join(c.fix for c in ask_why(s, tint.parm("colorr")).found)


def test_a_look_at_its_own_input_is_followed_as_a_wire():
    from synapse.dive import why_graph
    assert why_graph._BY_INPUT.search('bbox(opinputpath("..", 0), D_XSIZE)')
    assert not why_graph._BY_INPUT.search('bbox(opinputpath( ".", 0), D_XSIZE)')


def test_a_delete_that_finds_nothing_is_not_named_as_what_took_the_color(worlds):
    s, g = worlds, worlds.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))

    def run(geo, _cook):
        geo.remove("point", "Cd")
    early = s.wrangle(g, "early", tint, run=run, snippet='removepointattrib(0, "Cd");')
    late = s.node(g, "attribdelete", "late", early, ptdel="C*")
    s.display(s.node(g, "null", "OUT", late))
    s.cook_all()
    a = ask_why(s, tint.parm("colorr"))
    assert not any("late" in c.says and "deletes" in c.says for c in a.found), [c.says for c in a.found]
