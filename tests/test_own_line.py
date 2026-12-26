"""The panel's note under its own answers is the panel's alone (panel/own_line.py)."""
import json

import pytest

from synapse.panel import dive_words, history_view, own_line, report_action, spatial_action
from tests.test_truth_gate import _emitted, say, turn

OLD = "(Read from the open scene by the panel, with no model call. Later edits are not in it.)"
NOTES = [OLD, dive_words.NOTE, spatial_action.HISTORY_NOTE.strip(), report_action.HISTORY_NOTE.strip()]


def through(text, size):
    out = []
    f = own_line.Filter(out.append)
    for i in range(0, len(text), size):
        f.feed(text[i:i + size])
    f.settle()
    return "".join(out)


@pytest.mark.parametrize("note", NOTES)
@pytest.mark.parametrize("blocks", [False, True])
def test_no_model_is_sent_the_note_and_it_still_knows_the_answer_can_be_old(note, blocks):
    said = "exposure is 3 on /stage/key.\n\n" + note
    content = [{"type": "text", "text": said}] if blocks else said
    chat = [{"role": "user", "content": "what is it?"}, {"role": "assistant", "content": content}, {"role": "user", "content": "and now?"}]
    kept = json.dumps(chat)
    sent = history_view.neutral_endings(chat)
    assert "by the panel" not in json.dumps(sent) and "exposure is 3 on /stage/key." in json.dumps(sent[1])
    assert sent[0]["content"] == "what is it?\n\n" + own_line.READ_THEN and sent[2] == chat[2]
    assert json.dumps(chat) == kept                         # the artist's own chat keeps its note


def test_a_chat_without_the_note_is_sent_as_it_is():
    chat = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "The panel read (some) of it."}]
    assert history_view.neutral_endings(chat) is chat


@pytest.mark.parametrize("text, left", [
    ("It is 0.4.\n\n" + OLD, "It is 0.4."), ("It is 0.4. " + OLD[1:-1] + " Shall I set it?", "It is 0.4. Shall I set it?"),
    ("Read from the open scene by the panel, with no model call", ""), ("A.\n\n*" + OLD[1:-1] + "*\n\nB.", "A.\n\nB."),
    ("Read the wiring (all of it).\n\nread from the open scene, it is 2.  \n", "Read the wiring (all of it).\n\nread from the open scene, it is 2.  \n"),
])
@pytest.mark.parametrize("size", [1, 3, 7, 500])
def test_the_note_is_taken_out_of_streamed_words_and_nothing_else_is(text, left, size):
    assert through(text, size) == own_line.without(text) == left


def test_a_model_that_copies_the_note_is_shown_and_kept_without_it():
    worker, _ = turn(say("The lift is 0.4.\n\n" + OLD), ask="How far does it lift?")
    assert "The lift is 0.4." in _emitted(worker) and "by the panel" not in _emitted(worker) + json.dumps(worker._messages)


@pytest.mark.parametrize("text, left", [
    ("The value answered by the panel with no model call was 0.5. I set it to 2.0.", "The value was 0.5. I set it to 2.0."),
    ("Read from the open scene by the panel, the exposure is 0.5 and the intensity is 2.0", " the exposure is 0.5 and the intensity is 2.0"),
    ("X.\n\n(Read from the open scene by the panel (just now). Later edits are not in it.)", "X.")])
@pytest.mark.parametrize("size", [1, 4, 500])
def test_no_value_is_cut_with_the_note(text, left, size):
    assert through(text, size) == own_line.without(text) == left


def test_a_reply_that_was_the_note_alone_leaves_no_empty_text():
    note, call = {"type": "text", "text": OLD}, {"type": "tool_use", "id": "a", "name": "x", "input": {}}
    assert own_line.without_in([note, call]) == [call]
    assert own_line.without_in([note]) == [{"type": "text", "text": own_line.NOTHING}]
    assert own_line.for_the_model([{"role": "user", "content": "q"}, {"role": "assistant", "content": OLD}])[1]["content"] == own_line.NOTHING
