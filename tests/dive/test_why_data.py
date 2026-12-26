"""Reasons that only the geometry can show."""
from stand_in.sops import SopNode
from synapse.dive import facts
from test_why_network import refuse
from why_help import ask_why, cleared, state


def setup(scene, **color):
    g = scene.geo()
    box = scene.node(g, "box", "box1")
    tint = scene.node(g, "color", "tint", box, **{"colorr": 1.0, "colorg": 0.0, "colorb": 0.0, **color})
    out = scene.display(scene.node(g, "null", "OUT", tint))
    return g, box, tint, out


def after(scene, out, tint, *nodes):
    """Put nodes between tint and OUT."""
    with scene.building():
        last = tint
        for n in nodes:
            n.setInput(0, last)
            last = n
        out.setInput(0, last)
    scene.cook_all()


def test_a_group_that_matches_nothing(worlds):
    _g, _b, tint, _o = setup(worlds, group="roof")
    worlds.cook_all()
    a = cleared(ask_why(worlds, tint), "pattern")
    assert a.found[0].path == "/obj/geo1/tint/group" and "roof" in a.found[0].says
    assert a.way == ("/obj/geo1/tint",)


def test_a_group_that_matches(worlds):
    g, box, tint, _o = setup(worlds, group="roof")
    make = worlds.wrangle(g, "make", box, run=lambda geo, c: geo.set_group("point", "roof", [0, 1]))
    with worlds.building():
        tint.setInput(0, make)
    worlds.cook_all()
    a = cleared(ask_why(worlds, tint))
    assert state(a, "pattern") == facts.RULED_OUT


def test_a_group_that_is_there_but_empty(scene):
    g, box, tint, _o = setup(scene, group="roof")
    make = scene.wrangle(g, "make", box, run=lambda geo, c: geo.set_group("point", "roof", []))
    with scene.building():
        tint.setInput(0, make)
    scene.cook_all()
    cleared(ask_why(scene, tint), "pattern")


def test_a_group_of_numbers_and_a_group_that_is_more_than_a_name(scene):
    _g, _b, tint, _o = setup(scene, group="0-3")
    scene.cook_all()
    cleared(ask_why(scene, tint))
    scene.set(tint, group="500-600")
    scene.cook_all()
    cleared(ask_why(scene, tint), "pattern")
    scene.set(tint, group="@P.y>100")
    scene.cook_all()
    assert state(cleared(ask_why(scene, tint)), "pattern") == facts.NOT_CHECKED


def test_everything_but_a_group_that_matches_nothing(scene):
    g, box, tint, out = setup(scene)
    cut = scene.node(g, "blast", "cut", group="roof", negate=1)
    after(scene, out, tint, cut)
    a = cleared(ask_why(scene, cut))
    assert state(a, "pattern") == facts.NOT_CHECKED


def test_a_node_that_changes_nothing(worlds):
    g, box, tint, out = setup(worlds)
    move = worlds.node(g, "xform", "move")
    after(worlds, out, tint, move)
    a = cleared(ask_why(worlds, move), "no_effect")
    assert a.found[0].path == "/obj/geo1/move" and a.way == ("/obj/geo1/move",)
    worlds.set(move, tx=1.0)
    worlds.cook_all()
    cleared(ask_why(worlds, move))


def test_reordered_polygons_are_not_nothing(scene):
    """Same points, same values, other wiring."""
    g, box, tint, out = setup(scene)

    def flip(geo, c):
        geo.vertex_point = geo.vertex_point[::-1].copy()
    turn = scene.wrangle(g, "turn", None, run=flip)
    after(scene, out, tint, turn)
    assert state(cleared(ask_why(scene, turn)), "no_effect") == facts.RULED_OUT


def test_a_node_that_is_not_cooked_is_not_judged(scene):
    g, box, tint, out = setup(scene)
    move = scene.node(g, "xform", "move")
    after(scene, out, tint, move)
    scene.set(box, sizex=3.0)
    a = cleared(ask_why(scene, move))
    assert state(a, "no_effect") == facts.NOT_CHECKED and a.state == facts.NEEDS_COOK


def test_geometry_that_can_not_be_read(scene, monkeypatch):
    g, box, tint, out = setup(scene)
    scene.cook_all()
    refuse(monkeypatch, SopNode, "geometry")
    assert state(cleared(ask_why(scene, tint)), "no_effect") == facts.NOT_CHECKED


def test_a_later_color_replaces_it(worlds):
    g, box, tint, out = setup(worlds)
    again = worlds.node(g, "color", "again", colorr=0.0, colorg=1.0, colorb=0.0)
    after(worlds, out, tint, worlds.node(g, "null", "between"), again)
    a = cleared(ask_why(worlds, tint), "overwritten")
    assert a.found[0].path == "/obj/geo1/again"
    assert a.way == ("/obj/geo1/tint", "/obj/geo1/between", "/obj/geo1/again")


def test_a_later_color_with_the_same_value(scene):
    g, box, tint, out = setup(scene)
    after(scene, out, tint, scene.node(g, "color", "again", colorr=1.0, colorg=0.0, colorb=0.0))
    assert state(cleared(ask_why(scene, tint)), "overwritten") == facts.RULED_OUT


def test_a_later_color_on_part_of_it(scene):
    g, box, tint, out = setup(scene)
    again = scene.node(g, "color", "again", colorr=0.0, colorg=1.0, colorb=0.0, group="0-3")
    after(scene, out, tint, again)
    cleared(ask_why(scene, tint))


def test_a_wrangle_that_uses_the_old_value(worlds):
    g, box, tint, out = setup(worlds)
    dim = worlds.wrangle(g, "dim", None, snippet="@Cd *= 0.5;",
                         run=lambda geo, c: geo.set("point", "Cd", geo.get("point", "Cd") * 0.5))
    after(worlds, out, tint, dim)
    a = cleared(ask_why(worlds, tint))
    assert state(a, "overwritten") == facts.NOT_CHECKED


def test_a_color_used_for_height_before_it_is_replaced(worlds):
    g, box, tint, out = setup(worlds)

    def lift(geo, c):
        p = geo.get("point", "P")
        p[:, 1] += geo.get("point", "Cd")[:, 0]
        geo.set("point", "P", p)
    up = worlds.wrangle(g, "up", None, snippet="@P.y += @Cd.r;", run=lift)
    again = worlds.node(g, "color", "again", colorr=0.0, colorg=1.0, colorb=0.0)
    after(worlds, out, tint, up, again)
    cleared(ask_why(worlds, tint))


def test_a_color_that_is_deleted_later(scene):
    g, box, tint, out = setup(scene)
    after(scene, out, tint, scene.node(g, "attribdelete", "strip", ptdel="Cd"))
    a = cleared(ask_why(scene, tint), "overwritten")
    assert "deletes Cd" in a.found[0].says


def test_two_ways_and_only_one_replaces_it(scene):
    g, box, tint, out = setup(scene)
    again = scene.node(g, "color", "again", tint, colorr=0.0, colorg=1.0, colorb=0.0)
    with scene.building():
        out.setInput(0, scene.node(g, "merge", "all", again, tint))
    scene.cook_all()
    cleared(ask_why(scene, tint))


def test_a_node_whose_settings_are_read_elsewhere_is_not_judged_by_its_geometry(scene):
    g, box, tint, out = setup(scene)
    ctrl = scene.node(g, "xform", "ctrl", box)          # moves nothing itself
    with scene.building():
        tint.setInput(0, ctrl)
        tint.parm("colorr").setExpression('ch("../ctrl/tx")')
    scene.cook_all()
    cleared(ask_why(scene, ctrl))
