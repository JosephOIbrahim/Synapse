""" "No, the other one": the change on the wrong thing goes back before the model does the right one."""
import json
from contextlib import nullcontext
from pathlib import Path

import pytest

from synapse.core import undo_record
from synapse.panel import other_one, undo_request, value_before

from test_first_session_panel import fixture_panel
from test_undo_steps import hou, request_  # noqa: F401
from test_value_before import WROTE, _turn

LINES = [json.loads(line) for line in (Path(__file__).resolve().parent / "data/prompts/other_one_lines.jsonl")
         .read_text(encoding="utf-8").splitlines()]
#: Said plainly, but only the scene shows that it is about the wrong thing.
NOT_READ = {"no. you made the chair shinier. kettle is the one i meant", "ugh thats the chair shadow. kettle one"}
WRONG = "no, the other one"


#: The third set was read once, after ``surely`` was written: 7 of its 25 corrections, none of the 55 others.
@pytest.mark.parametrize("row", [row for row in LINES if row["set"] != "third"], ids=lambda row: row["line"][:50])
def test_which_lines_say_that_the_wrong_thing_was_changed(row):
    assert other_one.corrects(row["line"], row["before"]) is (row["is"] and row["line"] not in NOT_READ)


@pytest.mark.parametrize("line", [
    "the other one too", "do the other one as well", "no, both", "now the other light", "keep that one and do the other one",
    "is the other one brighter?", "no, a bit less", "no, brighter", "i wanted it darker", "i said brighter", "i meant 4",
    "what's wrong with the other light", "wrong direction", "the wrong way round", "not that much", "no thanks", "no", "undo that",
    "make the key warmer, not the rim", "fix the wrong normals on the crate", "", "/check",
])
def test_lines_that_take_nothing_back(line):
    assert not other_one.corrects(line, "make the sphere warmer")


def test_the_refused_name_counts_only_when_it_is_what_was_changed():
    assert other_one.corrects("make the key warmer, not the rim", "warmth on /stage/rim")


@pytest.fixture
def panel(hou, monkeypatch):  # noqa: F811
    monkeypatch.setattr(undo_request, "_hou", lambda: hou)
    made, connection, _ = fixture_panel()
    made._allow_connection.return_value = True
    made._pending_context, made._messages = [], []
    made.light = hou.node("/stage").createNode("null", "one")
    return made


def change(panel, hou, line="make the light brighter", sets="/stage/one", x=4, outside=False, **more):  # noqa: F811
    """One request of the model's that sets a value."""
    request = undo_record.begin(line)
    with nullcontext() if outside else undo_record.panel_call(), undo_record.step("SYNAPSE: set", hou.undos) as step:
        with hou.undos.group(step.label):
            panel.light.setPosition((x, 0))
        step.ran, step.sets, step.words = True, sets, "exposure on /stage/one"
        step.made = more.get("made", ())
    return request


def told(panel):
    return panel._messages[-1]["content"]


def shown(panel):
    return [call.args[0] for call in panel._chat.append_system_message.call_args_list]


def test_the_first_change_goes_back_and_the_model_is_told(panel, hou):  # noqa: F811
    before = tuple(panel.light.position())
    change(panel, hou)
    assert tuple(panel.light.position()) != before
    assert panel._send(WRONG) is True
    assert tuple(panel.light.position()) == before
    assert told(panel).startswith("[Context: SYNAPSE already took back its last change (exposure on /stage/one)")
    assert 'do the request "make the light brighter" there' in told(panel) and told(panel).endswith("\n" + WRONG)
    assert "Took back the last change first: exposure on /stage/one." in shown(panel)


def test_the_old_values_are_not_given_as_the_scenes(panel, hou):  # noqa: F811
    messages = _turn(WROTE, ['- Parameter on /stage/key: exposure is "4.0", was "1.75"'])
    assert value_before.line(messages + [{"role": "user", "content": "[Context: %s x]\nno, the other one" % other_one.TOOK}]) == ""
    said = value_before.line(messages + [{"role": "user", "content": WRONG}])
    assert "exposure is 4.0, before 1.75. If the artist says here that the wrong one was changed, set these back" in said
    assert "wrong one" not in value_before.line(messages + [{"role": "user", "content": "now the other one too"}])


@pytest.mark.parametrize("line", ["now the other one too", "a bit more", "is that the wrong one?"])
def test_any_other_line_leaves_the_change(panel, hou, line):  # noqa: F811
    change(panel, hou)
    panel._send(line)
    assert panel.light.position()[0] == 4 and "took back" not in told(panel)


def test_nothing_goes_back_when_more_than_a_value_was_changed(panel, hou):  # noqa: F811
    change(panel, hou, sets="")
    panel._send(WRONG)
    assert panel.light.position()[0] == 4 and "took back" not in told(panel)


def test_a_request_that_made_a_node_is_left(panel, hou):  # noqa: F811
    change(panel, hou, made=(("/stage/one", None),))
    panel._send(WRONG)
    assert panel.light.position()[0] == 4


def test_an_edit_of_the_artists_is_never_undone(panel, hou):  # noqa: F811
    change(panel, hou)
    hou.node("/stage").createNode("null", "mine")
    panel._send(WRONG)
    assert panel.light.position()[0] == 4 and hou.node("/stage/mine") is not None


def test_a_question_or_a_line_in_between_and_an_older_request_stay(panel, hou):  # noqa: F811
    change(panel, hou)
    undo_record.begin("which light is that?")
    panel._send(WRONG)
    assert panel.light.position()[0] == 4
    undo_record.forget()
    change(panel, hou, x=5)
    undo_record.heard()
    panel._send(WRONG)
    assert panel.light.position()[0] == 5


def test_only_the_last_request_goes_back_and_only_once(panel, hou):  # noqa: F811
    change(panel, hou, x=3)
    change(panel, hou, x=4)
    panel._send(WRONG)
    assert panel.light.position()[0] == 3
    panel._send(WRONG)
    assert panel.light.position()[0] == 3


def test_a_send_that_fails_afterwards_tells_it_again_and_takes_no_second_one(panel, hou):  # noqa: F811
    change(panel, hou, x=3)
    change(panel, hou, x=4)
    panel._on_error = lambda text: None
    panel._start_worker.side_effect = RuntimeError("no")
    assert panel._send(WRONG) is False and panel.light.position()[0] == 3
    panel._start_worker.side_effect = None
    assert panel._send(WRONG) is True
    assert panel.light.position()[0] == 3 and "took back" in told(panel)
    assert panel._other_one is None


def test_a_bare_other_one_may_answer_a_question_of_synapses(panel, hou):  # noqa: F811
    change(panel, hou)
    panel._messages = [{"role": "user", "content": "make the light brighter"},
                       {"role": "assistant", "content": [{"type": "text", "text": "Done. Should I change the rim as well?"}]}]
    panel._send(WRONG)
    assert panel.light.position()[0] == 4
    panel._send("wrong one")
    assert panel.light.position()[0] == 4


def test_a_set_parm_call_is_known_as_one():
    from types import SimpleNamespace

    from synapse.panel.bridge_adapter import _note_step
    for tool, sets in (("houdini_set_parm", "/stage/one"), ("houdini_create_node", ""), ("houdini_execute_python", "")):
        step = undo_record._Step(None, "x")
        step.ran = True
        _note_step(step, tool, {"node": "/stage/one", "parm": "exposure"}, [SimpleNamespace(data={}, success=True)], {})
        assert step.sets == sets


#: Each of these took a change back that the artist wanted, before ``surely`` had to place every word.
@pytest.mark.parametrize("line", [
    "the other one is fine", "the other one looks great", "you moved the key, nice.", "you changed the light, thanks",
    "that's the key, i love it", "that's the one, not bad", "use the other one as reference",
    "i did the wrong one by hand, ignore it", "this is the key light, the fill is next", "no, the old value", "the other one",
    "i wanted the light blue", "make the key warmer, not the rim", "wrong amount", "i said brighter",
    "i meant the one", "is that the wrong one?", "wrong one? no it's right", "the other light is wrong", "not the one i'd pick but ok",
])
def test_a_remark_takes_nothing_back(panel, hou, line):  # noqa: F811
    change(panel, hou)
    panel._send(line)
    assert panel.light.position()[0] == 4


@pytest.mark.parametrize("row", [row for row in LINES if not row["is"]], ids=lambda row: row["line"][:50])
def test_no_other_line_of_any_set_undoes_anything(row):
    assert not other_one.surely(row["line"])


@pytest.mark.parametrize("line", [
    "no, the other one", "No. The other one!", "nope, do the other one", "sorry, i meant the other one", "wrong one", "that's the wrong one",
    "oops, wrong one, sorry", "not that one, the other one", "wrong one, the other one", "the wrong one", "um, wrong one"])
def test_the_bare_line_acts_at_once(panel, hou, line):  # noqa: F811
    before = tuple(panel.light.position())
    change(panel, hou)
    panel._send(line)
    assert tuple(panel.light.position()) == before and other_one.TOOK in told(panel)


#: The model gets these, with the values from before and a sentence that says "if". Nothing goes back by itself.
@pytest.mark.parametrize("line", ["wrong light", "not that one, the rim", "sorry, i meant the rim, not the key", "nope wrong object. the teapot",
                                  "you changed the key. i meant the rim", "not that rim, the one on the crate", "that's not the one i meant",
                                  "not the key. the rim", "on the rim, not the key",
                                  "wait, the other light", "um the other one", "sorry do the other one", "no, the other camera", "nope, the other light"])
def test_a_correction_with_more_in_it_goes_to_the_model(panel, hou, line):  # noqa: F811
    change(panel, hou, line="make the key brighter", sets="/stage/key_light")
    panel._send(line)
    assert panel.light.position()[0] == 4 and "took back" not in told(panel)
    assert other_one.corrects(line, "exposure on /stage/key_light")


REMARKS = [json.loads(line)["line"] for line in (Path(__file__).resolve().parent / "data/prompts/remarks_after_a_change.jsonl")
           .read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("line", ["wrong exposure", "wrong setting", "I meant the exposure", "i asked for the exposure", "we said the client likes it"])
def test_a_line_about_the_same_thing_takes_nothing_back(panel, hou, line):  # noqa: F811
    change(panel, hou, line="set the key exposure to 5", sets="/stage/key_light")
    panel._send(line)
    assert panel.light.position()[0] == 4 and "took back" not in told(panel)


def test_no_everyday_remark_takes_anything_back():
    """Written by somebody who had not seen the reader. Before it took only the bare line, 11 of them undid something."""
    assert len(REMARKS) == 150 and not [line for line in REMARKS if other_one.surely(line)]


def test_a_request_on_two_nodes_is_left_to_the_model(panel, hou):  # noqa: F811
    request = change(panel, hou)
    with undo_record.panel_call(), undo_record.step("SYNAPSE: set", hou.undos) as step, hou.undos.group(step.label):
        panel.light.setPosition((7, 0))
        step.ran, step.sets = True, "/stage/two"
    assert len(request.did) == 2
    panel._send("no, i meant the fill, not the rim")
    assert panel.light.position()[0] == 7


def test_a_command_in_between_keeps_the_change(panel, hou):  # noqa: F811
    change(panel, hou)
    panel._run_report = lambda: True
    assert panel._send("/report") is True
    panel._send("wrong one")
    assert panel.light.position()[0] == 4


def test_a_reworded_line_after_a_failed_send_still_tells_the_state(panel, hou):  # noqa: F811
    change(panel, hou)
    panel._on_error = lambda text: None
    panel._start_worker.side_effect = RuntimeError("no")
    panel._send(WRONG)
    panel._start_worker.side_effect = None
    panel._send("tell me what the fill node does")
    assert "[Context: SYNAPSE already took back its last change (exposure on /stage/one), so that is as it was before]" in told(panel)


@pytest.mark.parametrize("line", ["the other one should stay as it is", "not that bright", "the other one needs it too", "do that to the other one"])
def test_a_wish_is_no_correction(line):
    assert not other_one.surely(line)


@pytest.mark.parametrize("line", ["the wrong one is still on screen in the ref image", "not that warm", "my fault, i changed the wrong one",
                                  "that's the rim i wanted the light on", "if it's not that one tell me"])
def test_words_of_a_correction_in_another_sentence(line):
    assert not other_one.surely(line)


@pytest.mark.parametrize("line", [
    "yes that was the one i meant", "ok that is what i asked for", "the key is the one i meant", "that is what we said", "great, this is the one i meant",
    "you changed the key, not the rim. thats correct", "the key light is what i asked for", "yep, that's the one i meant", "you moved the key, not the rim. looks right",
    "wrong light direction, the angle needs work", "wrong light colour, make it warmer", "perfect. that was the one we meant"])
def test_praise_and_a_wish_about_the_same_thing_undo_nothing(panel, hou, line):  # noqa: F811
    change(panel, hou, line="make the key brighter", sets="/stage/key_light")
    after = tuple(panel.light.position())
    panel._send(line)
    assert tuple(panel.light.position()) == after
