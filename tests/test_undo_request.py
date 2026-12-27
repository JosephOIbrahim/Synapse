""" "Undo that" takes back SYNAPSE's last request: all of its steps, and nothing else.

The scene and its undo list are the stand-in of undo_list.py; the calls go the panel's road,
through the bridge and the real handler."""
import json
from contextlib import nullcontext
from pathlib import Path

import pytest

from synapse.core import undo_record, undo_words
from synapse.core.protocol import SynapseCommand
from synapse.panel import bridge_adapter as adapter
from synapse.panel import organise_hook, undo_request
from synapse.server import network_organise as org

from test_prompt_panel import panel  # noqa: F401
from test_undo_steps import hou, request_  # noqa: F401

LINES = [json.loads(line) for line in (Path(__file__).resolve().parent / "data/prompts/take_back_lines.jsonl")
         .read_text(encoding="utf-8").splitlines()]


@pytest.fixture(autouse=True)
def fresh():
    undo_record.forget()
    yield
    undo_record.forget()


class Asked:
    """One typed request: its calls, then the tidy that ends the turn."""

    def __init__(self, hou, handler, line):
        self.hou, self.handler, self.made = hou, handler, []
        self.record = undo_record.begin(line)

    def call(self, tool, kind, outside=False, **payload):
        with nullcontext() if outside else undo_record.panel_call():
            return adapter.execute_through_bridge(tool, self.handler, SynapseCommand(id="t", type=kind, payload=payload))

    def make(self, parent, kind, **more):
        got = self.call("houdini_create_node", "create_node", parent=parent, type=kind, **more)
        assert got.success, got.error
        self.made.append(got.data["path"])
        return got.data["path"]

    def end(self):
        organise_hook.organise_after_turn({"made": self.made}, self.hou, enabled=True,
                                          studio_map=org.default_studio_map(), direction="vertical")


@pytest.fixture
def ask(hou, request_, monkeypatch):  # noqa: F811
    handler = request_().handler
    monkeypatch.setattr(undo_request, "_hou", lambda: hou)
    return lambda line: Asked(hou, handler, line)


def build(ask, line="build me a small chain"):
    turn = ask(line)
    home = turn.make("/obj", "geo")
    made = [turn.make(home, "null", name="n%d" % i) for i in range(3)]
    for source, target in zip(made, made[1:]):
        assert turn.call("houdini_connect_nodes", "connect_nodes", source=source, target=target).success
    turn.end()
    return turn, home


def said(hou):  # noqa: F811
    done = undo_record.take_back(hou.undos)
    return done, undo_request.words(done, hou)


# ---- the whole request, and what is said ---------------------------------------
def test_a_build_over_several_calls_and_its_tidy_go_back_in_one_go(hou, ask):  # noqa: F811
    empty = hou.picture()
    turn, home = build(ask)
    assert len(turn.record.steps) == len(hou.undos.undoLabels()) == 7
    done, text = said(hou)
    assert hou.picture() == empty and hou.undos.undoLabels() == ()
    assert done.how == undo_record.TAKEN and text.startswith('Took back "build me a small chain": 7 steps.')
    assert "the box and note around the new nodes" in text and "7 times for all of it" in text
    assert "Still there" not in text


def test_the_next_order_takes_the_request_before(hou, ask):  # noqa: F811
    empty = hou.picture()
    ask("make a null").make("/stage", "null")
    one = hou.picture()
    ask("and a camera").make("/stage", "camera")
    assert '"and a camera"' in said(hou)[1] and hou.picture() == one
    assert '"make a null"' in said(hou)[1] and hou.picture() == empty
    assert "changed nothing here that it could take back" in said(hou)[1]


def test_a_question_in_between_is_not_the_last_request(hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    ask("what is a null?")
    assert '"make a null"' in said(hou)[1] and not hou.node("/stage").children()


# ---- the three hard cases ------------------------------------------------------
def test_a_request_that_fails_halfway_goes_back_as_far_as_it_came(hou, ask):  # noqa: F811
    empty = hou.picture()
    turn = ask("make two things")
    turn.make("/stage", "null")
    assert not turn.call("houdini_create_node", "create_node", parent="/nowhere", type="null").success
    done, _ = said(hou)
    assert done.how == undo_record.TAKEN and done.steps == 1 and hou.picture() == empty


@pytest.mark.parametrize("when", ["after", "between"])
def test_an_edit_of_the_artist_is_never_undone(hou, ask, when):  # noqa: F811
    mine = hou.node("/obj").createNode("geo", "mine")
    turn = ask("make two nulls")
    turn.make("/stage", "null")
    if when == "after":
        turn.make("/stage", "null", name="n2")
    mine.setPosition((9, 9))
    if when == "between":
        turn.make("/stage", "null", name="n2")
    before, labels = hou.picture(), hou.undos.undoLabels()
    done, text = said(hou)
    assert done.how == (undo_record.NEWER if when == "after" else undo_record.BETWEEN) and done.presses == 3
    assert hou.picture() == before and hou.undos.undoLabels() == labels and not hou.undos.redoLabels()
    assert '"Change"' in text and "3 times Ctrl+Z" in text and text.endswith("Nothing was changed.")


def test_an_edit_before_the_request_stays(hou, ask):  # noqa: F811
    hou.node("/obj").createNode("geo", "mine")
    before = hou.picture()
    ask("make a null").make("/stage", "null")
    said(hou)
    assert hou.picture() == before


# ---- whose step it is ----------------------------------------------------------
def test_a_step_with_the_same_words_from_an_outside_program_is_not_ours(hou, ask):  # noqa: F811
    turn = ask("make a null")
    turn.make("/stage", "null")
    assert turn.call("houdini_create_node", "create_node", outside=True, parent="/stage", type="null").success
    ours, theirs = reversed(hou.undos.undoLabels())
    assert undo_record.plain(ours) == theirs
    assert said(hou)[0].how == undo_record.NEWER and len(hou.node("/stage").children()) == 2


def test_the_mark_holds_no_word_of_the_request(hou, ask):  # noqa: F811
    ask("a null for Zorblax").make("/stage", "null")
    assert "Zorblax" not in str(hou.undos.undoLabels()) and "Zorblax" not in str(hou.picture())


def test_outside_a_request_the_labels_are_as_ever(hou, ask):  # noqa: F811
    turn = ask("x")
    undo_record.forget()
    turn.make("/stage", "null")
    assert hou.undos.undoLabels()[0] == undo_record.plain(hou.undos.undoLabels()[0])


# ---- when the list isn't as the request left it -----------------------------------
def test_what_the_artist_already_undid_is_counted(hou, ask):  # noqa: F811
    empty = hou.picture()
    build(ask)
    hou.undos.performUndo()
    hou.undos.performUndo()
    done, text = said(hou)
    assert (done.steps, done.earlier) == (5, 2) and "already undone the other 2 steps" in text and hou.picture() == empty


def test_all_undone_by_hand_does_not_reach_the_request_before(hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    ask("make a camera").make("/stage", "camera")
    hou.undos.performUndo()
    done, text = said(hou)
    assert done.how == undo_record.GONE and "undone already" in text and len(hou.node("/stage").children()) == 1


def test_a_request_whose_oldest_step_fell_off_the_list_is_left_alone(hou, ask):  # noqa: F811
    build(ask)
    del hou.undos._undo[0]
    before = hou.picture()
    assert said(hou)[0].how == undo_record.CUT and hou.picture() == before


def test_undo_switched_off(hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    hou.undos.on = False
    assert said(hou)[0].how == undo_record.OFF and hou.node("/stage").children()


@pytest.mark.parametrize("fails", ["raises", "does nothing"])
def test_a_step_houdini_refuses_stops_it_and_is_told(hou, ask, monkeypatch, fails):  # noqa: F811
    build(ask)
    real, calls = hou.undos.performUndo, []

    def undo():
        calls.append(1)
        if len(calls) == 3:
            if fails == "raises":
                raise RuntimeError("no")
            return
        real()
    monkeypatch.setattr(hou.undos, "performUndo", undo, raising=False)
    done, text = said(hou)
    assert done.how == undo_record.STOPPED and done.steps == 2 and len(calls) == 3 and "2 of 7 steps" in text
    monkeypatch.undo()
    assert undo_record.take_back(hou.undos).steps == 5           # the rest can still go


def test_a_request_with_no_step_does_not_hand_over_the_one_before(hou, ask, monkeypatch):  # noqa: F811
    ask("make a null").make("/stage", "null")
    turn = ask("write it to disk")
    with undo_record.panel_call(), undo_record.step("render", hou.undos) as step:
        step.wrote = True
    assert turn.record.silent
    assert said(hou)[0].how == undo_record.NO_STEP and hou.node("/stage").children()


# ---- the line -----------------------------------------------------------------------
def reading(row):
    order = undo_words.read(row["line"], row["before"])
    if order is None or order.everything and len(row["before"]) > 1:
        return "not_take"
    return "take_rest" if order.rest else "take"


def test_no_line_that_asks_for_something_else_takes_a_request_back():
    assert [r["line"] for r in LINES if r["want"] == "not_take" and reading(r) != "not_take"] == []


def test_most_ways_to_say_it_are_understood():
    """Sealed by writers who saw no code, before each round. A missed one changes nothing: it is
    answered with what to type, or goes to the model, which can't undo."""
    asked = [r for r in LINES if r["want"] == "take"]
    missed = [r["line"] for r in asked if reading(r) == "not_take"]
    assert len(asked) > 350 and len(missed) <= 56, missed


@pytest.mark.parametrize("line, rest", [
    ("undo that and make it 0.4 instead", "make it 0.4 instead"),
    ("Undo that. Then make the Colour  RED", "make the Colour  RED"),
    ("oops undo, I meant colour the floor green", "I meant colour the floor green")])
def test_the_second_half_is_kept_as_typed(line, rest):
    assert undo_words.read(line, ["make a box"]).rest == rest


@pytest.mark.parametrize("line", ["undo that " + "and then " * 400, "undo " * 900, "that " * 4000 + "undo", "a" * 20000 + " undo"])
def test_a_long_line_is_read_at_once(line):
    from time import perf_counter
    start = perf_counter()
    undo_words.read(line, ["make a box"])
    assert perf_counter() - start < 1


# ---- in the panel -------------------------------------------------------------------
def test_typed_in_the_panel(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    assert panel._send("undo that") is True
    assert panel.said[-1].startswith('Took back "make a null": 1 step.') and not hou.node("/stage").children()
    assert panel._messages[-2]["content"] == "undo that" and "Took back" in panel._messages[-1]["content"]


def test_the_rest_of_the_line_waits_in_the_box(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    panel._input.setPlainText("undo that and make a camera")
    panel._on_submit()
    assert panel._input.toPlainText() == "make a camera" and "Press Send for it" in panel.said[-1]
    panel._input.setPlainText("is there undo?")
    panel._on_submit()
    assert panel._input.toPlainText() == ""


def test_everything_is_not_guessed_at(panel, hou, ask):  # noqa: F811
    for name in ("one", "two"):
        ask("make " + name).make("/stage", "null", name=name)
    panel._send("undo everything")
    assert "made changes for 2 of yours" in panel.said[-1] and len(hou.node("/stage").children()) == 2


def test_an_order_it_cannot_place_says_what_to_type(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    assert panel._send("undo the last three steps") is False
    assert 'type "undo that"' in panel.said[-1] and hou.node("/stage").children()


def test_a_running_build_is_not_undone(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    panel._spatial_running = True
    assert panel._send("undo that") is False
    assert hou.node("/stage").children()
    panel._spatial_running = False
