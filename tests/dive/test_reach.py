"""What a node or a setting reaches, with nothing cooked, down into locked assets."""
import pytest

from synapse.dive import facts, reach


def go(scene, thing, **k):
    before, cooked = scene.fingerprint(), len(scene.cooks)
    with scene.read_only():
        a = reach.reach(thing, hou=scene.hou, **k)
    assert scene.fingerprint() == before and len(scene.cooks) == cooked
    assert (reach.AT_LEAST in a.notes) == bool(a.steps or a.state != facts.NOT_FOUND)
    return a


def names(a):
    return [s.path for s in a.steps]


def test_a_node_through_wires_merges_and_solaris(worlds):
    s = worlds
    g, other = s.geo(), s.geo("other")
    box = s.node(g, "box", "box1")
    out = s.display(s.node(g, "null", "OUT", s.node(g, "color", "tint", box)))
    bring = s.node(other, "object_merge", "bring", objpath1="/obj/geo1/OUT")
    s.node(other, "null", "END", bring)
    s.node("/stage", "sopimport", "imp", soppath="/obj/geo1/OUT")
    s.node(g, "null", "aside")
    a = go(s, box)                                  # nothing is cooked, and nothing has to be
    assert a.state == facts.PROVEN
    assert {"/obj/geo1/tint", out.path(), "/obj/other/bring", "/obj/other/END", "/stage/imp"} <= set(names(a))
    assert "/obj/geo1/aside" not in names(a)
    how = {x.path: x.via for x in a.steps}
    assert how["/obj/other/bring"] == facts.MERGE_LINK and how["/stage/imp"] == facts.IMPORT


def test_into_a_subnet_and_out_again(worlds):
    s = worlds
    g = s.geo()

    def inside(node):
        s.display(s.node(node, "color", "deep", node.indirectInputs()[0]))
    box = s.node(g, "box", "box1")
    asset = s.asset(g, "tool", "studio::tool", inside, box, delayed=True)
    s.node(g, "null", "OUT", asset)
    assert set(names(go(s, box))) >= {"/obj/geo1/tool", "/obj/geo1/OUT"}
    deep = s.hou.node("/obj/geo1/tool/deep")
    assert names(go(s, deep))[:2] == ["/obj/geo1/tool", "/obj/geo1/OUT"]


def test_a_slider_of_a_locked_asset_drives_settings_levels_down(worlds):
    s = worlds
    g = s.geo()

    def inner(node):
        c = s.node(node, "color", "paint", node.indirectInputs()[0])
        c.parm("colorr").setExpression('ch("../heat") * 2')
        w = s.wrangle(node, "code", c, snippet='f@h = chf("../heat");')
        s.display(w)

    def outer(node):
        n = s.asset(node, "inner", "studio::inner", inner, node.indirectInputs()[0], delayed=True,
                    spare={"heat": 0.0})
        n.parm("heat").setExpression('ch("../amount")')
        s.display(n)
    tool = s.asset(g, "tool", "studio::tool", outer, s.node(g, "box", "box1"), delayed=True,
                   spare={"amount": 0.5, "unused": 1.0})
    a = go(s, tool.parm("amount"))
    held = {x.setting: x for x in a.steps}
    assert "/obj/geo1/tool/inner/heat" in held
    assert held["/obj/geo1/tool/inner/paint/colorr"].locked
    assert held["/obj/geo1/tool/inner/paint/colorr"].value == 'ch("../heat") * 2'
    assert "code reads" in held["/obj/geo1/tool/inner/code/snippet"].proof
    a = go(s, tool.parm("unused"))
    assert not [x for x in a.steps if x.setting]


def test_the_limit_is_said(worlds):
    s = worlds
    g = s.geo()
    at = first = s.node(g, "box", "box1")
    for i in range(9):
        at = s.node(g, "null", f"n{i}", at)
    a = go(s, first)
    assert a.state == facts.PARTLY and len(a.steps) == 6 and a.unread
    assert go(s, first, budget=facts.Budget(nodes=3)).state == facts.PARTLY


@pytest.mark.parametrize("kind", ["null"])
def test_nothing_uses_it(scene, kind):
    a = go(scene, scene.node(scene.geo(), kind, "alone"))
    assert a.state == facts.NOT_FOUND or names(a) == ["/obj/geo1"]
