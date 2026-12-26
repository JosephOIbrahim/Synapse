"""Which node made this, and which changed it. A wrong name fails; "can't tell" only fails where the
scene gives enough to tell."""
import numpy as np
import pytest

from synapse.dive import facts
from tracing import ask, maker, refused, told


@pytest.fixture
def g(worlds):
    return worlds.geo()


def out(scene, *inputs, parent="/obj/geo1", name="OUT"):
    node = scene.node(parent, "null", name, *inputs)
    scene.display(node)
    scene.cook_all()
    return node


def paint(name, cls="point"):
    """A wrangle's cook: writes values that differ from element to element."""
    def run(geo, _cook):
        n = geo.count(cls)
        geo.set(cls, name, np.linspace(0, 1, n * 3).reshape(n, 3), "float")
    return run


def test_made_by_a_color_node_through_nodes_that_pass_it_on(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")
    color = s.node(g, "color", "tint", box, color=(1, 0.2, 0))
    move = s.node(g, "xform", "move", color, t=(0, 3, 0))
    a = ask(s, out(s, move), "Cd")
    assert a.state == facts.PROVEN and maker(a) == "/obj/geo1/tint"
    assert told(a) == [("tint", "created")] and a.passed == 2
    assert a.steps[0].setting == "/obj/geo1/tint/color" and a.steps[0].value == "1, 0.2, 0"
    assert ask(s, s.hou.node("/obj/geo1"), "Cd").target == "/obj/geo1/OUT"


def test_the_one_name_that_differs_by_capitals_is_followed_and_said(worlds, g):
    from synapse.panel import dive_words
    s = worlds
    end = out(s, s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0)))
    a = ask(s, end, "cd")
    assert a.state == facts.PROVEN and maker(a) == "/obj/geo1/tint" and a.asked == "Cd on /obj/geo1/OUT"
    assert a.notes[0] == "There is no cd. Names count capitals, so this follows Cd."
    assert dive_words.story("trace", a).headline == "Cd on OUT comes from tint."
    assert not any("capitals" in n for n in ask(s, end, "Cd").notes)
    assert ask(s, end, "primitive cd").state == facts.NOT_FOUND     # it is on points


def test_two_names_that_differ_by_capitals_are_named_and_none_is_picked(worlds, g):
    s = worlds
    both = s.wrangle(g, "both", s.node(g, "box", "box1"), run=lambda geo, c: (paint("Mask")(geo, c), paint("MASK")(geo, c)))
    a = ask(s, out(s, both), "mask")
    assert a.state == facts.NOT_FOUND and not a.steps
    assert any(n == "Names count capitals: did you mean Mask or MASK?" for n in a.notes)


def test_position_is_made_by_the_box_and_changed_by_the_transform(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")
    move = s.node(g, "xform", "move", box, t=(0, 3, 0))
    a = ask(s, out(s, s.node(g, "color", "tint", move)), "P")
    assert told(a) == [("box1", "created"), ("move", "changed")]


def test_changed_by_a_wrangle_whose_code_is_not_the_proof(worlds, g):
    s = worlds
    color = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    liar = s.wrangle(g, "liar", color, snippet="// @Cd = {0,1,0};", run=lambda geo, c: None)
    real = s.wrangle(g, "real", liar, snippet='setpointattrib(0, chs("n"), @ptnum, 1);', run=paint("Cd"))
    a = ask(s, out(s, real), "Cd")
    assert told(a) == [("tint", "created"), ("real", "changed")]
    assert a.steps[1].before == "1, 0, 0" and a.steps[1].setting == ""


def test_deleted_and_made_again(worlds, g):
    s = worlds
    one = s.node(g, "color", "first", s.node(g, "box", "box1"), color=(1, 0, 0))
    gone = s.node(g, "attribdelete", "gone", one, ptdel="Cd")
    a = ask(s, out(s, s.node(g, "color", "second", gone, color=(1, 0, 0))), "Cd")
    assert maker(a) == "/obj/geo1/second" and len(a.steps) == 1
    a = ask(s, gone, "Cd")
    assert a.state == facts.NOT_FOUND and "first still has Cd" in " ".join(a.notes)


def test_the_same_value_written_again_is_mentioned(worlds, g):
    s = worlds
    one = s.node(g, "color", "first", s.node(g, "box", "box1"), color=(1, 0, 0))
    two = s.node(g, "color", "second", one, color=(1, 0, 0))
    a = ask(s, out(s, two), "Cd")
    assert maker(a) == "/obj/geo1/first"
    assert "/obj/geo1/second sets Cd on points too" in " ".join(a.notes)


def test_sort_then_color(worlds, g):
    s = worlds
    grid = s.node(g, "grid", "grid1", rows=4, cols=4)
    painted = s.wrangle(g, "paint", grid, run=paint("Cd"))
    order = s.node(g, "sort", "order", painted, ptsort="rev")
    a = ask(s, out(s, order), "Cd")
    assert told(a) == [("paint", "created"), ("order", "rebuilt")]
    a = ask(s, out(s, s.node(g, "color", "flat", order, color=(0, 0, 1)), name="OUT2"), "Cd")
    assert told(a) == [("paint", "created"), ("order", "rebuilt"), ("flat", "changed")]


@pytest.mark.parametrize("kind,values", [("blast", {"group": "0-3", "grouptype": "points"}),
                                         ("scatter", {"npts": 40})])
def test_rebuilt_not_changed(worlds, g, kind, values):
    s = worlds
    grid = s.node(g, "grid", "grid1", rows=4, cols=4)
    painted = s.wrangle(g, "paint", grid, run=paint("Cd"))
    a = ask(s, out(s, s.node(g, kind, "cut", painted, **values)), "Cd")
    assert told(a) == [("paint", "created"), ("cut", "rebuilt")]


def test_merge_where_one_branch_has_it(worlds, g):
    s = worlds
    plain = s.node(g, "grid", "grid1", rows=3, cols=3)
    color = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, s.node(g, "merge", "join", plain, color)), "Cd")
    assert a.state == facts.PROVEN and told(a) == [("tint", "created")]
    assert "only input 2 has" in " ".join(a.notes)


def test_merge_where_two_branches_have_it(worlds, g):
    s = worlds
    one = s.node(g, "color", "red", s.node(g, "box", "box1"), color=(1, 0, 0))
    two = s.node(g, "color", "blue", s.node(g, "grid", "grid1"), color=(0, 0, 1))
    a = ask(s, out(s, s.node(g, "merge", "join", one, two)), "Cd")
    assert a.state == facts.PROVEN and told(a) == [("red", "created"), ("blue", "created")]
    assert a.steps[-1].path.endswith("join") and a.steps[-1].did == "passed"


def test_switch_goes_by_what_came_out(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")
    red = s.node(g, "color", "red", box, color=(1, 0, 0))
    blue = s.node(g, "color", "blue", box, color=(0, 0, 1))
    pick = s.node(g, "switch", "pick", red, blue)
    with s.building():
        pick.parm("input").setExpression("1")
    assert maker(ask(s, out(s, pick), "Cd")) == "/obj/geo1/blue"


def test_switch_between_two_of_the_same_goes_by_its_setting(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")
    a_, b_ = (s.node(g, "color", n, box, color=(1, 0, 0)) for n in ("a", "b"))
    assert maker(ask(s, out(s, s.node(g, "switch", "pick", a_, b_, input=1)), "Cd")) == "/obj/geo1/b"
    pick = s.wrangle(g, "two", a_, b_)      # not a switch: the first input goes through
    assert maker(ask(s, out(s, pick, name="OUT2"), "Cd")) == "/obj/geo1/a"


def test_through_an_object_merge_into_another_object(worlds, g):
    s = worlds
    other = s.geo("src")
    color = s.node(other, "color", "tint", s.node(other, "box", "box1"), color=(1, 0, 0))
    s.display(color)
    bring = s.node(g, "object_merge", "bring", objpath1="/obj/src")
    a = ask(s, out(s, bring), "Cd")
    assert maker(a) == "/obj/src/tint" and a.steps[0].via == facts.MERGE_LINK


def promoted(source, target, name="Cd"):
    """An Attribute Promote's cook, taking the first value of each element."""
    def run(geo, _cook):
        values = geo.get(source, name)
        if target == "prim":
            values = np.array([values[geo.prim_points(i)[0]] for i in range(geo.nprims)])
        else:
            first = [next(i for i in range(geo.nprims) if p in geo.prim_points(i)) for p in range(geo.npoints)]
            values = values[first]
        geo.set(target, name, values, "float")
        geo.remove(source, name)
    return run


def test_promoted_and_back(worlds, g):
    s = worlds
    grid = s.node(g, "grid", "grid1", rows=4, cols=4)
    painted = s.wrangle(g, "paint", grid, run=paint("Cd"))
    prim = s.node(g, "attribpromote", "to_prim", painted, inname="Cd", inclass="point", outclass="primitive")
    point = s.node(g, "attribpromote", "to_point", prim, inname="Cd", inclass="primitive", outclass="point")
    s.set_python(prim, promoted("point", "prim"))
    s.set_python(point, promoted("prim", "point"))
    a = ask(s, out(s, point), "Cd")
    assert told(a) == [("paint", "created"), ("to_prim", "rebuilt"), ("to_point", "rebuilt")]
    assert "promoted" in a.steps[1].proof


def test_a_chain_of_renames(worlds, g):
    s = worlds
    grid = s.node(g, "grid", "grid1", rows=4, cols=4)
    at = s.wrangle(g, "paint", grid, run=paint("heat"))
    at = s.node(g, "attribute", "one", at, frompt1="heat", topt1="mask")
    at = s.node(g, "attribute", "two", at, frompt1="mask", topt1="Cd")
    a = ask(s, out(s, at), "Cd")
    assert told(a) == [("paint", "created"), ("one", "rebuilt"), ("two", "rebuilt")]
    assert "It was mask on points before and is renamed" in a.steps[2].proof


def test_a_rename_in_a_script_is_seen_in_the_values(worlds, g):
    s = worlds
    at = s.wrangle(g, "paint", s.node(g, "grid", "grid1"), run=paint("heat"))

    def rename(geo, _c):
        geo.set("point", "Cd", geo.get("point", "heat"), "float")
        geo.remove("point", "heat")
    a = ask(s, out(s, s.wrangle(g, "script", at, run=rename)), "Cd")
    assert told(a) == [("paint", "created"), ("script", "rebuilt")]


def test_other_elements_only_can_not_be_told(worlds, g):
    s = worlds
    prim = s.wrangle(g, "paint", s.node(g, "box", "box1"), run=paint("Cd", "prim"))
    a = ask(s, out(s, s.wrangle(g, "maybe", prim, run=paint("Cd"))), "Cd")
    assert refused(a) and "primitives" in a.steps[0].proof
    a = ask(s, s.hou.node("/obj/geo1/OUT"), "primitive Cd")
    assert maker(a) == "/obj/geo1/paint"


def test_a_side_input_that_has_it_is_not_named_as_the_maker(worlds, g):
    s = worlds
    side = s.node(g, "color", "side", s.node(g, "grid", "grid1"), color=(1, 0, 0))
    own = s.wrangle(g, "own", s.node(g, "box", "box1"), side,
                    run=lambda geo, c: geo.set("point", "Cd", (1, 0, 0), "float"))
    assert refused(ask(s, out(s, own), "Cd"))


def test_copied_from_the_points(worlds, g):
    s = worlds
    points = s.wrangle(g, "paint", s.node(g, "grid", "grid1", rows=2, cols=3), run=paint("Cd"))
    copy = s.node(g, "copytopoints", "copy", s.node(g, "box", "box1"), points)
    assert told(ask(s, out(s, copy), "Cd")) == [("paint", "created"), ("copy", "rebuilt")]


def nested(s, g, *inputs, delayed=True):
    def inner(node):
        first = s.node(node, "color", "deep_color", node.indirectInputs()[0], color=(0.3, 0.6, 0.9))
        s.display(first)

    def middle(node):
        a = s.asset(node, "inner", "studio::inner::1.0", inner, node.indirectInputs()[0], delayed=delayed)
        s.display(s.node(node, "null", "RESULT", a))
    return s.asset(g, "outer", "studio::outer::1.0", middle, *inputs, delayed=delayed)


def test_down_into_nested_locked_assets(worlds, g):
    s = worlds
    asset = nested(s, g, s.node(g, "box", "box1"))
    a = ask(s, out(s, asset), "Cd")
    assert maker(a) == "/obj/geo1/outer/inner/deep_color"
    assert a.steps[0].locked and a.steps[0].depth == 4 and a.steps[0].via == facts.INSIDE
    a = ask(s, s.hou.node("/obj/geo1/OUT"), "P")
    assert maker(a) == "/obj/geo1/box1"


def test_deleted_and_made_again_inside_an_asset_with_the_same_value(worlds, g):
    s = worlds

    def inside(node):
        gone = s.node(node, "attribdelete", "gone", node.indirectInputs()[0], ptdel="Cd")
        s.display(s.node(node, "color", "again", gone, color=(1, 0, 0)))
    color = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    asset = s.asset(g, "tool", "studio::tool", inside, color)
    assert maker(ask(s, out(s, asset), "Cd")) == "/obj/geo1/tool/again"


def loop(s, g, source, run):
    begin = s.node(g, "block_begin", "begin", source, method="piece")
    work = s.wrangle(g, "work", begin, run=run)
    end = s.node(g, "block_end", "end", work, method="merge", blockpath="../begin")
    s.set(begin, blockpath="../end")
    return end


def test_a_loop_is_one_step(worlds, g):
    s = worlds
    source = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, loop(s, g, source, paint("Cd"))), "Cd")
    assert told(a) == [("end", "opaque")] and a.state == facts.PARTLY
    assert "last set at /obj/geo1/tint" in " ".join(a.notes)        # what goes in, never called the maker
    a = ask(s, s.hou.node("/obj/geo1/OUT"), "P")
    assert told(a) == [("box1", "created")]


def test_made_inside_a_loop(worlds, g):
    s = worlds
    a = ask(s, out(s, loop(s, g, s.node(g, "box", "box1"), paint("Cd"))), "Cd")
    assert told(a) == [("end", "opaque")] and a.state == facts.PARTLY
    a = ask(s, s.hou.node("/obj/geo1/work"), "Cd")
    assert "last pass" in " ".join(a.notes)


def looped(s, g, code, run):
    """Cd set above a loop, and one node with ``code`` in it."""
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    begin = s.node(g, "block_begin", "begin", tint, method="piece")
    work = s.wrangle(g, "work", begin, snippet=code, run=run)
    end = s.node(g, "block_end", "end", work, method="merge", blockpath="../begin")
    s.set(begin, blockpath="../end")
    return ask(s, out(s, end), "Cd")


def test_the_same_value_set_again_in_a_loop_is_not_given_to_the_node_above(worlds, g):
    a = looped(worlds, g, "v@Cd = {1, 0, 0};", lambda geo, c: geo.set("point", "Cd", (1, 0, 0), "float"))
    assert a.state == facts.PARTLY and "wasn't read" in a.steps[-1].proof


def test_a_loop_that_works_on_something_else_is_walked_through(worlds, g):
    a = looped(worlds, g, "f@mask = 1;", lambda geo, c: geo.set("point", "mask", 1.0, "float"))
    assert a.state == facts.PROVEN and told(a) == [("tint", "created")]


def test_a_loop_that_changes_it_points_at_the_node_in_it(worlds, g):
    a = looped(worlds, g, "v@Cd *= 0.5;", lambda geo, c: geo.set("point", "Cd", (.5, 0, 0), "float"))
    assert told(a) == [("end", "opaque")] and a.state == facts.PARTLY and "/obj/geo1/work" in a.steps[0].proof


def test_a_subnet_that_can_not_be_read_names_nobody_above(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    box = s.node(g, "subnet", "box_of", tint)
    own = s.node(box, "color", "own", box.indirectInputs()[0], color=(0, 1, 0))
    s.display(own)
    last = out(s, box)
    s.set(own, colorg=.5)
    a = ask(s, last, "Cd")
    assert not a.steps or a.state != facts.PROVEN


def test_simulation_is_where_it_stops(worlds, g):
    s = worlds
    sim = s.node(g, "dopimport", "sim")
    a = ask(s, out(s, sim), "P")
    if a.state != facts.NEEDS_COOK:
        assert told(a) == [("sim", "opaque")] and a.state == facts.PARTLY


def test_a_file_is_the_origin(worlds, g):
    from stand_in import Geo
    s = worlds
    geo = Geo()
    geo.set_topology([[0, 0, 0], [1, 0, 0]], [])
    geo.set("point", "Cd", (1, 0, 0), "float")
    s.add_file("/proj/cache.bgeo.sc", geo)
    a = ask(s, out(s, s.node(g, "file", "load", file="/proj/cache.bgeo.sc")), "Cd")
    assert maker(a) == "/obj/geo1/load" and "/proj/cache.bgeo.sc" in a.steps[0].proof


def test_a_group(worlds, g):
    s = worlds
    grid = s.node(g, "grid", "grid1", rows=3, cols=3)
    top = s.node(g, "groupcreate", "pick", grid, groupname="top", grouptype="point", basegroup="0-2")
    a = ask(s, out(s, s.node(g, "color", "tint", top)), "top")
    assert maker(a) == "/obj/geo1/pick" and a.steps[0].value == "3 of 9 points"


def test_it_asks_before_it_cooks(worlds, g):
    s = worlds
    node = out(s, s.node(g, "color", "tint", s.node(g, "box", "box1")))
    s.set(s.hou.node("/obj/geo1/tint"), colorr=0.25)
    a = ask(s, node, "Cd")
    assert a.state == facts.NEEDS_COOK and a.steps == ()
    assert a.would_cook == ("/obj/geo1/OUT", "/obj/geo1/tint")


def test_setting_through_channel_references(worlds, g):
    s = worlds
    ctrl = s.node(g, "null", "CTRL")
    s.add_spare(ctrl, "amount", 0.25)
    make = s.node(g, "attribcreate", "make", s.node(g, "box", "box1"), name1="mask")
    with s.building():
        make.parm("value1v1").setExpression('ch("../CTRL/amount")')
    a = ask(s, out(s, make), "mask")
    assert a.steps[0].setting == "/obj/geo1/CTRL/amount" and a.steps[0].value == "0.25"


def test_over_budget_is_never_a_guess(worlds, g):
    s = worlds
    at = s.node(g, "color", "tint", s.node(g, "box", "box1"))
    for i in range(30):
        at = s.node(g, "null", f"n{i}", at)
    a = ask(s, out(s, at), "Cd", nodes=12)
    assert a.state == facts.UNKNOWN and maker(a) is None and a.unread


def test_time_is_said(worlds, g):
    s = worlds
    move = s.node(g, "xform", "move", s.node(g, "box", "box1"))
    with s.building():
        move.parm("ty").setExpression("$F")
    a = ask(s, out(s, move), "P")
    if a.state != facts.NEEDS_COOK:
        assert a.frame == 1.0 and "for this frame" in " ".join(a.notes)


def test_a_compiled_block_and_a_loop_inside_an_asset(worlds, g):
    s = worlds
    begin = s.node(g, "compile_begin", "first", s.node(g, "box", "box1"))
    end = s.node(g, "compile_end", "last", s.wrangle(g, "work", begin, run=paint("Cd")))
    s.set(begin, blockpath="../last")
    assert told(ask(s, out(s, end), "Cd")) == [("last", "opaque")]

    def build(node):
        s.display(s.node(node, "null", "RESULT", loop(s, node, node.indirectInputs()[0], paint("Cd"))))
    asset = s.asset(g, "tool", "studio::tool", build, s.node(g, "box", "box2"))
    a = ask(s, out(s, asset, name="OUT2"), "Cd")
    assert [x.path for x in a.steps] == ["/obj/geo1/tool/end", "/obj/geo1/tool"] and told(a) == [("end", "opaque")]


def test_a_hard_locked_node_is_where_it_ends(worlds, g):
    s = worlds
    late = s.node(g, "color", "late", s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0)),
                  color=(0, 0, 1))
    s.display(late)
    s.cook_all()
    with s.building():
        late.setHardLocked(True)
    a = ask(s, out(s, late), "Cd")
    assert maker(a) is None and told(a) == [("late", "opaque")]


def test_whole_object_values_and_text(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")

    def write(name, cls, value, kind):
        return lambda geo, _c: geo.set(cls, name, value, kind)
    top = box
    for node, count, wood in (("one", 3, "oak"), ("again", 3, "oak"), ("two", 4, "ash")):
        top = s.wrangle(g, node, top, run=write("count", "detail", (count,), "float"))
        top = s.wrangle(g, node + "_name", top, run=write("name", "prim", wood, "string"))
    end = out(s, top)
    assert told(ask(s, end, "detail count")) == [("one", "created"), ("two", "changed")]
    assert told(ask(s, end, "name")) == [("one_name", "created"), ("two_name", "changed")]


def test_a_script_that_renames_onto_a_name_already_there(worlds, g):
    s = worlds

    def over(geo, _c):
        geo.set("point", "Cd", geo.get("point", "mask"), "float")
        geo.remove("point", "mask")
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, s.wrangle(g, "over", s.wrangle(g, "mask", tint, run=paint("mask")), run=over)), "Cd")
    assert maker(a) == "/obj/geo1/mask" and "tint" not in [n for n, _ in told(a)]


def test_a_color_inside_a_loop_that_paints_the_same_red_is_not_passed_over(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    begin = s.node(g, "block_begin", "begin", tint, method="piece")
    end = s.node(g, "block_end", "end", s.node(g, "color", "again", begin, color=(1, 0, 0)))
    with s.building():
        begin.parm("blockpath").set("../end")
        end.parm("blockpath").set("../begin")
    a = ask(s, out(s, end), "Cd")
    assert a.state != facts.PROVEN or maker(a) == "/obj/geo1/again", (a.state, maker(a))
