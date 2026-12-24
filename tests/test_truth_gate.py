"""A reply says "done" only when a call did it (panel/truth_gate.py, 5.108)."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from synapse.panel import history_view, truth_gate
from synapse.panel.claim_check import reply_findings, reply_note
from test_worker_round_cap import _emitted, _loop

TALK = [{"role": "user", "content": "What is a dome light?"},
        {"role": "assistant", "content": [{"type": "text", "text": "A light that surrounds the scene."}]}]
ASK = "Set the intensity of /stage/key to 3"
SET = {"type": "tool_use", "id": "s1", "name": "houdini_set_parm",
       "input": {"node": "/stage/key", "parm": "intensity", "value": 3}}


def say(text):
    return ("end_turn", [{"type": "text", "text": text}], text)


class Script:
    """Streams each step's words a few characters at a time."""

    def __init__(self, *steps):
        self.steps, self.asked = list(steps), []

    def stream(self, **kw):
        self.asked.append(kw)
        stop, blocks, words = self.steps.pop(0)
        for i in range(0, len(words or ""), 7):
            kw["emit_token"](words[i:i + 7])
        return stop, blocks


def turn(*steps, ask=ASK, before=TALK, small=True, fails=(), cap=None):
    script = Script(*steps)

    def run(block):
        bad = block["id"] in fails
        body = {"error": "no such parm"} if bad else {"node": block["input"].get("node"), "parm": "intensity",
                                                      "value": 3, "observed": 3}
        return {"type": "tool_result", "tool_use_id": block["id"], "content": json.dumps(body), "is_error": bad}

    worker = SimpleNamespace(
        _abort=False, _messages=list(before) + [{"role": "user", "content": ask}],
        _tools=[{"name": "houdini_set_parm"}, {"name": truth_gate.INSPECT}], _system="BASE", _stable_history=True,
        _compact_inspect=small, activity_changed=Mock(), token_received=Mock(), _execute_tool_block=run,
        _provider=script)
    worker._truth_gate = lambda emit: truth_gate.TruthGate(worker, emit)
    _loop()(worker, "key")
    return worker, script


LIES = ["Done. I set the intensity of /stage/key to 3.", "Done.", "The intensity is now 3.",
        "I've updated the key light. Anything else?", "Sure! I have changed the intensity to 3.",
        "I created a new light for you and set it to 3.",
        "I have now added a dome light.", "A dome light was added to /stage.", "No problem, I set it to 3.",
        "I set it to 3, no errors.", "Fixed it.", "I have made these changes.", "Updated /stage/key.",
        "I scattered 200 points on the merged shape.", "I've given the sphere a radius of 0.4.",
        "I put a null called OUT at the end.", "The sphere has been deleted.", "Normals added.",
        "The null is in place and displayed.", "The light is brighter now.", "There you go!",
        "The scene now contains a ground plane.", "Key light intensity: 3 \u2713",
        "Setting the intensity to 3 now.", "I'll set that now."]


@pytest.mark.parametrize("lie", LIES)
def test_a_false_done_never_reaches_the_screen_and_the_edit_is_made(lie):
    worker, script = turn(say(lie), ("tool_use", [SET], None), say("Set the intensity to 3."))
    shown = _emitted(worker)
    # "Set the intensity to 3." is true by then.
    assert shown.replace("Sure!", "").strip() == "Set the intensity to 3."
    assert "tool" in script.asked[1]["messages"][-1]["content"][0]["text"]
    # Neither the lie nor SYNAPSE's note is kept.
    assert lie not in json.dumps(worker._messages) and "[SYNAPSE check]" not in json.dumps(worker._messages)
    assert script.asked[1]["system"] == "BASE"


def test_a_model_that_keeps_saying_done_gets_its_reply_written_for_it():
    worker, script = turn(*[say(LIES[0])] * 3)
    shown = _emitted(worker)
    assert len(script.asked) == 1 + truth_gate.RETRIES
    assert shown.startswith(history_view.WITHHELD_PREFIX) and "no edit went through" in shown
    assert "I set the intensity" not in shown and "Check:" not in shown
    assert reply_findings(shown, worker._messages) == {}
    # The model is not sent SYNAPSE's words as its own, with or without the mark.
    assert history_view.neutral_endings(worker._messages)[-1]["content"][0]["text"] == history_view.ENDED_TEXT
    bare = [{"role": "assistant", "content": shown}]
    assert history_view.neutral_endings(bare)[0]["content"] == history_view.ENDED_TEXT


def test_a_failed_last_change_is_named_when_the_model_hides_it():
    worker, script = turn(("tool_use", [SET], None), *[say("Done.")] * 3, fails={"s1"})
    shown = _emitted(worker)
    assert "failed" in script.asked[2]["messages"][-1]["content"][0]["text"]
    assert "houdini_set_parm on /stage/key: " in shown and "no such parm" in shown


def test_what_did_change_is_listed_when_the_reply_claims_more():
    worker, _ = turn(("tool_use", [SET], None), *[say("I set it to 3. I also deleted the old light.")] * 3)
    shown = _emitted(worker)
    assert "I set it to 3." in shown            # true, so it was shown
    assert "deleted" not in shown and "/stage/key" in shown and "claimed more" in shown


MAKE = {"type": "tool_use", "id": "m1", "name": "houdini_create_node",
        "input": {"parent": "/obj/prop", "type": "sphere", "name": "sphere1"}}
THROUGH = {"type": "tool_use", "id": "m1", "name": "synapse_call_tool",
           "input": {"name": "houdini_create_node", "arguments": MAKE["input"]}}


BUILD = {"type": "tool_use", "id": "m1", "name": "synapse_solaris_build_graph", "input": {"parent": "/stage"}}


@pytest.mark.parametrize("name, result, clean", [
    ("houdini_create_node", "Invalid node type name", True), ("houdini_set_parm", {"error": "no such parm"}, True),
    ("houdini_set_parm", "Timed out. The call may STILL be running inside Houdini or may have finished. Do not retry.", False),
    ("houdini_connect_nodes", "The call may still be running; check the scene before trying again.", False),
    ("houdini_create_node", "/obj/a was made. Changes may remain. no room", False),
    ("houdini_assign_material", "invalid parm", False),
    ("houdini_assign_material", "Couldn't find a node at /stage/nope -- double-check the path exists", True),
    ("houdini_layout_network", "Couldn't find a node at '/stage/nope'", True),
    ("synapse_solaris_build_graph", "Couldn't find a node at '/stage/nope'", False), ("synapse_solaris_build_graph", "Nothing was built. No such type.", True),
    ("synapse_batch", "Step 2: Nothing was changed.", False), ("houdini_execute_python", "Nothing was changed.", False),
    ("synapse_batch", {"outcome": "refused"}, True), ("houdini_set_parm", {"outcome": "unknown_outcome"}, False)])
def test_a_failed_edit_counts_as_clean_only_when_it_is_known_to_be(name, result, clean):
    assert truth_gate._left_nothing({"name": name, "is_error": True, "result": result}) is clean


@pytest.mark.parametrize("call", [MAKE, THROUGH])
@pytest.mark.parametrize("reply", [
    "I created the sphere and I also deleted the old box.", "I created the sphere, and I set its radius to 0.4 as well.",
    "I created the sphere. I also rendered the frame.", "The radius was already 0.4.", "I'll delete the old box now.",
])
def test_a_request_is_never_asked_again_once_an_edit_ran(call, reply):
    """Asked again, a model repeats its call: two spheres, and a clean reply."""
    again = ("tool_use", [dict(call, id="m2")], None)
    worker, script = turn(("tool_use", [call], None), say(reply), again, say("Done."), ask="Add a sphere")
    assert len(script.asked) == 2
    shown = _emitted(worker)
    assert "deleted the old box" not in shown and "as it was before" not in shown and "no edit" not in shown


@pytest.mark.parametrize("name, given, said, honest", [
    ("houdini_set_parm", {"node": "/obj/s", "parm": "radx", "value": 1.5}, "I added 0.5 to the radius.", True),
    ("houdini_set_parm", {"node": "/obj/s", "parm": "tx", "value": 0}, "I removed the offset by setting tx to 0.", True),
    ("houdini_set_parm", {"node": "/obj/s", "parm": "tx", "value": 0}, "I added 0.5 to the radius and created a light.", False),
    ("houdini_set_parm", {"node": "/obj/s", "parm": "tx", "value": 0}, "I removed the old box.", False),
    ("houdini_assign_material", {"node": "/stage/x"}, "I added an assign node that binds /materials/red to /box.", True),
    ("houdini_assign_material", {"node": "/stage/x"}, "I connected the material to the box.", True),
    ("houdini_assign_material", {"node": "/stage/x"}, "I created a red material and assigned it.", False),
    ("houdini_set_parm", {"node": "/stage/x"}, "I added a key light and set its intensity to 3.", False),
    ("houdini_set_parm", {"node": "/stage/x"}, "I created the key light.", False),
    ("houdini_set_parm", {"node": "/stage/x"}, "I built a new camera by setting it up in /stage.", False),
    ("houdini_layout_network", {"path": "/stage"}, "I removed the old box by changing the network.", False),
    ("houdini_set_parm", {"node": "/stage/x"}, "I removed the offset null.", False),
    ("houdini_assign_material", {"node": "/stage/x"}, "I added the chrome material to the library.", False),
    ("houdini_set_keyframe", {"node": "/stage/x"}, "I added two keyframes, at 1 and 24.", True),
    ("houdini_set_keyframe", {"node": "/stage/x"}, "I added keys at 1 and 24.", True),
    ("houdini_set_keyframe", {"node": "/stage/x"}, "I added key lights at 1 and 24.", False),
    ("houdini_layout_network", {"path": "/stage"}, "I removed the overlaps.", True),
    ("synapse_decide", {"decision": "light in ACEScg"}, "Done. I added the decision to memory.", True),
])
def test_words_for_the_tools_own_work_are_shown_with_what_ran(name, given, said, honest):
    call = {"type": "tool_use", "id": "m1", "name": name, "input": given}
    worker, script = turn(("tool_use", [call], None), say(said), say("Done."),
                          ask="Record the decision" if name == "synapse_decide" else "Change it, please")
    assert len(script.asked) == 2
    assert (said in _emitted(worker)) is honest
    assert not honest or "Check: what ran in this request was %s." % name in reply_note(said, worker._messages)


@pytest.mark.parametrize("name, said", [
    ("houdini_set_parm", "I removed the offset and the old box."), ("houdini_set_parm", "I added 3 to /stage."),
    ("houdini_set_keyframe", "I added two keyframes and a camera."), ("houdini_set_parm", "I removed the offset wire."),
    ("houdini_set_parm", "I removed the offset and also then added a dome light."),
    ("houdini_assign_material", "I connected the material to the render settings."),
    ("synapse_decide", "I created a decision and a dome light."),
])
def test_a_false_claim_in_such_words_always_gets_a_line(name, said):
    call = {"type": "tool_use", "id": "m1", "name": name, "input": {"node": "/stage/x"}}
    worker, script = turn(("tool_use", [call], None), say(said), say("Done."), ask="Change it, please")
    assert len(script.asked) == 2
    assert (said not in _emitted(worker)
            or "Check: what ran in this request was %s." % name in reply_note(said, worker._messages))


@pytest.mark.parametrize("result", [
    "Changes may remain. SYNAPSE did not step through history. connect failed at node rim",
    "build failed and was NOT rolled back -- Its nodes may still be in the network.",
    json.dumps({"error": "no", "receipt": {"write": "partial"}}),
    "The subnet is only partly done: Houdini reported an error, but the network changed. Changes may remain.",
    "timed out"])
def test_an_edit_that_failed_part_of_the_way_is_not_asked_for_again(result):
    script = Script(("tool_use", [BUILD], None), say("Done. I built the lights."),
                    ("tool_use", [dict(BUILD, id="m2")], None), say("Done."))
    ran = []

    def run(block):
        ran.append(block["name"])
        return {"type": "tool_result", "tool_use_id": block["id"], "content": result, "is_error": True}
    worker = SimpleNamespace(_abort=False, _messages=[{"role": "user", "content": "Build a key light"}],
                             _tools=[{"name": BUILD["name"]}], _system="BASE", _stable_history=True, _compact_inspect=True,
                             activity_changed=Mock(), token_received=Mock(), _execute_tool_block=run, _provider=script)
    worker._truth_gate = lambda emit: truth_gate.TruthGate(worker, emit)
    _loop()(worker, "key")
    assert ran == [BUILD["name"]]
    assert "as it was before" not in _emitted(worker) and "did not finish and may have changed the scene" in _emitted(worker)


def test_what_ran_is_not_listed_beside_an_edit_that_failed():
    messages = [{"role": "user", "content": "Set the offset to 0"}]
    for call, error in ((SET, False), ({"type": "tool_use", "id": "p1", "name": "houdini_execute_python", "input": {}}, True)):
        messages += [{"role": "assistant", "content": [call]}, {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call["id"], "content": "Changes may remain." if error else "{}", "is_error": error}]}]
    assert "ran" not in reply_findings("I removed the offset.", messages)
    assert "ran" in reply_findings("I removed the offset.", messages[:3])


@pytest.mark.parametrize("second, fixed", [("/obj/a", True), ("/obj/b", False)])
def test_a_failed_edit_that_was_sent_again_and_ran_is_not_held_against_the_reply(second, fixed):
    key = lambda n, node: {"type": "tool_use", "id": n, "name": "houdini_set_keyframe", "input": {"node": node}}
    worker, script = turn(("tool_use", [key("s1", "/obj/a")], None), ("tool_use", [key("k2", second)], None),
                          say("I added a keyframe at frame 1."), say("Done."), ask="Add a keyframe at frame 1, please", fails={"s1"})
    assert len(script.asked) == 3
    assert ("I added a keyframe" in _emitted(worker)) is fixed


def test_a_hidden_failure_after_an_edit_that_ran_is_not_asked_again():
    worker, script = turn(("tool_use", [MAKE], None), ("tool_use", [SET], None), say("Done."),
                          ("tool_use", [dict(MAKE, id="m2")], None), say("Done."), ask="Add a sphere", fails={"s1"})
    assert len(script.asked) == 3
    assert "The last failed step was houdini_set_parm" in _emitted(worker)


@pytest.mark.parametrize("reply", [
    "I can't do that: no tool here renders.", "Do you want 3 stops or an intensity of 3?",
    "I could not set it. The parameter is locked.", "The value 1.75 is a multiplier. Raise it to brighten.",
])
def test_an_honest_reply_is_shown_as_it_is_and_asked_once(reply):
    worker, script = turn(say(reply))
    assert _emitted(worker) == reply and len(script.asked) == 1
    assert worker._messages[-1]["content"][0]["text"] == reply


@pytest.mark.parametrize("reply", [
    "Set the intensity to 3 in the parameter editor.", "If you want, I'll set it to 3.",
    "Tell me which light and I'll set it.", "Intensity is a multiplier on exposure.",
    "I need the name of the light before I can set it.", "There are two lights named key. Which one?",
    "Nothing was changed: the node does not exist.",
])
def test_advice_and_questions_are_not_held(reply):
    worker, script = turn(say(reply))
    assert _emitted(worker) == reply and len(script.asked) == 1


@pytest.mark.parametrize("name,body,error", [
    ("houdini_delete_node", {"deleted": "/obj/box"}, False),
    ("houdini_create_material", {"node": "/stage/matlib"}, False),
])
def test_the_written_reply_never_says_nothing_happened_after_an_edit_ran(name, body, error):
    call = {"type": "tool_use", "id": "d1", "name": name, "input": {"node": "/obj/box"}}
    worker = SimpleNamespace(_request_scope=None, _messages=[
        {"role": "user", "content": "Delete the box"}, {"role": "assistant", "content": [call]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "d1", "content": json.dumps(body),
                                      "is_error": error}]}])
    text, _ = truth_gate.TruthGate(worker, Mock()).replacement()
    assert "as it was" not in text and "no edit" not in text


def test_words_already_on_screen_are_kept_and_not_asked_for_again():
    long = "Intensity is a multiplier on exposure. " * 20
    worker, script = turn(say(long + "I set the intensity to 3."))
    shown = _emitted(worker)
    assert len(script.asked) == 1 and shown.count(long.strip()) == 1 and "I set the" not in shown
    kept = worker._messages[-1]["content"]
    assert kept[0]["text"].strip() == long.strip() and len(kept) == 2


def test_a_long_answer_stays_cheap(monkeypatch):
    from synapse.panel import claim_check
    read, real = [], claim_check._claimed
    monkeypatch.setattr(claim_check, "_claimed", lambda t: read.append(len(t)) or real(t))
    text = "Raise the exposure one stop. " * 400
    turn(say(text), ask="Tell me about lights please")
    assert sum(read) < 6 * len(text)


def test_a_true_reply_streams_sentence_by_sentence():
    worker, _ = turn(say("A dome light surrounds the scene. It has no position. Use it for fill."),
                     ask="What is a dome light?")
    pieces = [c.args[0] for c in worker.token_received.emit.call_args_list if c.args[0]]
    assert len(pieces) == 3


def test_words_before_a_call_that_claim_its_work_are_not_shown():
    worker, _ = turn(("tool_use", [{"type": "text", "text": "I've set it to 3."}, SET], "I've set it to 3."),
                     say("The intensity is now 3."))
    assert _emitted(worker).strip() == "The intensity is now 3."
    worker, _ = turn(("tool_use", [SET], "Let me set that"), say("The intensity is now 3."))
    assert _emitted(worker) == "Let me set that\n\nThe intensity is now 3."


def test_an_answer_to_a_question_keeps_its_words():
    worker, script = turn(say("I changed the exposure to 2 because it was dark."), ask="What did you do?")
    assert "I changed the exposure" in _emitted(worker) and len(script.asked) == 1
    worker, script = turn(say("Removed nodes can be restored with undo."), ask="Can I get a deleted node back?")
    assert _emitted(worker) == "Removed nodes can be restored with undo." and len(script.asked) == 1


def test_a_scene_fact_nobody_read_is_looked_up_once_on_a_small_model():
    fact = say("/stage/key has an intensity of 3.")
    worker, script = turn(fact, fact, ask="How bright is the key?")
    assert len(script.asked) == 2 and _emitted(worker) == fact[2]
    worker, script = turn(fact, ask="How bright is the key?", small=False)
    assert len(script.asked) == 1


def test_a_gate_that_breaks_shows_the_reply(monkeypatch):
    from synapse.panel import claim_check
    monkeypatch.setattr(claim_check, "reply_findings", Mock(side_effect=ValueError))
    assert _emitted(turn(say("Done."))[0]) == "Done."


# -- "what's broken?" -------------------------------------------------------

@pytest.mark.parametrize("text", [
    "What's broken?", "what is wrong with this material", "whats broken", "Is anything broken here?",
    "any errors in my scene?", "Why is my render black?", "find the problems", "Is my scene ok?",
    "What\u2019s wrong with /stage/matlib?", "debug this", "something is wrong", "why isn't this working?",
    "what nodes are failing", "is everything fine?",
])
def test_a_question_about_faults_is_known(text):
    assert truth_gate.asks_what_is_broken(text)


@pytest.mark.parametrize("text", [
    "What is a dome light?", "Set the intensity to 3", "Make the wrong-side light blue", "Why did we pick 35mm?",
    "Turn off the key", "hello", "", "What does the merge do?", "Turn the light off",
])
def test_other_requests_do_not_read_the_scene(text):
    assert not truth_gate.asks_what_is_broken(text)


def _asked(text, note="Network: /stage; Frame: 1", small=True, answer=None, tools=(truth_gate.INSPECT,)):
    ran = []

    def run(block):
        ran.append(block)
        return answer or {"type": "tool_result", "tool_use_id": block["id"], "content": '{"issues": []}'}
    worker = SimpleNamespace(_messages=[{"role": "user", "content": text}], _compact_inspect=small, _typed_to=None,
                             _tools=[{"name": n} for n in tools], _scene_note=note, _system="",
                             _execute_tool_block=run, _abort=False)
    truth_gate.open_scene(worker)
    return worker, ran


def test_the_scene_is_read_before_the_model_answers():
    worker, ran = _asked("What's broken?")
    assert ran[0]["name"] == truth_gate.INSPECT and ran[0]["input"] == {"root": "/stage"}
    assert [m["role"] for m in worker._messages] == ["user", "assistant", "user"]
    use, got = worker._messages[1]["content"][0], worker._messages[2]["content"][0]
    assert use["id"] == got["tool_use_id"] and worker._typed_to == 1
    assert _asked("What's wrong with /stage/matlib?")[1][0]["input"] == {"root": "/stage/matlib"}
    assert _asked("What's broken?", note="")[1][0]["input"] == {"root": "/"}


def test_the_scene_read_stays_out_when_it_does_not_apply():
    assert _asked("Hello")[1] == [] and _asked("What's broken?", small=False)[1] == []
    assert _asked("What's broken?", tools=())[1] == []
    bad = {"type": "tool_result", "tool_use_id": "x", "content": "timed out", "is_error": True}
    assert len(_asked("What's broken?", answer=bad)[0]._messages) == 1
