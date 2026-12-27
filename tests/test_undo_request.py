""" "Undo that" takes back SYNAPSE's last request: all of its steps, and nothing else.

The scene and its undo list are the stand-in of undo_list.py; the calls go the panel's road,
through the bridge and the real handler."""
import dataclasses
import json
import sys
from contextlib import nullcontext
from pathlib import Path

import pytest

from synapse.core import undo_record, undo_words
from synapse.core.protocol import SynapseCommand, SynapseResponse
from synapse.panel import bridge_adapter as adapter
from synapse.panel import organise_hook, undo_request
from synapse.server import network_organise as org
from synapse.sims import setups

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


def test_the_reply_names_the_nodes_first_and_the_tidying_last(hou, ask):  # noqa: F811
    _, home = build(ask)
    assert said(hou)[1].split("\n\n")[0].splitlines()[1:] == [
        "- 4 new nodes: %s with 3 inside it" % home, "- the wire from %s/n0 to %s/n1" % (home, home),
        "- the wire from %s/n1 to %s/n2" % (home, home), "- the box and note around the new nodes"]


def test_no_step_is_left_out_silently(hou, ask):  # noqa: F811
    turn = ask("a lot")
    for i in range(7):
        turn.make("/stage", "null", name="n%d" % i)
    for i in range(8):
        with undo_record.panel_call(), undo_record.step("x", hou.undos) as step, hou.undos.group(step.label):
            step.words = "value %d" % i if i != 2 else ""
            hou.node("/stage/n0").setPosition((i, 1))
    lines = said(hou)[1].split("\n\n")[0].splitlines()
    assert lines[1] == "- 7 new nodes: %s and 2 more beside them" % ", ".join("/stage/n%d" % i for i in range(5))
    assert lines[2:] == ["- value 0", "- value 1", "- value 3", "- value 4", "- value 5", "- and 3 other steps"]


def test_only_what_was_undone_now_is_listed(hou, ask):  # noqa: F811
    turn = ask("two")
    turn.make("/stage", "null", name="one")
    turn.make("/stage", "null", name="two")
    hou.undos.performUndo()
    assert "- 1 new node: /stage/one\n" in said(hou)[1]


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


def test_a_cache_that_may_still_be_written_is_not_undone_and_says_how(hou, ask):  # noqa: F811
    build(ask, "make a cloth sim")
    with hou.undos.group(undo_record.START_CACHE):
        hou.node("/stage").createNode("null", "writer")
    done, text = said(hou)
    assert done.how == undo_record.NEWER and hou.node("/stage/writer")
    assert "stop the cache" in text and "%d times Ctrl+Z" % done.presses in text and text.endswith("Nothing was changed.")
    undo_record.forget()
    text = said(hou)[1]
    assert "stop the cache" in text and "one Ctrl+Z" in text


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
        step.ran = True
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
    assert len(asked) > 390 and len(missed) <= 70, missed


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


# ---- a line that only looks like the order ----------------------------------------------
@pytest.mark.parametrize("line", [
    "where was the light before?", "how was it before?", "was that like before?", "how was the light before",
    "undo that, no wait don't", "undo that, never mind", "undo that - never mind", "undo that? no", "undo that, wait",
    "undo that... actually no, keep it"])
def test_a_question_or_an_order_called_off_is_none(line):
    assert undo_words.read(line, ["put a light over the box"]) is None


def test_no_then_something_new_is_still_the_order():
    assert undo_words.read("undo that. no, make it red", ["make a box"]).rest.endswith("make it red")


def test_cancel_that_answers_the_question_that_waits(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    panel._send("turn off local only")
    panel._send("cancel that")
    assert hou.node("/stage").children() and panel.said[-1] == "Dropped. Nothing was changed."
    panel._send("yes")
    assert panel.local == []


def test_undo_that_also_drops_the_question_that_waits(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    panel._send("turn off local only")
    panel._send("undo that")
    assert not hou.node("/stage").children()
    panel._send("yes")
    assert panel.local == []


@pytest.mark.parametrize("talk, there", [(False, 0), (True, 1)])
def test_cancel_that_means_the_change_only_right_after_it(panel, hou, ask, talk, there):  # noqa: F811
    ask("make a null").make("/stage", "null")
    if talk:
        panel._send("why is my chair so dark?")
    panel._send("ignore that")
    assert len(hou.node("/stage").children()) == there


# ---- the request that is really the last ------------------------------------------------------
def test_a_script_that_left_no_step_is_named_and_the_one_before_takes_a_second_order(hou, ask, monkeypatch):  # noqa: F811
    ask("make a null").make("/stage", "null")
    turn = ask("write the list to disk")
    monkeypatch.setattr(turn.handler, "handle", lambda command: SynapseResponse(id="t", success=True, data={}))
    assert turn.call("houdini_execute_python", "execute_python", code="open('x', 'w')").success
    done = undo_record.take_back(hou.undos)
    text = undo_request.words(done, hou, undo_record.requests(hou.undos)[-1])
    assert done.how == undo_record.NO_STEP and hou.node("/stage").children() and "stay on disk" in text
    assert text.endswith('The change before it was "make a null". Type "undo that" again to take that one back.')
    assert said(hou)[0].how == undo_record.TAKEN and not hou.node("/stage").children()


def test_a_call_that_was_refused_is_not_the_last_change(hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    assert not ask("and one there").call("houdini_create_node", "create_node", parent="/nowhere", type="null").success
    assert '"make a null"' in said(hou)[1]


@pytest.mark.parametrize("parent", ["/obj", "/stage"])
def test_a_change_made_while_undo_was_off_is_the_last_one(hou, ask, parent):  # noqa: F811
    ask("make a null").make("/stage", "null")
    hou.undos.on = False
    ask("and another").call("houdini_create_node", "create_node", parent=parent, type="null", name="two")
    hou.undos.on = True
    done, _ = said(hou)
    assert done.how == undo_record.NO_STEP and done.request.unlisted and hou.node(parent + "/two")


def test_a_farm_job_leaves_no_step(hou, ask, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    ask("make a null").make("/stage", "null")
    ask("send it to the farm")
    monkeypatch.setattr(adapter, "get_bridge", lambda: SimpleNamespace(authorize_external_operation=lambda op: True))
    handler = SimpleNamespace(handle=lambda command: SynapseResponse(id="t", success=True, data={}))
    with undo_record.panel_call():
        adapter.execute_farm_control("synapse_farm_submit", handler, SynapseCommand(id="t", type="farm", payload={}))
    assert said(hou)[0].how == undo_record.NO_STEP and hou.node("/stage").children()


def test_what_the_artist_redid_can_be_taken_back_again(hou, ask):  # noqa: F811
    empty = hou.picture()
    ask("make a null").make("/stage", "null")
    ask("make a camera").make("/stage", "camera")
    said(hou), said(hou)
    hou.undos.performRedo()
    assert '"make a null"' in said(hou)[1] and hou.picture() == empty
    hou.undos.performRedo(), hou.undos.performRedo()
    assert '"make a camera"' in said(hou)[1] and len(hou.node("/stage").children()) == 1


@pytest.mark.parametrize("name", [
    "Change Selection", "Clear Node Selection", "Change selection", "Clear selection", "Clear DopeSheet Selection"])
@pytest.mark.parametrize("when", ["after", "between"])
def test_selecting_a_node_is_not_in_the_way(hou, ask, when, name):  # noqa: F811
    empty = hou.picture()
    turn = ask("make two nulls")
    turn.make("/stage", "null")

    def select():
        with hou.undos.group(name):
            hou.undos.write("", lambda: None, lambda: None)
    if when == "between":
        select()
    turn.make("/stage", "null", name="n2")
    if when == "after":
        select()
    done, text = said(hou)
    assert (done.how, done.steps, done.selecting) == (undo_record.TAKEN, 2, 1) and hou.picture() == empty
    assert "2 steps" in text and "Your selection since then went back too" in text and "3 times for all of it" in text


@pytest.mark.parametrize("name", [
    "hou.ObjNode.setDisplayFlag", "Change Selection 2", "change selection", "Clear Selection", "SYNAPSE: Change Selection",
    "Delete selection", "Move selection", "Clear DopeSheet", ""])
def test_a_step_that_only_sounds_like_selecting_is_in_the_way(hou, ask, name):  # noqa: F811
    ask("make a null").make("/stage", "null")
    with hou.undos.group(name):
        hou.undos.write("", lambda: None, lambda: None)
    done, _ = said(hou)
    assert (done.how, done.label) == (undo_record.NEWER, name) and hou.node("/stage").children()


def test_an_edit_among_selections_is_still_in_the_way(hou, ask):  # noqa: F811
    mine = hou.node("/obj").createNode("geo", "mine")
    ask("make a null").make("/stage", "null")
    mine.setPosition((9, 9))
    with hou.undos.group("Change Selection"):
        hou.undos.write("", lambda: None, lambda: None)
    before = hou.picture()
    assert said(hou)[0].how == undo_record.NEWER and hou.picture() == before


def test_an_old_node_that_has_its_name_back_is_not_left_over(hou, ask):  # noqa: F811
    old = hou.node("/stage").createNode("null", "key")
    turn = ask("replace the key")
    old_id = old.sessionId()
    with undo_record.panel_call(), undo_record.step("delete", hou.undos) as step, hou.undos.group(step.label):
        old.destroy()
    turn.make("/stage", "null", name="key")
    text = said(hou)[1]
    assert hou.node("/stage/key").sessionId() == old_id and "Still there" not in text


def test_another_scene_starts_empty_and_the_running_request_goes_on(hou, ask):  # noqa: F811
    for name in ("one", "two"):
        ask("make " + name).make("/stage", "null", name=name)
    turn = ask("open the other scene and add a null")
    turn.make("/stage", "null", name="three")
    hou.hipFile.clear()
    undo_record.new_scene()
    empty = hou.picture()
    assert undo_record.requests(hou.undos) == []
    turn.make("/stage", "null")
    assert said(hou)[0].steps == 1 and hou.picture() == empty


@pytest.mark.parametrize("in_view", [True, False])
def test_a_change_asked_in_another_panel_is_left_to_that_panel(panel, hou, ask, in_view):  # noqa: F811
    class Other:
        def isVisible(self):
            return in_view
    other = Other()
    ask("make a null").make("/stage", "null")
    import weakref
    undo_record.requests()[-1].panel = weakref.ref(other)
    panel._send("undo that")
    assert bool(hou.node("/stage").children()) is in_view and ("another SYNAPSE panel" in panel.said[-1]) is in_view


def test_an_edit_of_the_panel_holds_the_slot_until_it_is_done(panel, monkeypatch):  # noqa: F811
    """So no request can begin meanwhile and get the edit's step."""
    from synapse.host.panel_workers import active_workers
    from synapse.panel import prompt_drive
    waits = []
    panel._spatial_launch, panel._spatial_run_on_main = waits.append, lambda f: f()
    assert prompt_drive._edit(panel, lambda: ({}, None), lambda result, error: ("ok", ""), "key to 2", {}) is True
    assert active_workers.reserve() is None
    waits.pop()()
    free = active_workers.reserve()
    assert free is not None
    active_workers.release_reservation(free)


# ---- nobody but the artist ------------------------------------------------------------------------
@pytest.mark.parametrize("tool, kind", [("houdini_undo", "undo"), ("houdini_redo", "redo"), ("houdini_execute_python", "execute_python")])
@pytest.mark.parametrize("outside", [True, False])
def test_the_model_and_outside_programs_are_refused_as_ever(hou, ask, tool, kind, outside):  # noqa: F811
    turn = ask("undo that undo that undo that")
    turn.make("/stage", "null")
    got = turn.call(tool, kind, outside=outside, code="hou.undos.performUndo()  # undo that")
    assert not got.success and hou.node("/stage").children() and len(hou.undos.undoLabels()) == 1


def test_a_reply_of_the_model_that_says_it_changes_nothing(panel, hou, ask):  # noqa: F811
    """Only ``_send``, what the artist types, reads the line. The words in a reply are words."""
    ask("make a null").make("/stage", "null")
    panel._messages.append({"role": "assistant", "content": "undo that\nundo that\nType: undo that"})
    panel._send("why is my chair so dark?")
    assert hou.node("/stage").children()


def test_a_line_written_for_the_model_is_no_order(panel, hou, ask):  # noqa: F811
    ask("make a null").make("/stage", "null")
    panel._send("undo that", to_model=True)
    assert hou.node("/stage").children()


# ---- the probe for Houdini -------------------------------------------------------------------------
def test_the_probe_finds_the_stand_in_as_expected(hou, request_, monkeypatch, tmp_path):  # noqa: F811
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "undo_that_probe", Path(__file__).resolve().parents[1] / "scripts/undo_that_probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)

    def select(node, *_, **__):
        with hou.undos.group("Change Selection"):
            hou.undos.write("", lambda: None, lambda: None)

    def current(node, *_, **__):                # the three steps that 22.0.508 leaves
        for name in ("Change Selection", "Clear Node Selection"):
            with hou.undos.group(name):
                hou.undos.write("", lambda: None, lambda: None)
    kind = type(hou.node("/obj"))
    for name, does in (("setSelected", select), ("setCurrent", current), ("setDisplayFlag", lambda *_: None)):
        monkeypatch.setattr(kind, name, does, raising=False)
    hou.setFrame = lambda frame: None
    hou.hipFile.save, hou.hipFile.load = lambda path: None, lambda path, **_: hou.hipFile.clear()
    seen = {name: function(hou, tmp_path) for name, _, function in probe.CHECKS}
    assert len(seen) == 12 and {name: said for name, (said, right) in seen.items() if not right} == {}


# ---- what the panel builds itself, without a tool call ------------------------------
@pytest.fixture
def pile(panel, hou, monkeypatch):  # noqa: F811
    """The small simulation, with a stand-in for its network."""
    monkeypatch.setitem(sys.modules, "hou", hou)
    monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_: fn())
    panel._spatial_launch, panel._spatial_run_on_main = (lambda work: work()), (lambda fn: fn())
    monkeypatch.setattr(setups, "arrange_children", lambda home: None)
    monkeypatch.setattr(setups, "place_node", lambda home: None)
    monkeypatch.setattr(hou, "frame", lambda: 1, raising=False)
    for flag in ("setDisplayFlag", "setRenderFlag"):
        monkeypatch.setattr(type(hou.node("/obj")), flag, lambda node, on: None, raising=False)
    monkeypatch.setitem(setups.SETUPS, "sand_pile", ("Sand pile", lambda home, hou_module: {
        "sim_node": home.createNode("null", "solver").path()}, "A block of sand falls."))
    monkeypatch.setattr(setups.recipes, "cache_sim_versioned", lambda sim, **_: {
        "cache_node": sim.parent().createNode("null", "cache").path()})


def test_a_small_simulation_goes_back_as_one_step(panel, hou, ask, pile):  # noqa: F811
    ask("make a null").make("/stage", "null")
    panel._send("make a sand pile")
    assert hou.node("/obj/sand_pile"), panel.said[-1]
    panel._send("undo that")
    assert hou.node("/obj/sand_pile") is None and hou.node("/stage").children(), panel.said[-1]
    assert panel.said[-1].startswith('Took back "make a sand pile": 1 step.') and "sand_pile" in panel.said[-1]


@pytest.mark.parametrize("line, made", [("make a cloth sim", "cloth_test"), ("make a smoke test", "smoke_test"),
                                        ("make a fire test", "fire_test")])
def test_cloth_smoke_and_fire_go_back_as_one_step(panel, hou, ask, pile, monkeypatch, line, made):  # noqa: F811
    from synapse.sims import cloth, fire, pyro

    def node(home, name):
        return home.createNode("null", name)
    for module in (cloth, pyro):
        for name in ("arrange_children", "place_node"):
            monkeypatch.setattr(module, name, lambda home: None)
        monkeypatch.setattr(module, "_frames", lambda _hou: (1, 48))
    monkeypatch.setattr(type(hou.node("/obj")), "setUserData", lambda *_a: None, raising=False)
    monkeypatch.setattr(cloth, "_test_scene", lambda home, rec, _hou: (node(home, "cloth"), node(home, "ball")))
    monkeypatch.setattr(cloth, "_simulate", lambda sheet, *_a: (sheet, node(sheet.parent(), "solver"), 0.01))
    monkeypatch.setattr(pyro, "_ring", lambda home, rec, _hou: node(home, "ring"))
    for module, kind in ((pyro, "SMOKE"), (fire, "FIRE")):
        monkeypatch.setattr(module, kind, dataclasses.replace(
            getattr(module, kind), volumes=lambda ring, *_a: (ring, node(ring.parent(), "volumes")),
            solver=lambda volumes, *_a: node(volumes.parent(), "solver"), look=lambda cache, *_a: node(cache.parent(), "look")))
    ask("make a null").make("/stage", "null")
    panel._send(line)
    assert hou.node("/obj/" + made), panel.said[-1]
    panel._send("undo that")
    assert hou.node("/obj/" + made) is None and hou.node("/stage").children(), panel.said[-1]
    assert panel.said[-1].startswith('Took back "%s": 1 step.' % line)


@pytest.mark.parametrize("line", ["make a glass", "cut and bevel these"])
def test_a_model_goes_back_as_one_step(panel, hou, ask, pile, monkeypatch, line):  # noqa: F811
    from synapse.model import setups as model
    for name in ("arrange_children", "place_node", "check_output"):
        monkeypatch.setattr(model, name, lambda *_a: None)
    for name in ("_plan_vessel", "_plan_cut", "_face_outwards", "_edges_found"):
        monkeypatch.setattr(model, name, lambda *_a: {})
    for name in ("_vessel", "_cut_and_bevel"):
        monkeypatch.setattr(model, name, lambda home, _hou, _plan: {"out": home.createNode("null", "OUT").path()})
    monkeypatch.setattr(model, "words", lambda *_a: "Built.")
    monkeypatch.setattr(hou, "selectedNodes", lambda: (), raising=False)
    ask("make a null").make("/stage", "null")
    before = hou.node("/obj").children()
    panel._send(line)
    assert len(hou.node("/obj").children()) == len(before) + 1, panel.said[-1]
    panel._send("undo that")
    assert hou.node("/obj").children() == before and hou.node("/stage").children(), panel.said[-1]
    assert panel.said[-1].startswith('Took back "%s": 1 step.' % line)


def test_a_simulation_that_failed_does_not_hand_over_the_request_before(panel, hou, ask, pile, monkeypatch):  # noqa: F811
    ask("make a null").make("/stage", "null")

    def fails(*_a, **_k):
        raise RuntimeError("no such node type")
    monkeypatch.setattr(setups.recipes, "cache_sim_versioned", fails)
    panel._send("make a sand pile")
    assert hou.node("/obj/sand_pile") is None
    panel._send("undo that")
    assert hou.node("/stage").children(), panel.said[-1]


def test_a_step_from_its_buttons_is_named_when_there_is_no_request(panel, hou, ask):  # noqa: F811
    with hou.undos.group("SYNAPSE: Flow: Top down"):
        hou.node("/stage").createNode("null", "moved")
    panel._send("undo that")
    assert hou.node("/stage/moved") and "Flow: Top down" in panel.said[-1] and "One Ctrl+Z" in panel.said[-1]


# ---- the name in the reply is the request that made the step ------------------------
def _in_one_group(hou, mark, make):  # noqa: F811
    with undo_record.build(mark, hou.undos) as step:
        node = make()
        step.made = undo_record.ids(node)
    return node


def test_a_file_cache_typed_after_another_request_has_its_own_name(panel, hou, ask, pile, monkeypatch):  # noqa: F811
    from synapse.panel import prompt_drive
    from synapse.sims import first_cache
    ask("make a null").make("/stage", "null")

    def add(path, _hou):
        node = _in_one_group(hou, "SYNAPSE: File Cache", lambda: hou.node("/obj").createNode("null", "cache"))
        return {"cache": node.path(), "sim": path, "frames": (1, 48), "kind": "File Cache"}
    monkeypatch.setattr(first_cache, "add", add)
    prompt_drive.ask(panel, prompt_drive.Question("cache_add", {"node": "/obj/plume"}, line="cache the sim"), "Add one?")
    panel._send("yes")
    assert hou.node("/obj/cache"), panel.said[-1]
    panel._send("undo that")
    assert panel.said[-1].startswith('Took back "cache the sim": 1 step.'), panel.said[-1]
    assert hou.node("/obj/cache") is None and hou.node("/stage").children()


def test_a_setup_that_waited_for_a_yes_is_named_by_what_was_asked(panel, hou, ask, pile):  # noqa: F811
    from synapse.panel import prompt_drive
    ask("make a null").make("/stage", "null")
    prompt_drive.ask(panel, prompt_drive.Question("sim_setup", {"which": "sand_pile"}, line="drop some sand in here"), "Build it?")
    panel._send("yes")
    assert hou.node("/obj/sand_pile"), panel.said[-1]
    panel._send("undo that")
    assert panel.said[-1].startswith('Took back "drop some sand in here": 1 step.'), panel.said[-1]
    panel._send("make a sand pile")                 # typed out: its own line again
    panel._send("undo that")
    assert panel.said[-1].startswith('Took back "make a sand pile": 1 step.'), panel.said[-1]


@pytest.mark.parametrize("action, values, asked", [
    ("network_insert", {"saved": "Key"}, "put my key network in"),
    ("cache_mode", {"node": "/obj/fc", "mode": "auto"}, "make this cache automatic")])
def test_a_saved_network_and_the_cache_mode_can_be_taken_back(panel, hou, ask, pile, monkeypatch, action, values, asked):  # noqa: F811
    from synapse.panel import prompt_drive, prompt_saved
    from synapse.sims import cache_control
    ask("make a null").make("/stage", "null")

    def edit(*_a, **_k):                            # as both do it: a step, not a request of their own
        with undo_record.step("SYNAPSE: edit", hou.undos) as step, hou.undos.group(step.label):
            step.ran = True
            hou.node("/obj").createNode("null", "new")
        return "Done."
    monkeypatch.setattr(prompt_saved, "do", edit)
    monkeypatch.setattr(cache_control, "set_mode", lambda *a: {"says": edit()})
    monkeypatch.setattr(prompt_drive, "_show", lambda panel, q: prompt_drive.ask(panel, q, "Sure?"))
    prompt_drive.ask(panel, prompt_drive.Question(action, values, line=asked), "Sure?")
    panel._send("yes")
    assert hou.node("/obj/new") and panel.said[-1] == "Done."
    panel._send("undo that")
    assert panel.said[-1].startswith('Took back "%s": 1 step.' % asked), panel.said[-1]
    assert hou.node("/obj/new") is None and hou.node("/stage").children()


def test_an_edit_made_at_once_waits_for_the_shared_slot(panel, hou, ask):  # noqa: F811
    from synapse.host.panel_workers import active_workers
    from synapse.panel import prompt_drive, recipe_action
    running = ask("a build that still runs")
    slot = active_workers.reserve()
    try:
        assert prompt_drive._at_once(panel, "cache the sim", lambda: pytest.fail("ran")) is False
    finally:
        active_workers.release_reservation(slot)
    assert panel.said[-1] == recipe_action.BUSY and undo_record.latest() is running.record

    def fails():
        raise RuntimeError("no")
    with pytest.raises(RuntimeError):
        prompt_drive._at_once(panel, "cache the sim", fails)
    assert not active_workers                       # free again


def test_a_new_scene_forgets_a_request_that_has_ended(hou, ask):  # noqa: F811
    ask("light the hall").make("/stage", "null")
    hou.hipFile.clear()
    undo_record.new_scene(running=False)
    with undo_record.build("SYNAPSE: made without a request", hou.undos):
        hou.node("/stage").createNode("null", "later")
    assert undo_record.latest() is None and undo_record.requests(hou.undos) == []


@pytest.mark.parametrize("own", [False, True])
def test_file_new_forgets_the_last_request_unless_its_own_step_opened_the_scene(panel, monkeypatch, own):  # noqa: F811
    import types
    from synapse.core import scene_tie
    told, kinds = [], types.SimpleNamespace(AfterClear="clear", AfterLoad="load")
    monkeypatch.setitem(sys.modules, "hou", types.SimpleNamespace(
        hipFileEventType=kinds, hipFile=types.SimpleNamespace(path=lambda: "/shots/a.hip")))
    monkeypatch.setattr(undo_record, "new_scene", lambda running=True: told.append(running))
    with scene_tie.during(scene_tie.Tie() if own else None):
        panel._on_hip_event("clear")
    assert told == [own]
