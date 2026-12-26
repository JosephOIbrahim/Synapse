"""Getting around a scene: wires, insides, blocks and state, in every world."""
import pytest

from synapse.dive import facts, walk


@pytest.fixture
def g(worlds):
    return worlds.geo()


def names(feeds):
    return [(f.index, f.node.name() if f.node is not None else None) for f in feeds]


def test_inputs_through_dots_and_into_subnets(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")
    with s.building():
        dot = g.createNetworkDot()
        dot.setInput(box)
    other = s.node(g, "grid", "grid1")
    join = s.node(g, "merge", "join", dot, other)
    assert names(walk.inputs(join)) == [(0, "box1"), (1, "grid1")]
    assert walk.inputs(join)[0].through == (dot.path(),)
    sub = s.node(g, "subnet", "sub", join)
    with s.building():
        inner = s.node(sub, "null", "inner", sub.indirectInputs()[0])
        loose = s.node(sub, "null", "loose", sub.indirectInputs()[1])
    assert names(walk.inputs(inner)) == [(0, "join")]
    assert names(walk.inputs(loose)) == [(0, None)]
    assert "inner" in [f.node.name() for f in walk.readers(join)]
    assert [f.node.name() for f in walk.readers(box)] == ["join"]


def test_insides(worlds, g):
    s = worlds

    def build(node):
        a = s.node(node, "color", "a", node.indirectInputs()[0])
        s.node(node, "output", "first", a, outputidx=0)
        s.node(node, "output", "second", node.indirectInputs()[0], outputidx=1)
        s.display(a)
    asset = s.asset(g, "tool", "studio::tool", build, s.node(g, "box", "box1"), delayed=True)
    before = s.fingerprint()
    assert walk.is_container(asset, s.hou) and not walk.is_container(s.hou.node("/obj/geo1/box1"), s.hou)
    assert walk.result(asset, 0, s.hou).node.name() == "first"
    assert walk.result(asset, 1, s.hou).node.name() == "second"
    nothing = walk.result(asset, 2, s.hou)
    assert nothing.node is None and "number 2" in nothing.why
    assert walk.locked(s.hou.node(asset.path() + "/a")) and not walk.locked(asset)
    assert s.fingerprint() == before


def test_a_loop_and_what_goes_into_it(worlds, g):
    s = worlds
    box, extra = s.node(g, "box", "box1"), s.node(g, "grid", "extra")
    begin = s.node(g, "block_begin", "begin", box)
    work = s.node(g, "merge", "work", begin, extra)
    end = s.node(g, "block_end", "end", work, blockpath="../begin")
    s.set(begin, blockpath="../end")
    block = walk.span(end)
    assert block.whole and block.kind == "for-each loop" == walk.block_kind(end)
    assert block.inside == tuple(sorted(n.path() for n in (begin, work, end)))
    assert sorted(f.node.name() for f in block.feeds) == ["box1", "extra"]
    assert walk.same(walk.block_around(work).end, end)
    assert walk.block_around(extra) is None and walk.block_around(box) is None
    s.set(begin, blockpath="../gone")
    assert not walk.span(end).whole


def test_where_a_value_is_held(worlds, g):
    s = worlds
    a = s.node(g, "color", "a", color=(0.2, 0.3, 0.4))
    b = s.node(g, "color", "b")
    with s.building():
        b.parm("colorr").setExpression('ch("../a/colorr")')
        b.parm("colorg").setExpression('ch("../a/colorg") * 2')
    held = walk.holder(b.parm("colorr"))
    assert held.parm.path() == a.path() + "/colorr" and not held.driven
    assert held.through == (b.path() + "/colorr",)
    held = walk.holder(b.parm("colorg"))
    assert held.parm.path() == b.path() + "/colorg" and held.driven == "an expression"


def test_switch_and_state(worlds, g):
    s = worlds
    box, grid = s.node(g, "box", "box1"), s.node(g, "grid", "grid1")
    pick = s.node(g, "switch", "pick", box, grid, input=1)
    s.display(pick)
    s.cook_all()
    assert walk.chosen_input(pick).index == 1 and walk.chosen_input(box) is None
    s.set(pick, input=9)
    assert walk.chosen_input(pick).index == 1           # past the last one it takes the last
    assert not walk.cooked(pick)
    with s.building():
        pick.parm("input").setExpression("$F > 10")
    assert walk.chosen_input(pick).index == 0           # numbers and the frame: reading it cooks nothing
    with s.building():
        pick.parm("input").setExpression("0 if hou.pwd().name() else 1", s.hou.exprLanguage.Python)
    choice = walk.chosen_input(pick)
    assert choice.index is None and "has not cooked" in choice.why
    with s.building():
        box.bypass(True)
    assert walk.bypassed(box) and not walk.bypassed(grid)


def test_links_name_the_parameter(worlds, g):
    s = worlds
    box = s.node(g, "box", "box1")
    bring = s.node(g, "object_merge", "bring", objpath1="../box1")
    found = [(k.node.name(), k.parm, k.via) for k in walk.links(bring, s.hou)]
    assert (box.name(), "objpath1", facts.MERGE_LINK) in found


def test_the_meter_stops_and_keeps_what_was_skipped():
    now = [0.0]
    meter = walk.Meter(facts.Budget(nodes=2, values=10, seconds=1), clock=lambda: now[0])
    meter.look()
    meter.look()
    with pytest.raises(walk.OverBudget, match="nodes"):
        meter.look()
    meter.values(10)
    with pytest.raises(walk.OverBudget, match="numbers"):
        meter.values(1)
    now[0] = 2.0
    with pytest.raises(walk.OverBudget, match="seconds"):
        meter.tick()
    meter.skip("/a", "why")
    meter.skip("/a", "why")
    assert len(meter.budget.unread) == 1
