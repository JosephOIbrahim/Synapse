""""Undo that" and "scrap the last one" mean whichever came last: a saved decision, or a change in the scene.

Decisions are read before undo orders, so each has to leave the other's lines alone."""
from types import SimpleNamespace

import pytest

from synapse.core import undo_record
from synapse.panel import decision_action, undo_request
from test_decisions_said import standing, studio  # noqa: F401 -- fixture
from test_prompt_panel import panel  # noqa: F401 -- fixture
from undo_list import UndoList


@pytest.fixture
def both(studio, monkeypatch):  # noqa: F811
    """The studio, with a scene where ``build`` leaves one undo step, as a request does."""
    undo_record.forget()
    undos, studio.boxes = UndoList(), []
    monkeypatch.setattr(undo_request, "_hou", lambda: SimpleNamespace(undos=undos))

    def build(line="make a box", asked=True):
        assert not asked or decision_action.take(studio, line) is None and undo_request.take(studio, line) is None      # as _send asks them
        undo_record.begin(line, studio)
        with undo_record.panel_call(), undo_record.step("SYNAPSE: a box", undos) as step, undos.group(step.label):
            undos.write("box", lambda: studio.boxes.append("box"), studio.boxes.pop)
    studio.build = build
    yield studio
    undo_record.forget()


@pytest.mark.parametrize("line", ["undo that", "take that back", "cancel that", "undo", "forget that", "scrap that"])
def test_right_after_a_decision_it_is_the_decision(both, line):
    both.build()
    both._send("the key stays at 5.5")
    assert len(standing(both)) == 1
    both._send(line)
    assert standing(both) == [] and both.boxes == ["box"], both.said[-1]


@pytest.mark.parametrize("line", ["undo that", "scrap that", "scrap the last thing", "undo the last thing"])
def test_right_after_a_change_it_is_the_change(both, line):
    both._send("the key stays at 5.5")
    both.build()
    both._send(line)
    assert both.boxes == [] and len(standing(both)) == 1, both.said[-1]


def test_a_line_that_is_no_clear_order_takes_neither(both):
    both._send("the key stays at 5.5")
    both.build()
    both._send("forget that last one")              # to the model, which can do neither
    assert both.boxes == ["box"] and len(standing(both)) == 1


def test_only_the_first_line_after_it(both):
    both.build()
    both._send("the key stays at 5.5")
    both._send("what have we decided so far?")
    both._send("undo that")
    assert len(standing(both)) == 1 and both.boxes == []


def test_one_after_the_other(both):
    both.build()
    both._send("the key stays at 5.5")
    both._send("undo that")
    both._send("undo that")
    assert standing(both) == [] and both.boxes == []


@pytest.mark.parametrize("line", ["forget the decision about the key", "scrap that rule"])
def test_a_decision_named_is_the_decision_whenever(both, line):
    both._send("the key stays at 5.5")
    both.build()
    both._send(line)
    assert standing(both) == [] and both.boxes == ["box"], both.said[-1]


def test_a_new_request_in_the_line_is_not_lost(both):
    both.build()
    both._send("the key stays at 5.5")
    both._input.setPlainText("undo that and make a camera")
    both._on_submit()
    assert "make a camera" in both._input.toPlainText()


def test_said_again_it_was_not_saved_now(both):
    both._send("the key stays at 5.5")
    both.build()
    both._send("the key stays at 5.5")
    assert "Already decided" in both.said[-1]
    both._send("undo that")
    assert len(standing(both)) == 1 and both.boxes == []


def test_work_and_a_decision_in_one_line(both, monkeypatch):
    send = both._send

    def to_the_model(text, to_model=False):
        if to_model != decision_action.GO_ON:
            return send(text, to_model)
        both.build(text, asked=False)
        return True
    monkeypatch.setattr(both, "_send", to_the_model)
    both._send("set the key to 5.5 and keep it there for the rest of the show")
    assert both.boxes == ["box"] and len(standing(both)) == 1
    both._send("undo that")
    assert both.boxes == [] and len(standing(both)) == 1 and "still stands" in both.said[-1]
    both._send("forget that decision")
    assert standing(both) == []


def test_a_decision_of_another_line_is_not_brought_up(both):
    both._send("the key stays at 5.5")
    both.build()
    both._send("undo that")
    assert both.boxes == [] and "still stands" not in both.said[-1]


def test_save_it_pressed_under_a_build_is_the_newest(both):
    both._chat.append_save_offer = lambda text, line: both.said.append(text)
    both.build()
    decision_action.offer(both, "the key stays at 5.5")
    assert decision_action.save_offered(both, "the key stays at 5.5") and len(standing(both)) == 1
    both._send("undo that")
    assert standing(both) == [] and both.boxes == ["box"], both.said[-1]
