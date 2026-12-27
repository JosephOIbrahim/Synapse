"""A pure question changes nothing (panel/read_first.py). What must still go through: "undo that",
taking back a decision, and a write that sets one part of a value."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from synapse.core import undo_record
from synapse.panel import decision_action, read_first, undo_request
from test_decisions_said import standing, studio  # noqa: F401 -- fixture
from test_prompt_panel import panel  # noqa: F401 -- fixture
from test_undo_or_decision import both  # noqa: F401 -- fixture

ORDERS = [row["line"] for row in map(json.loads, (Path(__file__).resolve().parent / "data/prompts/take_back_lines.jsonl")
          .read_text(encoding="utf-8").splitlines()) if row["want"].startswith("take")]


def worker(line):
    made = SimpleNamespace(_asked=lambda: line)
    read_first.begin(made)
    return made


@pytest.mark.parametrize("line", [
    "undo that", "undo that?", "can you undo that?", "could you take that back?", "would you undo the last thing?",
    "can you take back that decision?", "take back the decision about the key?", "is there a way to undo that?",
    "set the X size to 4", "I'd like the Z size at 4", "can you set the x size to 2?", "could the Z size be 4?",
    "what's the Z size? set it to 4", "make the box twice as wide?"])
def test_an_order_with_a_question_mark_still_changes_the_scene(line):
    assert not read_first.refuses(worker(line), "houdini_set_parm", {"node": "/obj/box", "parm": "size", "value": [1, 3, 4]})


def test_no_take_back_order_reads_as_a_question():
    assert len(ORDERS) > 20 and [line for line in ORDERS if read_first.only_asks(line)] == []


@pytest.mark.parametrize("line", ["undo that", "undo that?", "can you undo that?"])
def test_undo_that_after_a_question_takes_back_the_change_before_it(both, line):  # noqa: F811
    both.build()
    question = "what is the size of the box?"
    assert decision_action.take(both, question) is None and undo_request.take(both, question) is None
    assert read_first.refuses(worker(question), "houdini_set_parm", {})
    both._send(line)
    assert both.boxes == [], both.said[-1]


def test_a_decision_is_taken_back_with_a_question_mark(both):  # noqa: F811
    both._send("the key stays at 5.5")
    assert len(standing(both)) == 1
    both._send("can you undo that?")
    assert standing(both) == [], both.said[-1]
    undo_record.forget()
