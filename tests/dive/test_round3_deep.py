"""A maker several levels down comes with the way to it."""
from synapse.dive import facts
from test_trace_lop import EXP
from tracing import ask, told


def nest(s, parent, names, make, *inputs):
    """Assets inside each other, the innermost built by ``make``."""
    name, rest = names[0], names[1:]

    def build(node):
        s.display(nest(s, node, rest, make, *node.indirectInputs()[:len(inputs)]) if rest else
                  make(node, *node.indirectInputs()[:len(inputs)]))
    return s.asset(parent, name, "studio::" + name, build, *inputs, delayed=True)


def test_geometry_four_levels_down(worlds):
    s = worlds
    g = s.geo()
    tool = nest(s, g, ["hero", "shade", "paint"], lambda n, up: s.node(n, "color", "tint", up, color=(1, 0, 0)),
                s.node(g, "box", "box1"))
    last = s.display(s.node(g, "null", "OUT", tool))
    s.cook_all()
    a = ask(s, last, "Cd")
    assert [x.path for x in a.steps] == ["/obj/geo1/hero/shade/paint/tint", "/obj/geo1/hero/shade/paint",
                                         "/obj/geo1/hero/shade", "/obj/geo1/hero"]
    assert a.levels == 4 and told(a) == [("tint", "created")] and a.state == facts.PROVEN
    assert a.steps[0].locked and a.steps[1].via == facts.INSIDE


def test_a_light_inside_assets(worlds):
    s = worlds

    def rig(node, *_):
        return s.node(node, "light", "key", primpath="/lights/key", **{EXP: 3.0})
    tool = nest(s, "/stage", ["rig", "inner"], rig)
    last = s.node("/stage", "null", "OUT", tool)
    s.display(last)
    s.cook_all()
    a = ask(s, last, "/lights/key exposure")
    assert [x.path for x in a.steps] == ["/stage/rig/inner/key", "/stage/rig/inner", "/stage/rig"]
    assert a.levels == 3 and told(a) == [("key", "created")]


def test_the_way_is_not_told_where_nothing_was_followed(worlds):
    """A node reached by an Object Merge isn't made by the subnet it happens to sit in."""
    s = worlds
    g, other = s.geo(), s.geo("other")
    sub = s.node(other, "subnet", "parts")
    tint = s.node(sub, "color", "tint", s.node(sub, "box", "box1"), color=(1, 0, 0))
    last = s.display(s.node(g, "object_merge", "bring", objpath1=tint.path()))
    s.cook_all()
    a = ask(s, last, "Cd")
    assert [x.path for x in a.steps] == [tint.path()]
