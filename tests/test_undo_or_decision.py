""""Undo that" and "scrap the last one" mean whichever came last: a saved decision, or a change in the scene.

Decisions are read before undo orders, so each has to leave the other's lines alone."""
from types import SimpleNamespace

import pytest

from synapse.core import undo_record
from synapse.panel import decision_action, undo_request
from synapse.prompts import decisions
from test_decisions_said import standing, studio  # noqa: F401 -- fixture
from test_prompt_panel import NO_MODEL, panel  # noqa: F401 -- fixture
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


# -- the two halves together ---------------------------------------------------------------
#
# prompts/decisions.py reads what is decided and what puts an edit right. prompts/reader.py and whole.py read what a
# built-in answer can say. A line that the first lets go must not end at the second: only the model can answer it.

#: Settled, but ``D.read`` misses it. When it learns one of them, take another line that it misses.
MISSED = [
    "key to fill sits at 4:1 on every night ext",
    "Cache the ocean once on the shared drive, everyone reads that copy",
    "Render the crowd as its own pass so comp can grade them separately",
    "Light the night exteriors with practicals doing the work and a weak sky fill",
    "karma xpu for this one, we're not using cpu",
]
#: Typed right after an edit, each says what was meant.
PUT_RIGHT = [
    "not the key, the fill",
    "i meant the witness cam",
    "cam A",
    "cam_B",
    "Other side. the fill on camera right",
    "chrome trim",
    "green sign",
    "The light it casts, not the lava shader",
    "absorption color was what i meant, could you redo it that way",
]
def _sent(both, line, edited=False):
    """What the artist sees for this line, typed after an edit or after none."""
    both._last_edits = [{"node": "/stage/key", "parm": "exposure", "value": 3, "op": "set_parm"}] if edited else []
    both.said.clear()
    both.built.clear()
    both._send(line)
    return both.said


@pytest.mark.parametrize("line", MISSED)
def test_a_missed_decision_reaches_the_model_and_no_built_in_answer(both, line):
    assert not decisions.read(line).kind, "it is read now: put a line here that it misses"
    assert _sent(both, line) == [NO_MODEL] and not both.built and standing(both) == []


@pytest.mark.parametrize("line", PUT_RIGHT)
def test_a_correction_reaches_the_model_and_no_built_in_answer(both, line):
    assert _sent(both, line, edited=True) == [NO_MODEL] and not both.built and standing(both) == []


def test_no_scene_answer_to_a_line_that_asks_nothing(both):
    assert _sent(both, "the light stays on when i bypass it") == [NO_MODEL]


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("line, card", [
    ("add a camera on the crate, 35mm", "Camera"), ("light rig on the crate with a rim", "Light rig"),
    ("make a red material, rough 0.5", "Material"), ("render frames 1001 to 1010", "Render"),
    ("render frames 1001-1005 at 640x360 with 16 samples", "Render"),
    ("render frames the whole range at half res", "Render"), ("camera on the crate at 50mm", "Camera")])
def test_an_order_still_gets_its_setup(both, line, card, edited):
    said = _sent(both, line, edited)
    assert NO_MODEL not in said and (both.built or card in said[-1])


def test_one_whole_question_still_gets_its_answer(both):
    said = _sent(both, "why did nothing change")
    assert said and NO_MODEL not in said


@pytest.mark.parametrize("line", ["redo that", "undo the last step", "i meant undo the last two steps and redo the first"])
def test_houdinis_own_history_is_still_no_work(both, line):
    assert NO_MODEL not in _sent(both, line, edited=True)


def test_a_request_for_less_light_is_no_decision(both):
    """The brightness offer comes later in _send, so both readers have to leave the line alone, also after an edit."""
    for _ in range(2):
        assert decision_action.take(both, "make the key light dimmer") is None
        assert undo_request.take(both, "make the key light dimmer") is None
        both.build()
    assert standing(both) == []
