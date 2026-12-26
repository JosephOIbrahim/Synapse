"""Scenes on which "why" gave a reason that wasn't one, or missed the one that was."""
import pytest

from synapse.dive import facts
from test_attack_sop import grid
from test_why_usd import EXPOSURE, edit, light, shown
from why_help import ask_why, cleared, names, said_as, state


def says(a):
    return " ".join([c.says + " " + c.fix for c in a.checks] + list(a.notes))


# -- on the stage --------------------------------------------------------------------------------------


def put(attr, value, kind, path="/lights/key"):
    def run(author, _c):
        from pxr import Sdf
        author.touch(author.stage.GetPrimAtPath(path)).CreateAttribute(attr, getattr(Sdf.ValueTypeNames, kind)).Set(value)
    return run


def test_shadows_are_on_unless_someone_turns_them_off(worlds):
    node = edit(worlds, "soft", light(worlds, "key", exposure=3.0), put("inputs:shadow:distance", 5.0, "Float"))
    shown(worlds, node)
    cleared(ask_why(worlds, node))
    off = edit(worlds, "off", node, put("inputs:shadow:enable", False, "Bool"))
    shown(worlds, off)
    assert "toggle" in names(ask_why(worlds, node))


@pytest.mark.parametrize("pattern, nothing", [
    ("/lights//key", False), ("//key", False), ("/lights/key.collection:lightLink", False), ("/lights/nope", True),
    ("//nope", True), ("/li*", False)])
def test_what_a_pattern_can_match(worlds, pattern, nothing):
    key = light(worlds, "key", exposure=3.0)
    node = worlds.node("/stage", "edit", "move", key, primpattern=pattern, t=(0, 1, 0))
    shown(worlds, node)
    assert ("pattern" in names(ask_why(worlds, node))) == nothing


def test_a_light_that_leaves_something_out(worlds):
    key = light(worlds, "key", exposure=3.0)

    def leave_out(author, _c):
        from pxr import UsdLux
        author.define("/chair", "Mesh")
        prim = author.touch(author.stage.GetPrimAtPath("/lights/key"))
        UsdLux.LightAPI(prim).GetLightLinkCollectionAPI().ExcludePath("/chair")
    shown(worlds, edit(worlds, "link", key, leave_out))
    a = cleared(ask_why(worlds, key.parm(EXPOSURE)))
    assert "everything but /chair" in says(a) and "limited by linking" not in says(a)


def test_an_object_that_is_only_hidden_on_other_frames(worlds):
    s = worlds
    g = s.geo()
    s.display(s.node(g, "box", "box1"))
    at = s.node("/stage", "sopimport", "imp", soppath="/obj/geo1/box1", primpath="/imp")
    lib = s.node("/stage", "materiallibrary", "mats", at)
    red = s.node(lib, "mtlxstandard_surface", "red", base_color=(1, 0, 0))
    use = s.node("/stage", "assignmaterial", "use", lib, primpattern1="/imp", matspecpath1="/materials/red")

    def blink(author, _c):
        from pxr import UsdGeom
        attr = UsdGeom.Imageable(author.touch(author.stage.OverridePrim("/imp"))).CreateVisibilityAttr()
        attr.Set("invisible")
        attr.Set("inherited", s.hou.frame())
    shown(s, edit(s, "blink", use, blink))
    assert "material" not in names(ask_why(s, red))


# -- geometry ------------------------------------------------------------------------------------------


def test_a_hidden_object_that_another_one_shows(worlds):
    s = worlds
    g, other = s.geo(), s.geo("geo2")
    tint = s.node(g, "color", "tint", s.node(g, "box", "box1"), color=(1, 0, 0))
    s.display(tint)
    s.display(s.node(other, "object_merge", "take", numobj=1, objpath1=tint.path()))
    with s.building():
        g.setDisplayFlag(False)
    s.cook_all()
    a = ask_why(s, tint)
    assert "object_off" not in names(a) and state(a, "object_off") == facts.NOT_CHECKED
    assert "/obj/geo2/take" in says(a)


def test_a_color_that_vertices_cover(worlds, confirm):
    s = worlds
    g = s.geo()
    corners = s.wrangle(g, "corners", grid(s, g), run=lambda geo, _c: geo.set("vertex", "Cd", (0, 0, 1), "float"))
    tint = s.node(g, "color", "tint", corners, color=(1, 0, 0))
    s.display(tint)
    s.cook_all()
    assert "hasn't seen that rule hold" in said_as(cleared(ask_why(s, tint)), "overwritten", facts.NOT_CHECKED)
    confirm("W19")
    a = cleared(ask_why(s, tint), "overwritten")
    assert "vertices" in a.found[0].says


def test_a_color_that_covers_a_weaker_one(worlds):
    s = worlds
    g = s.geo()
    faces = s.wrangle(g, "faces", grid(s, g), run=lambda geo, _c: geo.set("prim", "Cd", (0, 0, 1), "float"))
    tint = s.node(g, "color", "tint", faces, color=(1, 0, 0))
    s.display(tint)
    s.cook_all()
    cleared(ask_why(s, tint))


def test_a_type_that_changes_is_an_effect(worlds):
    s = worlds
    g = s.geo()
    one = s.wrangle(g, "one", grid(s, g), run=lambda geo, _c: geo.set("point", "id", 0.0, "float"))

    def cast(geo, _c):
        geo.remove("point", "id")
        geo.set("point", "id", 0, "int")
    node = s.node(g, "attribcast", "cast", one)
    s.set_python(node, cast)
    s.display(node)
    s.cook_all()
    cleared(ask_why(s, node))


def test_a_visualizer_is_not_said_to_do_nothing(worlds):
    s = worlds
    g = s.geo()
    node = s.node(g, "visualize", "see", grid(s, g))
    s.set_python(node, lambda geo, _c: None)
    s.display(node)
    s.cook_all()
    assert "no_effect" not in names(ask_why(s, node))


def test_a_stored_copy_on_the_way(worlds):
    s = worlds
    g = s.geo()
    tint = s.node(g, "color", "tint", grid(s, g), color=(1, 0, 0))
    keep = s.node(g, "stash", "keep", tint)
    s.set_python(keep, lambda geo, _c: geo.set("point", "Cd", (0, 0, 1), "float"))
    s.display(keep)
    s.cook_all()
    a = ask_why(s, tint)
    assert "/obj/geo1/keep is a Stash" in says(a)


@pytest.mark.parametrize("text", [
    'ch("../tint"+opdigits(".")+"/colorr")', 'ch(strcat("../ti", "nt1/colorr"))', 'ch("../"+opinput(".",0)+"/colorr")',
    'point("../"+chs("../ctrl/name"),0,"P",0)'])
def test_an_expression_that_works_out_its_path(worlds, text):
    """What it reads is only known when it runs, so "it doesn't feed the output" can't be said."""
    s = worlds
    g = s.geo()
    tint = s.node(g, "color", "tint1", s.node(g, "box", "box1"), color=(1, 0, 0))
    out = s.node(g, "xform", "move1", grid(s, g))
    with s.building():
        out.parm("tx").setExpression(text)
    s.display(out)
    a = ask_why(s, tint.path() + "/colorr")
    assert "upstream" not in names(a) and a.state != facts.PROVEN
