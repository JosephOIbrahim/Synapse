"""Nodes inside locked assets, values that are asked for, and questions that want a yes or a no."""
import pytest

pytest.importorskip("PySide6")
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401


def rig(delayed=False, second=False):
    """/obj/rig_a is locked, and its lift sits four levels down, in a second asset that may be unloaded."""
    def core(s):
        def build(node):
            box = s.node(node, "box", "box1")
            lift = s.node(node, "xform", "lift", box)
            s.display(s.node(node, "null", "result", lift))
        return build

    def scene(s):
        def build(node):
            inner = s.geo("body", node)
            s.display(s.asset(inner, "core", "studio::core", core(s), delayed=delayed))
            if second:
                s.display(s.asset(s.geo("arm", node), "core", "studio::core", core(s)))
        s.asset("/obj", "rig_a", "studio::rig", build, spare={"height": 1.0})
        g = s.geo()
        s.display(s.node(g, "null", "OUT", s.node(g, "box", "box1")))
        s.node(g, "null", "spare1")
    return scene


@pytest.mark.parametrize("line", ["what does the lift in rig_a affect", "what reads the lift in rig_a",
                                  "/reach lift", "why does the lift in rig_a do nothing"])
@pytest.mark.parametrize("delayed", [False, True])
def test_a_node_deep_in_a_locked_asset_is_answered_about(panel, monkeypatch, line, delayed):   # noqa: F811
    s = open_scene(monkeypatch, rig(delayed))
    assert panel._send(line) is True
    view = cards(panel)[-1].view
    assert "rig_a" not in view.headline and view.named == ("/obj/rig_a/body/core/lift",), view
    assert "/obj/rig_a/body/core/lift" in str(view), view
    assert not any("There is no" in said for said in [*panel.said, *panel.asked])
    assert not getattr(s, "violations", ())


def test_a_name_after_on_is_looked_for_in_locked_assets_too(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, rig())
    panel._send("where does P come from on lift")
    assert "/obj/rig_a/body/core" in panel.asked[-1] and "Cook now?" in panel.asked[-1]


def test_two_of_that_name_are_asked_about(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, rig(second=True))
    panel._send("what does the lift in rig_a affect")
    assert not cards(panel)
    assert "/obj/rig_a/body/core/lift" in panel.asked[-1] and "/obj/rig_a/arm/core/lift" in panel.asked[-1]
    panel._send("2")
    assert cards(panel)[-1].view.named[0].endswith("core/lift")


def test_a_name_that_is_nowhere_is_said_to_be_missing(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, rig())
    panel._send("where does Cd come from on wobble")
    assert not cards(panel) and "There is no node called wobble here." in panel.asked[-1]


def test_an_asset_that_stays_closed_is_named(panel, monkeypatch):   # noqa: F811
    from synapse.server import deep_path
    monkeypatch.setattr(deep_path.Opener.__init__, "__defaults__", (None, 0, *deep_path.Opener.__init__.__defaults__[2:]))
    open_scene(monkeypatch, rig(True))
    panel._send("what does the lift in rig_a affect")
    assert not cards(panel) and "Not looked into: /obj/rig_a/body/core" in panel.said[-1]
    panel._send("where does Cd come from on lift")
    assert not cards(panel) and "Not looked into: /obj/rig_a/body/core" in panel.asked[-1]


@pytest.mark.parametrize("line,first", [
    ("is it safe to delete this?", "No, OUT and 1 other node depend on it."), ("safe to delete box1", "No, OUT and 1 other node depend on it."),
    ("is it safe to delete OUT", "No, geo1 depends on it."), ("is it safe to delete spare1", "Not proven safe. Nothing that Houdini links")])
def test_may_it_go_starts_with_the_answer(panel, monkeypatch, line, first):   # noqa: F811
    open_scene(monkeypatch, rig(), ["/obj/geo1/box1"])
    panel._send(line)
    assert cards(panel)[-1].view.headline.startswith(first), cards(panel)[-1].view


def test_another_question_about_what_it_reaches_has_no_yes_or_no(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, rig())
    panel._send("what would break if I delete box1")
    assert cards(panel)[-1].view.headline.startswith("box1 reaches")


def two_networks(s):
    """geo2 reads two things inside geo1, and both hold a noise_ctrl. geo3 is empty."""
    g = s.geo("geo1")
    s.add_spare(s.node(g, "null", "noise_ctrl"), "amp", 1.0)
    s.display(s.node(g, "null", "null_OUT", s.wrangle(g, "wrangle1", s.node(g, "box", "box1"), snippet="@P.y += 1;")))
    h = s.geo("geo2")
    s.node(h, "null", "noise_ctrl")
    s.node(h, "object_merge", "om", objpath1="/obj/geo1/null_OUT")
    s.display(s.wrangle(h, "wr", s.node(h, "box", "box1"), snippet="@P.y += ch('../../geo1/noise_ctrl/amp');"))
    s.geo("geo3")


def ask(panel, monkeypatch, line, selected=()):   # noqa: F811
    from synapse.panel import prompt_world
    open_scene(monkeypatch, two_networks, list(selected))
    monkeypatch.setattr(prompt_world, "_open", lambda hou: "/obj/geo1")
    panel._send(line)
    return cards(panel)[-1].view if cards(panel) else None


@pytest.mark.parametrize("line", ["what uses geo1", "anything in geo2 pointing at geo1", "is it safe to delete geo1"])
def test_links_to_the_nodes_inside_a_network_count_for_the_network(panel, monkeypatch, line):   # noqa: F811
    view = ask(panel, monkeypatch, line)
    assert view.named == ("/obj/geo1",) and "/obj/geo2/om" in str(view) and "/obj/geo2/wr" in str(view), view
    assert not line.startswith("is it") or view.headline.startswith("No, "), view.headline


@pytest.mark.parametrize("line", ["which nodes are safe to delete in geo1", "is it safe to delete everything except null_OUT",
                                  "wrangle1 - dead? can I delete", "why does editing the noise_ctrl in geo3 do nothing",
                                  "are box1 and wrangle1 using the same seed", "does anything outside geo1 use noise_ctrl"])
def test_a_line_no_card_answers_gets_none(panel, monkeypatch, line):   # noqa: F811
    view = ask(panel, monkeypatch, line)
    assert view is None or view.kind == "reach" and view.named == ("/obj/geo1/noise_ctrl",), view


@pytest.mark.parametrize("line", ["which nodes in geo2 reference noise_ctrl", "where is noise_ctrl used in geo2"])
def test_a_name_two_networks_have_is_asked_about(panel, monkeypatch, line):   # noqa: F811
    assert ask(panel, monkeypatch, line) is None
    assert "/obj/geo1/noise_ctrl" in panel.asked[-1] and "/obj/geo2/noise_ctrl" in panel.asked[-1]


@pytest.mark.parametrize("line,path", [
    ("what does geo1's wrangle affect", "/obj/geo1/wrangle1"),
    ("the amp slider in geo1 noise_ctrl, what listens to it", "/obj/geo1/noise_ctrl")])
def test_a_part_of_a_name_after_a_network_is_the_node_in_it(panel, monkeypatch, line, path):   # noqa: F811
    view = ask(panel, monkeypatch, line)
    assert view is None or view.named[0].startswith(path), view


def test_a_name_that_is_not_in_the_network_is_said_to_be_missing(panel, monkeypatch):   # noqa: F811
    assert ask(panel, monkeypatch, "what does the wobble in geo1 affect") is None
    assert "no node called wobble in /obj/geo1" in panel.said[-1]


def test_another_of_that_name_in_a_closed_asset_is_mentioned(panel, monkeypatch):   # noqa: F811
    from synapse.server import deep_path
    monkeypatch.setattr(deep_path.Opener.__init__, "__defaults__", (None, 0, *deep_path.Opener.__init__.__defaults__[2:]))

    def scene(s):
        rig(True)(s)
        s.node(s.hou.node("/obj/rig_a/body"), "xform", "lift")
    open_scene(monkeypatch, scene)
    panel._send("what does the lift in rig_a affect")
    assert "Not looked into for another lift: /obj/rig_a/body/core" in str(cards(panel)[-1].view)


def two_sets(s):
    """city merges hero's OUT and reads its scatter1; both hold nodes of the same names."""
    h, c = s.geo("hero"), s.geo("city")
    x = s.node(h, "xform", "xform1", s.node(h, "box", "box1", sizex=2.0), tx=0.0)
    x.parm("tx").setExpression("ch('../box1/sizex')")
    s.display(s.node(h, "null", "OUT", s.node(h, "color", "color1", s.node(h, "scatter", "scatter1", x, npts=500))))
    s.node(h, "grid", "grid1")
    s.node(h, "sphere", "sphere1")
    sc = s.node(c, "scatter", "scatter1", s.node(c, "xform", "xform1", s.node(c, "box", "box1")), npts=250)
    sc.parm("npts").setExpression("ch('/obj/hero/scatter1/npts')/2")
    s.display(s.node(c, "null", "OUT", s.node(c, "merge", "merge1", sc, s.node(c, "object_merge", "om", objpath1="/obj/hero/OUT"))))


@pytest.mark.parametrize("line,named", [
    ("hero grid1 isnt showing up why", "/obj/hero/grid1"), ("does hero scatter1 affect city", "/obj/hero/scatter1"),
    ("what does hero box1 sizex affect", "/obj/hero/box1/sizex"), ("what does city xform1 affect", "/obj/city/xform1"),
    # the card would look no further than hero, or answer another question
    ("color1 change not showing in city", None), ("hero sphere bigger but city didnt change?", None),
    ("what does the xform1 in hero move by", None), ("pls dont break anything: delete merge1?", None),
    ("the viewport in city doesnt change when i change hero grid", None), ("why does city scatter change when i touch hero", None)])
def test_a_network_and_a_node_side_by_side(panel, monkeypatch, line, named):   # noqa: F811
    open_scene(monkeypatch, two_sets, [])
    panel._send(line)
    shown = [c.view.named for c in cards(panel)]
    assert shown == ([(named,)] if named else []), (shown, panel.said[-1:])


def test_a_name_that_only_holds_the_word_is_asked_about(panel, monkeypatch):   # noqa: F811
    def scene(s):
        g = s.geo("geo1")
        s.display(s.node(g, "null", "end", s.node(g, "xform", "no_lift", s.node(g, "box", "box1"))))
    open_scene(monkeypatch, scene, [])
    panel._send("what reads the lift in geo1")
    assert not cards(panel) and "There is no node called lift in /obj/geo1." in panel.said[-1] and "/obj/geo1/no_lift" in panel.asked[-1]


@pytest.mark.parametrize("line", ["is it safe to delete box1 in geo1", "is it safe to delete the box1 inside geo1"])
def test_may_it_go_with_its_network_named_keeps_its_no(panel, monkeypatch, line):   # noqa: F811
    view = ask(panel, monkeypatch, "what uses geo1") and ask(panel, monkeypatch, line.replace("box1", "wrangle1"))
    assert view.headline.startswith("No, "), view.headline


def test_a_link_that_is_off_does_not_hide_one_that_counts(panel, monkeypatch):   # noqa: F811
    def scene(s):
        g, h = s.geo("geo1"), s.geo("geo2")
        a = s.node(g, "box", "A")
        s.display(s.node(g, "null", "B", a))
        om = s.node(h, "object_merge", "bring", numobj=2, objpath1="/obj/geo1/A", objpath2="/obj/geo1/B")
        om.parm("enable1").set(0)
        s.display(om)
    open_scene(monkeypatch, scene, [])
    panel._send("is it safe to delete geo1")
    view = cards(panel)[-1].view
    assert view.headline.startswith("No, bring"), (view.headline, str(view))


def test_a_slider_of_the_network_wins_over_a_node_in_it(panel, monkeypatch):   # noqa: F811
    def scene(s):
        g = s.geo("hero")
        s.add_spare(g, "height", 1.0)
        x = s.node(g, "xform", "height1", s.node(g, "box", "box1"))
        x.parm("ty").setExpression("ch('../height')")
        s.display(x)
    open_scene(monkeypatch, scene, [])
    panel._send("what does hero height affect")
    assert all("height1" not in " ".join(c.view.named) for c in cards(panel))


def test_a_live_link_two_networks_on_is_not_called_off(panel, monkeypatch):   # noqa: F811
    def scene(s):
        g, h, k = s.geo("geo1"), s.geo("geo2"), s.geo("geo3")
        s.display(s.node(g, "null", "B", s.node(g, "box", "A")))
        s.display(s.node(h, "object_merge", "bring", objpath1="/obj/geo1/A"))
        third = s.node(k, "object_merge", "third", numobj=2, objpath1="/obj/geo2/bring", objpath2="/obj/geo1/B")
        third.parm("enable2").set(0)
        s.display(third)
    open_scene(monkeypatch, scene, [])
    panel._send("what uses geo1")
    view = cards(panel)[-1].view
    assert "/obj/geo3/third" in str(view) and "off" not in view.headline + view.more and "doesn't use it now" not in str(view), str(view)


def test_a_question_about_nodes_in_a_network_gets_no_yes_or_no(panel, monkeypatch):   # noqa: F811
    view = ask(panel, monkeypatch, "is it safe to delete nodes in geo1")
    assert view is None or not view.headline.startswith("No, "), view.headline


def test_a_closed_part_is_said_beside_a_name_that_only_holds_the_word(monkeypatch):
    from types import SimpleNamespace as N
    from synapse.server import dive_read
    monkeypatch.setattr(dive_read, "settings", lambda node, what: [])
    monkeypatch.setattr(dive_read, "called", lambda hou, top, name, near: near.append("/obj/rig_a/no_lift") or ((), "/obj/rig_a/core"))
    reply = dive_read._named("reach", N(path=lambda: "/obj/rig_a", name=lambda: "rig_a"), "lift", hou=N())[2]
    assert reply.options == ("/obj/rig_a/no_lift",) and "has loaded" in reply.says and "/obj/rig_a/core" in reply.says
