"""A card, a history entry and a tool reply stay a size that can be read, and say no more than was read."""
import types

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_words  # noqa: E402
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import cards, open_scene, panel  # noqa: E402,F401


def fan(s, many=300):
    g = s.geo()
    tint = s.node(g, "color", "tint", s.node(g, "box", "body"), color=(1.0, 0.0, 0.0))
    s.display(s.node(g, "null", "OUT", tint))
    for i in range(many):
        s.node(g, "null", "n%d" % i, tint)
    s.cook_all()


def test_a_node_with_hundreds_of_readers_gives_a_card_of_bounded_size(panel, monkeypatch):
    open_scene(monkeypatch, fan)
    panel._send("/reach tint")
    view = cards(panel)[-1].view
    assert all(len(section.items) <= dive_words.MOST_ITEMS + 1 for section in view.sections)
    listed = len(view.rows) - 1 + sum(len(s.items) for s in view.sections if s.title == "More it reaches")
    assert listed < 100
    assert any("more are not listed here" in i.text for s in view.sections for i in s.items)
    assert len(panel._messages[-1]["content"]) < 20_000


def test_the_wires_of_one_setting_count_against_the_limit(monkeypatch):
    s = S.scene(monkeypatch)
    fan(s)
    from synapse.dive import facts, reach
    answer = reach.reach(s.hou.node("/obj/geo1/tint").parmTuple("color"), budget=facts.Budget(nodes=50), hou=s.hou)
    assert len(answer.steps) <= 50 and any("limit" in u.why for u in answer.unread)


def test_a_reach_that_stopped_at_its_limit_does_not_give_a_total():
    from synapse.dive import facts as F
    step = F.Step("/obj/geo1/a", "null", "Null", F.PASSED, "It is wired in.")
    cut = (F.Unread("/obj/geo1/a", "what lies more than 6 steps away is not listed"),)
    some = F.Answer("what /obj/geo1/b reaches", "/obj/geo1/b", F.PARTLY, (step,), unread=cut)
    assert dive_words.story("reach", some).headline == "b reaches at least 1 node."
    none = F.Answer("what /obj/geo1/b reaches", "/obj/geo1/b", F.PARTLY, unread=cut)
    assert dive_words.story("reach", none).headline == "Nothing that Houdini links to b was found in the part that was read."


def test_a_model_search_that_stopped_does_not_say_there_is_none(monkeypatch):
    s = S.scene(monkeypatch)
    fan(s, 30)
    from synapse.dive import facts
    from synapse.server import dive_read
    reply = dive_read.read(s.hou, "model", "/obj/geo1/tint", budget=facts.Budget(nodes=10))
    assert "No node in this scene" not in reply.says and "before the search stopped" in reply.says


def test_a_tool_reply_is_bounded_and_keeps_what_was_said(monkeypatch):
    from synapse.server import handlers_dive
    from synapse.dive import facts as F
    from synapse.server.dive_read import Reply
    steps = tuple(F.Step("/obj/geo1/n%d" % i, "null", "Null", F.PASSED, "It is wired in.") for i in range(900))
    got = handlers_dive._plain(Reply("reach", F.Answer("what x reaches", "/obj/geo1/x", F.PROVEN, steps)))
    assert len(got["answer"]["steps"]) == handlers_dive.MOST_STEPS and got["steps_left_out"] == 900 - handlers_dive.MOST_STEPS
    got = handlers_dive._plain(Reply("model", says="x uses no model file.", choose="node", options=("/obj/a", "/obj/b")))
    assert got["text"].startswith("x uses no model file.")


def test_a_link_to_a_setting_shows_its_node(monkeypatch):
    import sys
    from synapse.panel import dnd
    seen = []
    node = types.SimpleNamespace(parent=lambda: "net", setSelected=lambda *a, **k: seen.append("selected"))
    editor = types.SimpleNamespace(type=lambda: "editor", isCurrentTab=lambda: True, setPwd=seen.append,
                                   homeToSelection=lambda: seen.append("home"))
    hou = types.SimpleNamespace(node=lambda path: None, parm=lambda path: types.SimpleNamespace(node=lambda: node),
                                paneTabType=types.SimpleNamespace(NetworkEditor="editor"),
                                ui=types.SimpleNamespace(paneTabs=lambda: [editor]))
    monkeypatch.setitem(sys.modules, "hou", hou)
    assert dnd.show_node("/obj/geo1/dim/scale") is True and seen == ["net", "selected", "home"]
