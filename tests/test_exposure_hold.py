"""R1 Exposure requests through panel Send and worker dispatch, with inert transports."""
import json
from pathlib import Path

import pytest

from synapse.panel import exposure_hold as hold
from test_first_session_panel import fixture_panel
from test_tool_gateway import _clean_env, _move_call, cw, h  # noqa: F401


@pytest.fixture(scope="module", autouse=True)
def _keep_qt_core_loaded():
    # The gateway fixture restores sys.modules after each worker. Reimporting
    # the native QtCore extension on Windows can overflow the stack.
    try:
        import PySide6.QtCore  # noqa: F401
    except ImportError:
        pass  # The gateway fixture supplies its own Qt stub on stock Python.


@pytest.mark.parametrize("text, passes", [
    pytest.param("Model two stops on a bus line.", True, id="unrelated"),
    pytest.param("What is /stage/key Exposure now?", True, id="question"),
    pytest.param("Set key Exposure to 2.", True, id="stated"),
    pytest.param("Set /stage/key light_exposure to 1.0.", True, id="parm"),
    pytest.param("Raise the key Exposure.", False, id="no-value"),
    pytest.param("The hair light's exposure goes to 0.25.", True, id="separated-to"),
    pytest.param("Set the hair light so its exposure reads 0.75.", True, id="separated-set"),
    pytest.param("Hair light exposure to -0.5.", True, id="negative"),
    pytest.param("Hair light exposure to two.", False, id="word"),
    pytest.param("Hair light exposure to 3 stops.", False, id="stops"),
    pytest.param("Turn the hair light up.", True, id="up-alone"),
    pytest.param("The standby light's exposure goes to 1.25.", True, id="standby"),
    pytest.param("The backup light's exposure goes to 0.6.", True, id="backup"),
    pytest.param("Hair light exposure to 2x.", False, id="multiplier"),
    pytest.param("Add a light by the door, 2x2, exposure 3.5.", True, id="new-light"),
    pytest.param("Add a key light with an exposure of 3.5 aimed down at the table.", True, id="of"),
    pytest.param("Add a fill, exposure: -1", True, id="colon"),
    pytest.param("Add one more light, a bit dimmer than the key.", True, id="new-against-the-key"),
    pytest.param("new kicker, a stop hotter than the key", True, id="new-hotter"),
    pytest.param("another fill light but darker please", True, id="new-darker"),
    pytest.param("Add a light and make the key a stop darker.", False, id="new-and-the-key"),
    pytest.param("Add a rim light, then drop the fill by a stop.", False, id="new-then-the-fill"),
    pytest.param("Raise the key exposure 0.5.", False, id="raise-bare"),
    pytest.param("Hair light exposure 1 down.", False, id="bare-down"),
    pytest.param("Hair light exposure 2 stops.", False, id="bare-stops"),
    pytest.param("Hair light exposure 2x.", False, id="bare-multiplier"),
])
def test_exposure_send(text, passes):
    panel, connection, _ = fixture_panel()
    panel._allow_connection.return_value = True
    assert panel._send(text) is passes
    if passes:
        panel._allow_connection.assert_called_once_with(connection)
        panel._start_worker.assert_called_once()
    else:
        panel._prepare_connection.assert_not_called()
        panel._chat.append_system_message.assert_called_once_with(hold.STOP)
        assert panel._exposure_deferred is True


def test_the_model_sees_the_request_that_an_answer_belongs_to():
    from synapse.panel import turn_tools
    panel, _, _ = fixture_panel()
    panel._allow_connection.return_value = True
    panel._pending_context = []
    panel._prompt_left = ("make the chair metal", "the grey one, softer")
    assert panel._send("the grey one, softer") is True
    sent = panel._messages[-1]["content"]
    assert sent.startswith('[Context: the artist asked "make the chair metal" just before.')
    assert turn_tools.artist_lines([panel._messages[-1]]) == ["the grey one, softer"]
    assert panel._answered_request == "make the chair metal" and panel._prompt_left is None      # said once


def test_value_turn_dispatches_on_both_lights(h):
    worker = h.worker()
    hold.bind(worker, "Set key Exposure to 2.")
    # The exception is turn-wide. The second dispatch pins that limitation.
    calls = []
    for node in ("/stage/key", "/stage/fill"):
        args = {"node": node, "parm": "exposure", "value": 2}
        assert not _move_call(worker, args)["is_error"]
        calls.append(("houdini_set_parm", args))
    assert h.dispatched == calls


def test_unrelated_number_does_not_allow_an_exposure_write(h):
    worker = h.worker()
    hold.bind(worker, "Set the ground plane's width to 40.")
    assert worker._exposure_value_turn is False
    result = _move_call(worker, {"node": "/stage/key", "parm": "exposure", "value": 2})
    assert result["is_error"] and not h.dispatched
    assert json.loads(result["content"])["reason"] == "exposure_value_not_stated"

    # The rest of the build goes on; the same value may not arrive another way.
    def run(name, args):
        return worker._execute_tool_block({"id": "x", "name": name, "input": args})
    worker._enforce_worker_policy = False
    wire = ("houdini_connect_nodes", {"source": "/stage/key", "target": "/stage/merge"})
    graph = ("synapse_solaris_build_graph", {"nodes": [{"type": "light", "parms": {"exposure": 2}}]})
    plain = ("synapse_solaris_build_graph", {"nodes": [{"type": "light", "parms": {}}]})
    assert not run(*wire)["is_error"] and run(*graph)["is_error"] and not run(*plain)["is_error"]
    other = ("houdini_set_parm", {"node": "/stage/rim", "parm": "intensity", "value": 2})
    assert not run(*other)["is_error"]
    assert run("houdini_set_parm", {"node": "/stage/key", "parm": "intensity", "value": 2})["is_error"]
    assert h.dispatched == [wire, plain, other]
    hold.bind(worker, "Add a rim light.")
    assert not run(*graph)["is_error"]


@pytest.mark.parametrize("text", ["Undo the exposure change", "redo the exposure", "Redo that"])
def test_undo_and_redo_get_their_own_message_after_an_exposure_hold(text):
    from synapse.core.manual_history import stop_message

    panel, _, _ = fixture_panel()
    assert not panel._send("Raise the key Exposure.")
    panel._chat.append_system_message.reset_mock()
    assert not panel._send(text)
    panel._chat.append_system_message.assert_called_once_with(stop_message(text))


@pytest.mark.parametrize("text, allowed", [
    pytest.param("Model two stops on a bus line.", True, id="unrelated"),
    pytest.param("What is /stage/key Exposure now?", False, id="question"),
])
def test_build_graph_exposure_respects_read_only_turns(h, text, allowed):
    from synapse.core.usd_punycode import PUNYCODE_PARMS

    name = "synapse_solaris_build_graph"
    for key in ("exposure", "exposure_control"):
        worker = h.worker()
        worker._enforce_worker_policy = False
        hold.bind(worker, text)
        args = {"nodes": [{"type": "light", "parms": {PUNYCODE_PARMS[key]: 1}}]}
        before = len(h.dispatched)
        result = worker._execute_tool_block({"id": "a", "name": name, "input": args})
        assert result["is_error"] is (not allowed)
        assert h.dispatched[before:] == ([(name, args)] if allowed else [])


def test_exposure_refusal_asks_for_a_stated_value():
    assert "value you state" in hold.STOP and "Exposure" in hold.STOP
    source = Path(__file__).resolve().parents[1] / "python" / "synapse"
    stale = [p for p in source.rglob("*.py")
             if "Exposure edits are unavailable" in p.read_text(encoding="utf-8")]
    assert not stale


@pytest.mark.parametrize("text", [
    "exposure on key - anything downstream killing it",
    "my exposure of key light, some node is override it or not",
    "exposure of the sun I increase but no more light, why is that",
    "key exposure reads 4.5 here. from where",
    "exposure of /lights/key, which node give this value",
    "rim exposure on OUT - whos setting it",
    "i want know which light node write the exposure of rim on OUT",
    "exposure on the key - what follows it",
    "who changed the key exposure",
    "the rim is way too dim on OUT, where is its exposure even coming from",
    "i raised the exposure and nothing changed, why"])
def test_a_question_about_exposure_is_no_edit(text):
    class Panel:
        _exposure_deferred = False
    assert not hold.refuse_request(Panel(), text)
    assert hold._related(Panel(), hold._text(text)) and not hold._stated_value(hold._text(text))    # so the turn may only read


@pytest.mark.parametrize("text", [
    "bring the key exposure down by one stop",
    "add half a stop to the key",
    "raise the exposure on the key",
    "why don't you raise the key exposure",
    "why not just bump the exposure on the key",
    "what if you lower the key exposure a bit",
    "where is the key exposure set? raise it",
    "can you find which light is too bright and lower its exposure",
    "the key exposure is too low",
    "make the key brighter",
    "exposure on the key needs to come up",
    "increase exposure on whichever light is the key",
    "change the exposure on the light which is behind the car",
    "the exposure is wrong, fix it",
    "exposure of the key up please",
    "the key exposure should be higher, or not"])
def test_an_edit_with_a_question_word_is_still_held(text):
    class Panel:
        _exposure_deferred = False
    assert hold.refuse_request(Panel(), text)


@pytest.mark.parametrize("text", [
    "move the key exposure to 2 so we can see what we have",
    "set exposure 4 on the key, which is what the sup asked for",
    "key exposure = 4, that's what we need"])
def test_a_stated_value_keeps_its_edit_whatever_words_follow(text):
    class Worker:
        pass
    class Panel:
        _exposure_deferred = False
    worker = Worker()
    assert not hold.refuse_request(Panel(), text)
    hold.bind(worker, text, Panel())
    assert worker._exposure_value_turn and not worker._exposure_read_only


@pytest.mark.parametrize("text", ["why dont we lower the key exposure", "why can't we just raise the key exposure"])
def test_an_order_in_a_why_is_still_held(text):
    class Panel:
        _exposure_deferred = False
    assert hold.refuse_request(Panel(), text)


@pytest.mark.parametrize("text", [
    "why is the exposure on key set to 12", "who set the exposure on key to 3?", "so why is the exposure on key set to 12",
    "hey, who set the exposure on key to 3?", "can you tell me why the exposure on key is set to 12"])
def test_a_question_that_quotes_a_value_may_not_write(text):
    class Worker:
        pass
    class Panel:
        _exposure_deferred = False
    worker = Worker()
    hold.bind(worker, text, Panel())
    assert worker._exposure_read_only and not worker._exposure_value_turn


@pytest.mark.parametrize("text", ["something like exposure 3 on the key", "set the exposure on key to 3, which is what we had"])
def test_an_order_that_holds_a_question_word_may_still_write(text):
    class Worker:
        pass
    class Panel:
        _exposure_deferred = False
    worker = Worker()
    hold.bind(worker, text, Panel())
    assert worker._exposure_value_turn


@pytest.mark.parametrize("text", [
    "why is exposure 12 set it to 10", "why is exposure on key 12 - set it to 10", "what i need is the key exposure set to 2",
    "is it possible to set the key exposure to 3", "are you able to set key exposure to 3",
    "have the key exposure at 3", "has to be exposure 3",
    "did you forget to set exposure to 3", "is the key at 2 set it to exposure 3", "did you set exposure to 2 i said 3"])
def test_an_order_with_its_value_is_an_order(text):
    assert not hold._question(text) and hold._stated_value(text)


@pytest.mark.parametrize("text", [
    "just curious, why is exposure on key at 12", "quick question: why is exposure on key at 12", "hmm, who set exposure to 3",
    "is exposure set to 3?", "did something set exposure to 3", "has someone set the key exposure to 3", "so is the key exposure at 3", "yo is exposure set to 3",
    "who set exposure on key, who told you to set it to 3", "why did you set it to 10", "what happens if i set it to 10", "why does something set it to 10 every time"])
def test_a_question_that_quotes_a_value_writes_nothing(text):
    assert hold._question(text)


# -- a new light: a value nobody gave is left out, and said --------------------------------------------

LIGHT, NEW = "synapse_place_light", "/stage/rim1"


def _place(h, line, **given):
    """The exposure that reached the tool (None: none did), the answer, and the worker."""
    worker = h.worker()
    worker._enforce_worker_policy = False
    worker._messages = [{"role": "user", "content": line}]
    hold.bind(worker, line)
    before = len(h.dispatched)
    result = worker._execute_tool_block({"id": "p", "name": LIGHT, "input": dict({"kind": "area"}, **given)})
    sent = h.dispatched[before:]
    return (sent[0][1].get("exposure") if sent else "refused"), result, worker


@pytest.mark.parametrize("line, sends, arrives", [
    ("add a rim light behind the vase", 1, None), ("add 1 rim light", 1, None), ("add two lights at frame 5", 5, None),
    ("add a rim light with a width of 1", 1, None), ("add a rim light, exposure 5", 1, None), ("add a rim light, exposure 5", 5, 5),
    ("add a fill, exposure: 0", 0, 0), ("add a fill", 0, None), ("add a key light at three stops", 3, 3),
    ("add a fill, exposure minus 1", -1, -1), ("add one more light, a bit dimmer than the key", 2.5, 2.5),
    ("add a fill, 2 stops under the key", 3, 3),
    ("set up a sun at exposure 4", 4, 4), ("put up a sun at exposure 4", 4, 4), ("put a sun over the rock at exposure 4", 4, 4), ("set up a sun at ev 3", 3, 3),
    ("add a sun, exposure to be 4", 4, 4), ("add a sun with an exposure of roughly 4", 4, 4), ("add a sun, exposure twelve", 12, 12),
    ("add a sun above the rock", 9, None), ("add a sun up high", 9, None), ("add one light under the table", 9, None), ("add a sun, less harsh", 9, None),
    ("add a sun, not exposure 9", 9, None), ("add a sun. The key is at exposure 5 which is too hot", 5, None), ("add a light 4 stops above the key", 9, 9), ("add a light 4 stops above the key", 4, None),
    ("add a fill over the key light", 9, None)])
def test_a_new_light_takes_the_exposure_only_when_it_was_given(h, line, sends, arrives):
    assert _place(h, line, exposure=sends)[0] == arrives


@pytest.mark.parametrize("asked, answer, sends, arrives", [
    ("How bright should it be? What exposure?", "4", 4, 4), ("Which exposure would you like?", "make it 4", 4, 4), ("Which exposure would you like?", "at 4", 6, None),
    ("How many lights would you like?", "4", 4, None), ("I added it at exposure 4.", "4", 4, None)])
def test_an_answer_to_how_bright_counts(h, asked, answer, sends, arrives):
    worker = h.worker()
    worker._enforce_worker_policy = False
    worker._messages = [{"role": "user", "content": "add a sun, ask me first"}, {"role": "assistant", "content": asked}, {"role": "user", "content": answer}]
    hold.bind(worker, answer)
    worker._execute_tool_block({"id": "p", "name": LIGHT, "input": {"kind": "sun", "exposure": sends}})
    assert h.dispatched[-1][1].get("exposure") == arrives


def test_a_question_still_makes_no_light(h):
    assert _place(h, "What is the key's exposure now?", exposure=1)[0] == "refused"


def test_what_was_left_out_is_said_and_cannot_come_back_another_way(h):
    _, _, worker = _place(h, "add a rim light", exposure=1)
    made = {"content": json.dumps({"node": NEW, "exposure": 8.5}), "is_error": False}
    told = json.loads(hold.say_left_out(worker, made, 1)["content"])["exposure_note"]
    assert "Exposure 1 was left out" in told and "starts at 8.5" in told
    assert hold.blocks(worker, "houdini_set_parm", {"node": NEW, "parm": "exposure", "value": 1})
    assert hold.say_left_out(worker, {"content": "no", "is_error": True}, 1) == {"content": "no", "is_error": True}
    call = {"name": LIGHT, "input": {}, "is_error": False, "result": {"node": NEW, "exposure": 8.5}}
    assert "rim1 Exposure 8.5" in hold.starting_note("The rim light is in.", [call], bool)
    assert hold.starting_note("It starts at Exposure 8.5.", [call], bool) == ""
