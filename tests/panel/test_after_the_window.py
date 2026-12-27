"""What the first run in a real Houdini window showed: links that led nowhere, a card that said
"NO HIT", a result of the scene before, and a reply squeezed by an empty prompt."""
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")          # the panel these tests open is Qt

from synapse.panel import dnd, message_formatter as mf
from synapse.panel.recall_card import latest_recall_result, this_turn, worth_showing
from tests.panel.test_panel_editorial import make_panel, settle  # noqa: F401  (the fixture)

LONG = "\n\n".join("Line %d of a reply that is longer than the chat." % n for n in range(30))


@pytest.mark.parametrize("said", ["The dome /lights/sky was left alone.", "The dome `/lights/sky` was left alone."])
def test_a_prims_path_is_words_and_a_nodes_path_is_a_link(said):
    drawn = mf.format_synapse_message(said + " See `/obj/ball/sphere1` and `tx`.")
    assert 'href="node:/lights/sky"' in drawn and "node:tx" not in drawn
    kept = mf.drop_dead_links(drawn, lambda path: path.startswith("/obj"))
    assert 'href="node:/obj/ball/sphere1"' in kept
    assert "node:/lights/sky" not in kept and "/lights/sky</span>" in kept


def test_the_scene_says_which_paths_a_click_can_show(monkeypatch):
    sphere = object()
    monkeypatch.setitem(sys.modules, "hou", SimpleNamespace(
        node=lambda path: sphere if path == "/obj/ball" else None,
        parm=lambda path: SimpleNamespace(node=lambda: sphere) if path == "/obj/ball/tx" else None))
    assert dnd.leads_to_a_node("/obj/ball") and dnd.leads_to_a_node("/obj/ball/tx") and dnd.leads_to_a_node("/obj/ball.tx")
    assert not dnd.leads_to_a_node("/lights/sky")
    monkeypatch.setitem(sys.modules, "hou", None)       # can't be asked: the link stays
    assert dnd.leads_to_a_node("/lights/sky")


def test_the_chat_draws_a_link_only_where_a_click_works(make_panel, monkeypatch):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    monkeypatch.setattr("synapse.panel.chat_display.leads_to_a_node", lambda path: path.startswith("/stage"))
    panel._chat.append_synapse_message("Changed /stage/sky, which makes /lights/sky.")
    drawn = panel._chat.toHtml()
    assert "node:/stage/sky" in drawn and "node:/lights/sky" not in drawn
    assert "which makes /lights/sky" in panel._chat.toPlainText().replace("\xa0", " ")


def _recalled(content):
    return [{"role": "user", "content": "why 5.5?"},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "synapse_recall"}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": content}]},
            {"role": "assistant", "content": "Because."}]


@pytest.mark.parametrize("result, shown", [
    ({"found": True, "matches": [{"content": "the key stays at 5.5"}]}, True),
    ({"found": False, "matches": []}, False),
    ({"found": True}, False),
    ({}, False),
    ({"STATUS": "UNAVAILABLE", "reason": "The memory file is locked."}, True)])
def test_the_card_is_only_there_when_it_has_something_to_tell(result, shown):
    assert worth_showing(result) is shown


def test_an_earlier_answers_memory_is_not_shown_under_the_next_one(make_panel):  # noqa: F811
    panel = make_panel(1.0, 640, 900)
    messages = _recalled('{"found": true, "matches": [{"content": "the key stays at 5.5"}]}')
    assert latest_recall_result(this_turn(messages))["found"] is True
    panel._messages = messages
    panel._populate_review()
    assert not panel._recall_card.isHidden()
    panel._messages = messages + [{"role": "user", "content": "thanks"}, {"role": "assistant", "content": "Sure."}]
    panel._populate_review()
    assert panel._recall_card.isHidden()


@pytest.mark.parametrize("scale", [1.0, 2.25])
def test_copy_stands_whole_in_the_card(make_panel, scale):  # noqa: F811
    panel = make_panel(scale, 900, 1400)
    panel._display_recall_result({"found": True, "matches": [{"content": "the key stays at 5.5"}]})
    settle()
    copy = panel._recall_card.action
    assert copy.height() >= copy.sizeHint().height() and copy.parentWidget().rect().contains(copy.geometry())


def test_another_scene_has_no_result_of_the_one_before(make_panel, monkeypatch, tmp_path):  # noqa: F811
    from synapse.server import session_store
    panel = make_panel(1.0, 640, 900)
    panel._conversation_path = str(tmp_path / "a" / "chat.json")
    monkeypatch.setattr(session_store, "conversation_path", lambda *a, **k: str(tmp_path / "b" / "chat.json"))
    monkeypatch.setattr(session_store, "load_conversation_scoped", lambda path=None: ([], "none"))
    panel._messages = [{"role": "user", "content": "hello"}]
    panel._show_turn_receipt(1)
    panel._display_recall_result({"found": True, "matches": [{"content": "x"}]})
    panel._turn_state = "done"
    panel._render_state()
    assert panel._header_status.text() == "Result ready" and not panel._turn_receipt.isHidden()
    panel._rebind_conversation()
    assert panel._header_status.text() != "Result ready"
    assert panel._turn_receipt.isHidden() and panel._recall_card.isHidden()


def _wait(ms=400):
    from PySide6 import QtTest
    QtTest.QTest.qWait(ms)


def test_the_empty_box_gives_way_to_a_long_reply_and_comes_back(make_panel):  # noqa: F811
    panel = make_panel(1.0, 640, 760)
    panel._dismiss_welcome()
    panel._chat.append_synapse_message("Short.")
    _wait()
    box, full, chat = panel._input, panel._input.height(), panel._chat.viewport().height()
    panel._chat.append_synapse_message(LONG)
    _wait()
    small = box.height()
    assert small < full and panel._chat.viewport().height() >= chat + full - small - 2
    assert box.viewport().height() >= 2 * box.fontMetrics().height()
    bar = panel._chat.verticalScrollBar()
    assert bar.value() == bar.maximum()
    box.setPlainText("\n".join("draft" for _ in range(6)))      # a longer draft is seen whole
    _wait()
    assert small < box.height() and box.verticalScrollBar().maximum() == 0
    box.clear()
    panel._chat.clear()
    _wait()
    assert box.height() == full


def test_a_box_the_artist_dragged_keeps_its_height(make_panel):  # noqa: F811
    panel = make_panel(1.0, 640, 760)
    panel._dismiss_welcome()
    panel._input.set_user_height(230)
    _wait()
    before = panel._input.height()
    panel._chat.append_synapse_message(LONG)
    _wait()
    assert panel._input.height() == before
