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
    ("is it safe to delete OUT", "No, geo1 depends on it."), ("is it safe to delete spare1", "No reason against it was found.")])
def test_may_it_go_starts_with_the_answer(panel, monkeypatch, line, first):   # noqa: F811
    open_scene(monkeypatch, rig(), ["/obj/geo1/box1"])
    panel._send(line)
    assert cards(panel)[-1].view.headline.startswith(first), cards(panel)[-1].view


def test_another_question_about_what_it_reaches_has_no_yes_or_no(panel, monkeypatch):   # noqa: F811
    open_scene(monkeypatch, rig())
    panel._send("what would break if I delete box1")
    assert cards(panel)[-1].view.headline.startswith("box1 reaches")
