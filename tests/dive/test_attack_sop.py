"""Networks an unfriendly expert would try on the geometry trace. Each one had, or could have had, an
answer that names the wrong node, says more than was shown, or keeps quiet about what wasn't read."""
import numpy as np
import pytest

from stand_in import Geo
from synapse.dive import facts
from test_trace_sop import g, out, paint  # noqa: F401 -- g is a fixture
from tracing import ask, maker, refused, told


def noise(seed, name="Cd", cls="point", size=3):
    return lambda geo, _c: geo.set(cls, name, np.random.default_rng(seed).random((geo.count(cls), size)), "float")


def scripted(s, g, kind, name, *inputs, run, **values):
    node = s.node(g, kind, name, *inputs, **values)
    s.set_python(node, run)
    return node


def says(answer):
    return " ".join([x.proof for x in answer.steps] + list(answer.notes) + [u.why for u in answer.unread])


def grid(s, g, name="grid1", n=4):
    return s.node(g, "grid", name, rows=n, cols=n)


# -- the same number of elements is not the same elements -------------------------------------------


@pytest.mark.parametrize("kind", ["scatter", "remesh", "resample", "python"])
def test_new_points_that_happen_to_be_as_many_are_not_called_changed(worlds, g, kind):
    s = worlds
    color = s.wrangle(g, "paint", grid(s, g), run=paint("Cd"))

    def fresh(geo, _c):
        rng = np.random.default_rng(5)
        geo.set_topology(rng.random((geo.npoints, 3)), [])
        geo.set("point", "Cd", rng.random((geo.npoints, 3)) * 0.5, "float")
    a = ask(s, out(s, scripted(s, g, kind, "again", color, run=fresh)), "Cd")
    assert "changed" not in dict(told(a)).values(), a.steps
    assert "one to one" in says(a)


def test_a_script_that_only_moves_and_colors_is_called_changed(worlds, g):
    s = worlds
    color = s.wrangle(g, "paint", grid(s, g), run=paint("Cd"))

    def both(geo, _c):
        geo.set("point", "P", geo.get("point", "P") + 1, "float")
        geo.set("point", "Cd", geo.get("point", "Cd") * 0.5, "float")
    a = ask(s, out(s, scripted(s, g, "python", "both", color, run=both)), "Cd")
    assert told(a) == [("paint", "created"), ("both", "changed")]


def test_a_wrangle_whose_code_removes_points_is_not_taken_as_one_to_one(worlds, g):
    s = worlds
    color = s.wrangle(g, "paint", grid(s, g), run=paint("Cd"))

    def swap(geo, _c):
        geo.set_topology(np.random.default_rng(1).random((geo.npoints, 3)), [])
        geo.set("point", "Cd", np.random.default_rng(2).random((geo.npoints, 3)), "float")
    node = s.wrangle(g, "swap", color, run=swap, snippet="removepoint(0, @ptnum); addpoint(0, rand(@ptnum));")
    assert dict(told(ask(s, out(s, node), "Cd")))["swap"] == "rebuilt"


def test_values_that_can_not_have_come_from_above_are_said_to_be_new(worlds, g):
    s = worlds
    color = s.node(g, "color", "tint", grid(s, g), color=(1, 0, 0))

    def cut(geo, _c):
        geo.__dict__.update(geo.rebuild(np.arange(4, geo.npoints)).__dict__)
        geo.set("point", "Cd", (0, 0, 1), "float")
    a = ask(s, out(s, s.wrangle(g, "cut", color, run=cut)), "Cd")
    assert told(a) == [("tint", "created"), ("cut", "rebuilt")]
    assert "outside" in a.steps[-1].proof


# -- an attribute that goes away with the same values ------------------------------------------------


def test_a_rest_position_that_goes_away_did_not_make_the_points(worlds, g):
    """rest holds the very values of P. Losing it later is not a rename onto P."""
    s = worlds
    box = s.node(g, "box", "box1")
    rest = s.wrangle(g, "rest", box, run=lambda geo, _c: geo.set("point", "rest", geo.get("point", "P"), "float"))
    clean = s.wrangle(g, "clean", rest, run=lambda geo, _c: geo.remove("point", "rest"))
    a = ask(s, out(s, clean), "P")
    assert a.state == facts.PROVEN and told(a) == [("box1", "created")]


def test_many_attributes_that_go_away_do_not_hide_a_rename(worlds, g):
    s = worlds

    def many(geo, _c):
        for i in range(12):
            geo.set("point", f"a{i}", np.random.default_rng(i).random((geo.npoints, 1)), "float")
        geo.set("point", "zed", np.random.default_rng(99).random((geo.npoints, 3)), "float")

    def rename(geo, _c):
        geo.set("point", "Cd", geo.get("point", "zed"), "float")
        for name in [f"a{i}" for i in range(12)] + ["zed"]:
            geo.remove("point", name)
    a = ask(s, out(s, s.wrangle(g, "rename", s.wrangle(g, "many", s.node(g, "box", "box1"), run=many), run=rename)),
            "Cd")
    assert maker(a) in ("/obj/geo1/many", None)


# -- two inputs that both have it --------------------------------------------------------------------


def two_colors(s, g):
    return (s.node(g, "color", "blue", grid(s, g), color=(0, 0, 1)),
            s.node(g, "color", "red", grid(s, g, "grid2", 5), color=(1, 0, 0)))


def test_a_transfer_takes_its_values_from_the_second_input(worlds, g):
    s = worlds
    blue, red = two_colors(s, g)

    def near(geo, _c):
        rows = geo.get("point", "Cd")
        rows[:5] = (1, 0, 0)
        geo.set("point", "Cd", rows, "float")
    a = ask(s, out(s, scripted(s, g, "attribtransfer", "take", blue, red, run=near)), "Cd")
    assert {"blue", "red"} <= set(dict(told(a))), "both are where the values come from"

    def all_(geo, _c):
        geo.set("point", "Cd", (1, 0, 0), "float")
    a = ask(s, out(s, scripted(s, g, "attribcopy", "take2", blue, red, run=all_), name="OUT2"), "Cd")
    assert maker(a) == "/obj/geo1/red" and "blue" not in dict(told(a))


def test_a_blend_of_two_inputs_is_not_called_proven(worlds, g):
    s = worlds
    blue, red = two_colors(s, g)

    def mix(geo, c):
        geo.set("point", "Cd", geo.get("point", "Cd") * 0.5 + c.geo(1).get("point", "Cd")[0] * 0.5, "float")
    a = ask(s, out(s, s.wrangle(g, "mix", blue, red, run=mix)), "Cd")
    assert a.state == facts.PARTLY and "input 2" in says(a) and a.unread


def test_copied_under_a_new_name_from_the_second_input(worlds, g):
    s = worlds
    heat = s.wrangle(g, "heat", grid(s, g), run=noise(3, "heat"))
    copy = scripted(s, g, "attribcopy", "copy", grid(s, g, "grid2"), heat, attrib="otherattrib", attribname="heat",
                    usenewname=1, newname="Cd",
                    run=lambda geo, c: geo.set("point", "Cd", c.geo(1).get("point", "heat"), "float"))
    a = ask(s, out(s, copy), "Cd")
    assert told(a) == [("heat", "created"), ("copy", "rebuilt")]


# -- another type, the same numbers ------------------------------------------------------------------


def test_a_cast_to_whole_numbers_is_told(worlds, g):
    s = worlds
    one = s.wrangle(g, "one", s.node(g, "box", "box1"), run=lambda geo, _c: geo.set("point", "id", 3.0, "float"))

    def cast(geo, _c):
        values = geo.get("point", "id").astype(int)
        geo.remove("point", "id")
        geo.set("point", "id", values, "int")
    a = ask(s, out(s, scripted(s, g, "attribcast", "cast", one, run=cast)), "id")
    assert told(a) == [("one", "created"), ("cast", "changed")] and "whole numbers" in a.steps[1].proof


# -- vertex, point and primitive -----------------------------------------------------------------------


def test_the_one_that_wins_in_the_view_is_said(worlds, g):
    s = worlds
    at = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    at = s.wrangle(g, "verts", at, run=paint("Cd", "vertex"))
    end = out(s, at)
    a = ask(s, end, "Cd")
    assert "vertices" in says(a) and "wins" in says(a)
    a = ask(s, end, "point Cd")
    assert maker(a) == "/obj/geo1/tint" and "wins" in says(a)


# -- data that isn't what comes in now ----------------------------------------------------------------


def test_another_frame_is_not_a_change_of_the_values(worlds, g):
    s = worlds
    move = s.node(g, "xform", "move", s.node(g, "box", "box1"), t=(0, 1, 0))
    late = scripted(s, g, "timeshift", "shift", move,
                    run=lambda geo, _c: geo.set("point", "P", geo.get("point", "P") + 4, "float"))
    a = ask(s, out(s, late), "P")
    assert told(a) == [("shift", "opaque")] and a.state == facts.PARTLY and "frame" in a.steps[-1].proof
    # what doesn't depend on the frame goes through
    tint = s.node(g, "color", "tint", s.node(g, "box", "box2"), color=(1, 0, 0))
    a = ask(s, out(s, s.node(g, "null", "n", scripted(s, g, "timeshift", "shift2", tint, run=lambda geo, _c: None)),
                   name="OUT2"), "Cd")
    assert maker(a) == "/obj/geo1/tint"


def test_a_stash_is_a_stored_copy(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, scripted(s, g, "stash", "kept", tint,
                               run=lambda geo, _c: geo.set("point", "Cd", (0, 1, 0), "float"))), "Cd")
    assert told(a) == [("kept", "opaque")] and "stored copy" in a.steps[-1].proof


def test_a_file_that_ignores_what_is_wired_in(worlds, g):
    s = worlds
    geo = Geo()
    geo.set_topology([[0, 0, 0], [1, 0, 0]], [])
    geo.set("point", "Cd", (0, 1, 0), "float")
    s.add_file("/proj/old.bgeo.sc", geo)
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, s.node(g, "file", "load", tint, file="/proj/old.bgeo.sc", filemode="read")), "Cd")
    assert told(a) == [("load", "created")] and "/proj/old.bgeo.sc" in a.steps[0].proof
    a = ask(s, out(s, s.node(g, "file", "auto", tint, file="/proj/old.bgeo.sc", filemode="auto"), name="OUT2"), "Cd")
    assert refused(a)


# -- flags and object merges ---------------------------------------------------------------------------


def test_an_object_merge_takes_what_came_over_and_does_not_change_colors(worlds, g):
    s = worlds
    src = s.geo("src")
    box = s.node(src, "box", "box1")
    red, blue = (s.node(src, "color", n, box, color=c) for n, c in (("red", (1, 0, 0)), ("blue", (0, 0, 1))))
    s.display(red)
    with s.building():
        blue.setDisplayFlag(True)               # the render flag stays on red
    a = ask(s, out(s, s.node(g, "object_merge", "bring", objpath1="/obj/src")), "Cd")
    assert told(a) == [("blue", "created")] and a.state == facts.PROVEN
    s.set(red, color=(0, 0, 1))                 # now both nodes hold the same: nothing shows which came over
    s.cook_all()
    a = ask(s, s.hou.node(g.path() + "/bring"), "Cd")
    assert a.state == facts.PARTLY and "which of the two came over can't be told" in " ".join(u.why for u in a.unread)
    a = ask(s, src, "Cd")
    assert maker(a) == "/obj/src/blue" and "render flag" in says(a) and "/obj/src/red" in says(a)


def test_an_object_merge_whose_color_differs_is_not_blamed(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    bring = scripted(s, g, "object_merge", "bring", objpath1=tint.path(),
                     run=lambda geo, c: geo.__dict__.update(
                         c.scene._output(tint).copy().__dict__) or geo.set("point", "Cd", (0, 1, 0), "float"))
    a = ask(s, out(s, bring), "Cd")
    assert "changed" not in dict(told(a)).values()


def test_an_object_color_is_mentioned_when_the_geometry_has_none(worlds, g):
    s = worlds
    end = out(s, s.node(g, "box", "box1"))
    s.set(s.hou.node("/obj/geo1"), use_dcolor=1, dcolor=(1, 0, 0), shop_materialpath="/mat/red")
    a = ask(s, s.hou.node("/obj/geo1"), "Cd")
    assert a.state == facts.NOT_FOUND and "/obj/geo1" in says(a) and "color of its own" in says(a)
    a = ask(s, end, "material")
    assert a.state == facts.NOT_FOUND and "/mat/red" in says(a)


# -- loops ----------------------------------------------------------------------------------------------


def test_a_loop_with_a_metadata_node_and_feedback(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    begin = s.node(g, "block_begin", "begin", tint, method="feedback", blockpath="../end")
    meta = s.node(g, "block_begin", "meta", method="metadata", blockpath="../end")
    work = s.wrangle(g, "work", begin, meta, run=paint("Cd"))
    end = s.node(g, "block_end", "end", work, blockpath="../begin")
    a = ask(s, out(s, end), "Cd")
    assert told(a) == [("end", "opaque")] and a.state == facts.PARTLY
    assert "/obj/geo1/tint" in " ".join(a.notes)


def test_an_invoked_compiled_block_is_one_step(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, scripted(s, g, "invoke", "run", tint, run=paint("Cd"))), "Cd")
    assert told(a) == [("run", "opaque")] and a.state == facts.PARTLY


def test_a_merge_says_what_the_other_branches_got(worlds, g):
    s = worlds
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    a = ask(s, out(s, s.node(g, "merge", "join", grid(s, g), tint)), "Cd")
    assert "fill" in says(a)
