"""What feeds a node: the other way round from reach, with what isn't taken now counted apart."""
import pytest

from synapse.dive import facts, feeds
from synapse.dive.facts import Budget
from synapse.panel import dive_words
from synapse.server import dive_read


def ask(scene, node, **limits):
    before = scene.fingerprint()
    with scene.read_only():
        answer = feeds.feeds(node, budget=Budget(**limits), hou=scene.hou)
    assert scene.fingerprint() == before and not scene.cooks
    return answer


def names(answer, off=False):
    return [s.path.rsplit("/", 1)[-1] for s in answer.steps if s.off is off]


@pytest.fixture
def net(scene):
    """box -> tint -> pick (input 1) ; ball -> pick (input 2, not shown); pick -> OUT."""
    g = scene.geo()
    tint = scene.node(g, "color", "tint", scene.node(g, "box", "box1"))
    ball = scene.node(g, "xform", "move", scene.node(g, "sphere", "ball"))
    out = scene.node(g, "null", "OUT", scene.node(g, "switch", "pick", tint, ball, input=0))
    scene.display(out)
    scene.cook_all()
    scene.reset_counts()
    return scene, g, out


def test_all_that_is_taken_is_counted_and_the_rest_is_off(net):
    scene, _g, out = net
    answer = ask(scene, out)
    assert names(answer) == ["pick", "tint", "box1"] and names(answer, off=True) == ["move", "ball"]
    assert answer.state == facts.PROVEN and [s.source.rsplit("/", 1)[-1] for s in answer.steps] == ["OUT", "pick", "pick", "tint", "move"]
    view = dive_words.story("feeds", answer)
    assert view.headline == "3 nodes feed OUT. 2 more are off."
    assert "shows its first input" in next(s.proof for s in answer.steps if s.path.endswith("move"))
    assert any(r.hop.startswith("into pick") for r in view.rows)


def test_a_node_that_is_fed_both_ways_counts_as_used(net):
    scene, g, _out = net
    box = scene.hou.node("/obj/geo1/box1")
    both = scene.node(g, "switch", "both", box, box, input=1)
    scene.cook_all()
    scene.reset_counts()
    answer = ask(scene, both)
    assert names(answer) == ["box1"] and not names(answer, off=True)
    assert dive_words.story("feeds", answer).headline == "1 node feeds both."


def test_into_subnets_and_through_an_object_merge(scene):
    far = scene.node(scene.geo("far"), "box", "source")
    g = scene.geo()
    sub = scene.node(g, "subnet", "sub", scene.node(g, "grid", "ground"))
    inner = scene.node(sub, "merge", "both", sub.indirectInputs()[0], scene.node(sub, "object_merge", "bring", objpath1=far.path()))
    scene.node(sub, "output", "out0", inner)
    end = scene.node(g, "null", "OUT", sub)
    scene.display(end)
    scene.cook_all()
    scene.reset_counts()
    assert set(names(ask(scene, end))) == {"sub", "out0", "both", "ground", "bring", "source"}


def test_nothing_feeds_a_box_and_a_limit_is_said(net):
    scene, _g, out = net
    answer = ask(scene, scene.hou.node("/obj/geo1/box1"))
    assert answer.state == facts.NOT_FOUND and dive_words.story("feeds", answer).headline == "Nothing that feeds box1 was found."
    assert feeds.WIRES_ONLY in answer.notes
    short = ask(scene, out, nodes=2)
    assert short.state == facts.PARTLY and dive_words.story("feeds", short).headline.startswith("At least 2 nodes feed OUT")
    deep = feeds.feeds(out, hou=scene.hou, levels=1)
    assert deep.state == facts.PARTLY and any("more than 1 steps away" in u.why for u in deep.unread)


def test_the_panels_read_answers_it(net):
    scene, _g, out = net
    reply = dive_read.read(scene.hou, "reach", out.path(), up=True)
    assert reply.kind == "feeds" and names(reply.answer)[0] == "pick"
