"""What is linked and not used as the scene stands: reach lists it and says so."""
import pytest

from synapse.dive import facts, reach
from test_reach import go

UNUSED = ("isn't used", "aren't used", "doesn't use it now")


@pytest.fixture
def shelf(worlds):
    """Two sources with an OUT, and an object that takes things in."""
    s = worlds
    outs = []
    for name in ("jug", "lid"):
        g = s.geo(name)
        outs.append(s.display(s.node(g, "null", "OUT", s.node(g, "box", "box1"))))
    return s, outs[0], outs[1], s.geo("shelf")


def said(answer):
    """{node: whether its line says that it isn't used now}. What the headline counts goes by the same."""
    assert all(x.off for x in answer.steps if any(u in x.proof for u in UNUSED))
    assert not any(x.off for x in answer.steps if " But " not in x.proof)
    return {x.path.rsplit("/", 1)[-1]: any(u in x.proof for u in UNUSED) for x in answer.steps}


def line(answer, name):
    return next(x.proof for x in answer.steps if x.path.endswith("/" + name))


def test_a_merge_entry_that_is_off(shelf):
    s, jug, _lid, t = shelf
    live = s.node(t, "object_merge", "live", objpath1=jug.path())
    old = s.node(t, "object_merge", "old", objpath1=jug.path(), objpath2="/obj/lid/OUT")
    s.set(old, enable1=0)
    s.node(t, "null", "END", old)
    s.display(s.node(t, "merge", "all", live, old))
    a = go(s, jug)
    assert said(a) == {"jug": False, "live": False, "old": True, "END": True, "all": False, "shelf": False}
    assert "/obj/shelf/old/enable1" in line(a, "old") and "only by way of /obj/shelf/old" in line(a, "END")
    assert a.state == facts.PROVEN and reach.NOT_NOW in a.notes
    a = go(s, "/obj/lid/OUT")
    assert not any(said(a).values()) and reach.NOT_NOW not in a.notes


def test_an_entry_that_is_off_beside_one_that_is_on(shelf):
    s, jug, _lid, t = shelf
    both = s.node(t, "object_merge", "both", objpath1=jug.path(), objpath2=jug.path())
    s.set(both, enable1=0)
    assert said(go(s, jug))["both"] is False


def test_a_bypassed_merge_and_a_bypassed_import(shelf):
    s, jug, _lid, t = shelf
    take = s.node(t, "object_merge", "take", objpath1=jug.path())
    s.node(t, "null", "END", take)
    usd = s.node("/stage", "sopimport", "usd", soppath=jug.path())
    with s.building():
        take.bypass(True)
        usd.bypass(True)
    assert said(go(s, jug)) == {"jug": False, "take": True, "END": True, "usd": True}


def test_the_input_a_switch_does_not_show(shelf):
    s, jug, lid, t = shelf
    one, two = (s.node(t, "object_merge", n, objpath1=o.path()) for n, o in (("one", jug), ("two", lid)))
    pick = s.node(t, "switch", "pick", one, two, input=1)
    s.node(t, "null", "END", pick)
    a = go(s, one)
    assert said(a) == {"pick": True, "END": True} and "it shows its second input now" in line(a, "pick")
    assert said(go(s, two)) == {"pick": False, "END": False}
    with s.building():
        pick.parm("input").setExpression("$F > 20")             # frame 1: the first
    a = go(s, two)
    assert said(a)["pick"] and "on frame 1" in line(a, "pick")
    with s.building():
        pick.parm("input").setExpression("0 if hou.pwd().name() else 1", s.hou.exprLanguage.Python)
    a = go(s, two)
    assert "can't be told" in line(a, "pick") and said(a) == {"pick": False, "END": False}


@pytest.mark.parametrize("index, unused", [(0, False), (1, True)])
def test_a_bypassed_node_hands_on_its_first_input_only(shelf, index, unused):
    s, jug, lid, t = shelf
    one, two = (s.node(t, "object_merge", n, objpath1=o.path()) for n, o in (("one", jug), ("two", lid)))
    join = s.node(t, "merge", "join", one, two)
    s.node(t, "null", "END", join)
    with s.building():
        join.bypass(True)
    a = go(s, (one, two)[index])
    assert said(a) == {"join": unused, "END": unused} and "bypassed" in line(a, "join")


def test_locked_geometry_and_a_cache_on_disk(shelf):
    s, _jug, _lid, t = shelf
    box = s.node(t, "box", "box1")
    held = s.node(t, "null", "held", box)
    cache = s.node(t, "filecache", "cache", box, loadfromdisk=1)
    s.node(t, "null", "END", cache)
    s.node(t, "null", "free", box)
    s.cook_all()
    with s.building():
        held.setHardLocked(True)
    assert said(go(s, box)) == {"held": True, "cache": True, "END": True, "free": False}


def test_the_inside_of_a_bypassed_subnet(shelf):
    s, _jug, _lid, t = shelf
    sub = s.node(t, "subnet", "sub", s.node(t, "box", "box1"))
    deep = s.display(s.node(sub, "color", "deep", sub.indirectInputs()[0]))
    s.node(t, "null", "END", sub)
    assert said(go(s, deep)) == {"sub": False, "END": False}
    with s.building():
        sub.bypass(True)
    assert said(go(s, deep)) == {"sub": True, "END": True}


def test_a_node_reached_both_ways_is_listed_for_the_one_that_counts(shelf):
    s, _jug, _lid, t = shelf
    box = s.node(t, "box", "box1")
    pick = s.node(t, "switch", "pick", box, s.node(t, "color", "tint", box), input=1)
    s.node(t, "null", "END", pick)
    a = go(s, box)
    assert not any(said(a).values()) and line(a, "pick").startswith("/obj/shelf/tint")


def test_a_setting_of_a_bypassed_node_and_one_in_an_entry_that_is_off(shelf):
    s, jug, _lid, t = shelf
    ctl = s.node("/obj", "null", "ctl")
    s.add_spare(ctl, "pick", "a")
    old = s.node(t, "object_merge", "old", objpath1=jug.path(), group1='`chs("/obj/ctl/pick")`')
    s.set(old, enable1=0)
    assert said(go(s, ctl.parm("pick"))) == {"old": True}
    tint = s.node(t, "color", "tint", s.node(t, "box", "box1"))
    s.node(t, "null", "END", tint)
    assert said(go(s, tint.parm("colorr"))) == {"END": False}
    with s.building():
        tint.bypass(True)
    assert said(go(s, tint.parm("colorr"))) == {"END": True}
    assert any("itself is bypassed" in n for n in go(s, tint).notes)


def test_a_bypassed_wrangle_that_names_the_node(shelf):
    s, jug, _lid, t = shelf
    code = s.wrangle(t, "near", s.node(t, "box", "box1"), snippet='@P = point("op:/obj/jug/OUT", "P", 0);')
    s.node(t, "null", "END", code)
    assert said(go(s, jug)) == {"jug": False, "near": False, "END": False}
    with s.building():
        code.bypass(True)
    assert said(go(s, jug)) == {"jug": False, "near": True, "END": True}


def test_each_output_of_a_subnet_goes_its_own_way(shelf):
    s, _jug, _lid, t = shelf
    sub = s.node(t, "subnet", "two", s.node(t, "box", "box1"))
    first, second = (s.node(sub, "color", n, sub.indirectInputs()[0]) for n in ("first", "second"))
    s.node(sub, "output", "out0", first)
    s.node(sub, "output", "out1", second, outputidx=1)
    s.node(t, "null", "A", sub)
    late = s.node(t, "null", "B")
    with s.building():
        late.setInput(0, sub, 1)
    assert set(said(go(s, first))) == {"out0", "two", "A"}
    assert set(said(go(s, second))) == {"out1", "two", "B"}


def test_the_headline_counts_only_what_is_in_use(shelf):
    from synapse.panel import dive_words
    s, jug, _lid, t = shelf
    live = s.node(t, "object_merge", "live", objpath1=jug.path())
    for n in (1, 2, 3):
        old = s.node(t, "object_merge", "old%d" % n, objpath1=jug.path())
        s.set(old, enable1=0)
    s.display(s.node(t, "merge", "all", live))
    a = go(s, jug)
    view = dive_words.story("reach", a)
    assert view.headline == "OUT reaches 4 nodes. 3 more are off."        # its object, live, all and the object they are in
    assert [x.path for x in a.steps if x.off] == ["/obj/shelf/old%d" % n for n in (1, 2, 3)]
    s.set(live, enable1=0)
    left = dive_words.story("reach", go(s, live)).headline
    assert left.startswith("live reaches 2 nodes")


def test_a_setting_that_only_drives_what_is_off(shelf):
    from synapse.panel import dive_words
    s, jug, _lid, t = shelf
    ctrl = s.node(t, "null", "ctrl")
    s.add_spare(ctrl, "amount", 1.0)
    on, off = s.node(t, "xform", "on"), s.node(t, "xform", "off")
    with s.building():
        on.parm("tx").setExpression('ch("../ctrl/amount")')
        off.parm("tx").setExpression('ch("../ctrl/amount")')
        off.bypass(True)
    a = reach.reach(ctrl.parm("amount"), hou=s.hou)
    assert dive_words.story("reach", a, setting_of=ctrl.path()).headline == "amount on ctrl drives 1 setting on 1 node. 1 more is off."
    with s.building():
        on.bypass(True)
    a = reach.reach(ctrl.parm("amount"), hou=s.hou)
    assert dive_words.story("reach", a, setting_of=ctrl.path()).headline == \
        "amount on ctrl reaches nothing as the scene stands. 2 links are off."


def test_a_reader_that_is_off_is_not_called_unread(worlds):
    from synapse.panel import dive_words
    g = worlds.geo("cup")
    first = worlds.node(g, "box", "first")
    other = worlds.node(g, "xform", "other", first)
    with worlds.building():
        other.parm("tx").setExpression('ch("../first/sizex")')
        other.bypass(True)
    view = dive_words.story("reach", go(worlds, first.parm("sizex")))
    assert not [s for s in view.sections if s.title == "Not read"]


def test_a_greyed_out_reader_is_not_called_unread_and_nothing_is_not_promised(worlds):
    from synapse.panel import dive_words
    g = worlds.geo("cup")
    first = worlds.node(g, "box", "first")
    other = worlds.node(g, "xform", "other")
    with worlds.building():
        other.parm("tx").setExpression('ch("../first/sizex")')
    with worlds.building():
        other.parm("tx").disable(True)
    view = dive_words.story("reach", go(worlds, first.parm("sizex")))
    assert not [s for s in view.sections if s.title == "Not read"]
    assert "may reach nothing" in view.headline


def test_a_node_called_limit_is_not_a_limit(worlds):
    from synapse.panel import dive_words
    g = worlds.geo("cup")
    first = worlds.node(g, "box", "first")
    for name in ("limit_box", "plain"):
        with worlds.building():
            worlds.node(g, "xform", name).parm("tx").setExpression('ch("../first/sizex")')
    with worlds.building():
        worlds.hou.node("/obj/cup/limit_box").bypass(True)
    assert "at least" not in dive_words.story("reach", go(worlds, first.parm("sizex"))).headline
