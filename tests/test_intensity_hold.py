"""A light's Exposure was decided, and the model writes its Intensity.

That changes how bright the light is too, so it gets the same question, unless the artist asked for
Intensity. The panel and the decision store are the real ones, the scene is a stand-in.
"""
import json
import pathlib
import time

import pytest

pytest.importorskip("PySide6")
from synapse.memory import decision_links as links                                          # noqa: E402
from synapse.panel import decision_hold, decision_used, exposure_hold, prompt_drive                                       # noqa: E402
from test_decision_hold import KEY, _use                                                    # noqa: E402
from test_decisions_said import EXPOSURE, INTENSITY, studio                                 # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_go_back_and_again import FILL, REAL                                               # noqa: E402
from test_task_history import provider, results                                                      # noqa: E402

CONTROL = "xn__inputsintensity_control_jeb"
TO_8 = {"node": KEY, "parm": INTENSITY, "value": 8}


@pytest.fixture
def bare_turn(studio, monkeypatch):      # noqa: F811
    """One worker turn over the real saved decisions, for a line the artist typed: whether the write ran, and the answer to it."""
    from synapse.panel import claude_worker
    calls = []
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call", lambda name, given: calls.append(dict(given)) or {"ok": True})
    monkeypatch.setattr(claude_worker, "unpack_tool_result", lambda r: (r, False))

    def go(line, given, name="houdini_set_parm"):
        del calls[:]
        script = iter([("tool_use", [_use("a", name, given)]), ("end_turn", [{"type": "text", "text": "Done."}])])
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=provider(lambda _: next(script)))
        worker._order_typed, worker._asks_before_undoing = line, True
        studio._order_used = None
        decision_used.beside(studio, line)
        exposure_hold.bind(worker, line)
        worker.run()
        return bool(calls), json.loads(results(worker._messages)[0]["content"])
    return go


@pytest.fixture
def turn(bare_turn, studio):        # noqa: F811
    def decide(said):                       # as the panel saves what the artist typed
        return studio.bridge.handle_memory_decide({"source": "user", **said})
    decide({"decision": "Key light exposure stays at 5.5", "targets": [{"node": KEY, "parm": REAL, "value": 5.5}]})
    decide({"decision": "Fill light exposure stays at 2", "targets": [{"node": FILL, "parm": REAL, "value": 2}]})
    bare_turn.decide = decide
    return bare_turn


def ran(turn, line, given=TO_8, **kw):      # noqa: F811
    went, said = turn(line, given, **kw)
    assert went or said["outcome"] == "held", said
    return went


# -- nobody asked for it ----------------------------------------------------------------------

@pytest.mark.parametrize("given", [
    TO_8, {"node": KEY, "parm": "intensity", "value": 8}, {"node": KEY, "parms": {"xn__inputscolor_zta": [1, .8, .6], "intensity": 8}},
    {"node": KEY, "parm": INTENSITY, "value": 0}, {"node": KEY, "parm": INTENSITY, "value": "$F * 2"}])
def test_an_unasked_write_is_held(turn, given):      # noqa: F811
    assert not ran(turn, "make the key a little warmer", given)


@pytest.mark.parametrize("line", [
    "move the key closer to the robot", "render the shot", "set the key exposure to 5.5", "why is the noise so high, fix it",
    "make the key warmer but leave its intensity alone", "warm the key up without touching the intensity", "the key intensity is fine, make it warmer",
    "raise the fill intensity to 8", "set the fill's intensity to match the key",
    "make the key warmer and set the fill intensity to 8", "raise the intensity on every light except the key",
    "set the key intensity to 3", "make the key bigger, same intensity", "keep the key's intensity and soften it",
    "set the emission intensity of the lamp to 8", "I raised the key intensity yesterday, now make it warmer"])
def test_a_line_that_does_not_ask_for_it_gets_the_question(turn, line):      # noqa: F811
    assert not ran(turn, line)


@pytest.mark.parametrize("name,given", [
    ("houdini_set_keyframe", {"node": KEY, "parm": "intensity", "frame": 10, "value": 8}),
    ("houdini_set_usd_attribute", {"prim_path": "/key", "attribute_name": "inputs:intensity", "value": 8}),
    ("synapse_solaris_build_graph", {"parent": "/stage", "nodes": [{"id": "key", "type": "light", "name": "key", "parms": {"intensity": 8}}]})])
def test_the_other_ways_to_write_it_are_checked_too(turn, studio, name, given):      # noqa: F811
    studio.scene.nodes[KEY].values["primpath"] = "/key"
    assert decision_hold.conflicts(name, given, "make the key warmer")
    assert not decision_hold.conflicts(name, given, "set the key intensity to 8")


# -- the artist asked -------------------------------------------------------------------------

@pytest.mark.parametrize("line", [
    "set the key intensity to 8", "Set the intensity of the key light to 8, please.", "key intensity 8", "intensity on the key: 8",
    "can you raise the key's intensity to 8?", "raise the key's intensity", "bump the intensity a bit on the key",
    "set the intensity to 8", "set the key's Intensity to 8 and leave the exposure at 5.5",
    "make the key warmer and raise its intensity a touch", "the key's intensity is too low, raise it", "the key needs more intensity",
    "give the key a bit more intensity", "set the key and fill intensity to 8", "raise the intensity on all the lights by 700%",
    "match the key's intensity to the fill", "key: intensity up to 8, color to orange",
    "key light intensity should be 8", "set key light intesity to 8", "set xn__inputsintensity_i0a on /stage/key to 8",
    "key intensity to 8, fill intensity to 2", "animate the key intensity from 0 to 8 over 24 frames"])
def test_a_plain_request_goes_through(turn, line):      # noqa: F811
    assert ran(turn, line)


def test_a_no_that_asks_and_a_no_that_does_not():
    """Read alone: other guards stop some of these lines before this one."""
    from synapse.panel.intensity_asked import orders
    for line, asks in (("don't forget to raise the key intensity to 8", True), ("leave the exposure, raise the key intensity to 8", True),
                       ("why not raise the key intensity to 8", True), ("don't change the key intensity, only the color", False), ("is the key intensity at 8?", False)):
        assert orders(line, KEY, "Key light exposure stays at 5.5", [8]) is asks, line


def kept(name):
    return [json.loads(row) for row in (pathlib.Path(__file__).parent / "data/prompts" / name).read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("row", kept("intensity_lines.jsonl"), ids=lambda row: row["line"][:40])
def test_what_fresh_readers_wrote(row):
    """A few plain requests among them cost a question; those stand as ``asks`` false too."""
    from synapse.panel.intensity_asked import orders
    assert orders(row["line"], row["node"], row["decision"], row["value"], row.get("was")) is row["asks"]


@pytest.mark.parametrize("row", kept("intensity_talk.jsonl"), ids=lambda row: row["line"][:40])
def test_what_they_wrote_as_answers(row):
    from types import SimpleNamespace
    from synapse.panel.intensity_asked import asked
    edits = [{"op": "set_parm", "node": KEY, "parm": INTENSITY, "value": 6}] if row["edited"] else []
    worker = SimpleNamespace(_order_typed=row["line"], _earlier_edits=edits, _messages=[
        {"role": "user", "content": row["request"]}, {"role": "assistant", "content": row["reply"]}, {"role": "user", "content": row["line"]}])
    assert asked(worker, KEY, "Key light exposure stays at 5.5", row["value"], was=row["was"]) is row["asks"]


@pytest.mark.parametrize("line,value,was,asks", [
    ("double the key intensity", 2, 1, True), ("double the key intensity", 8, 1, False), ("raise the key intensity by 20%", 1.2, 1, True),
    ("lower the key intensity", 8, 1, False), ("raise the key intensity by 2", 3, 1, True), ("raise the key intensity", "$F", 1, False),
    ("raise the key intensity", 10 ** 400, 1, False)])
def test_the_value_is_the_one_the_order_gives(line, value, was, asks):
    from synapse.panel.intensity_asked import orders
    assert orders(line, KEY, "Key light exposure stays at 5.5", value, was) is asks


@pytest.mark.parametrize("piece", ["1 ", "light ", "key_light ", "a bit ", " too", "/a", "x1", "- ", "intensity ", "to 8 "])
def test_a_long_line_does_not_hold_houdini_up(piece):
    from synapse.panel.intensity_asked import orders
    began = time.monotonic()
    orders("raise the key intensity " + piece * 100, KEY, "Key light exposure stays at 5.5", 8, 1)
    orders(piece * 100000, KEY, "Key light exposure stays at 5.5", 8, 1)
    assert time.monotonic() - began < 1


def test_a_reading_that_fails_leaves_the_question(turn, monkeypatch):      # noqa: F811
    from synapse.panel import intensity_asked

    def fails(*_a, **_k):
        raise ValueError("no")
    monkeypatch.setattr(intensity_asked, "asked", fails)
    assert not ran(turn, "make the key warmer")
    both = {"node": KEY, "parms": {EXPOSURE: 2, INTENSITY: 8}}
    assert {c.get("beside") or c["parm"] for c in decision_hold.conflicts("houdini_set_parm", both, "make the key warmer")} == {EXPOSURE, INTENSITY}


def test_a_key_at_todays_value_is_a_change(turn):      # noqa: F811
    assert not ran(turn, "make the key warmer", {"node": KEY, "parm": INTENSITY, "frame": 10, "value": 1.0}, name="houdini_set_keyframe")


def test_the_same_value_again_and_other_lights_go_through(turn):      # noqa: F811
    assert ran(turn, "make the key warmer", {"node": KEY, "parms": {INTENSITY: 1.0, CONTROL: "set"}})
    assert ran(turn, "make the rim warmer", {"node": "/stage/rim_left", "parm": INTENSITY, "value": 8})


def test_switching_it_off_is_a_change(turn, studio):      # noqa: F811
    studio.scene.nodes[KEY].values[CONTROL] = "set"
    assert not ran(turn, "make the key warmer", {"node": KEY, "parm": CONTROL, "value": "block"})


def test_a_decided_intensity_speaks_for_itself(turn):      # noqa: F811
    turn.decide({"decision": "Key light intensity stays at 8", "targets": [{"node": KEY, "parm": INTENSITY, "value": 8}]})
    assert ran(turn, "make the key warmer")
    assert not ran(turn, "make the key warmer", {"node": KEY, "parm": INTENSITY, "value": 4})


# -- the talk before it -----------------------------------------------------------------------

@pytest.fixture
def after(turn, monkeypatch):      # noqa: F811
    """The turn, with an earlier request, SYNAPSE's reply to it and what it set."""
    from synapse.panel import claude_worker, exposure_hold

    def go(request, reply, line, given=TO_8, edits=()):
        ran = []
        monkeypatch.setattr(claude_worker, "try_mcp_tool_call", lambda name, g: ran.append(g) or {"ok": True})
        script = iter([("tool_use", [_use("a", "houdini_set_parm", given)]), ("end_turn", [{"type": "text", "text": "Done."}])])
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": request}, {"role": "assistant", "content": reply},
                                             {"role": "user", "content": line}], tools=[], provider=provider(lambda _: next(script)))
        worker._order_typed, worker._asks_before_undoing, worker._earlier_edits = line, True, list(edits)
        exposure_hold.bind(worker, line)
        worker.run()
        return bool(ran)
    return go


SET = [{"op": "set_parm", "node": KEY, "parm": INTENSITY, "value": 6}]


@pytest.mark.parametrize("request_,reply,line,edits", [
    ("raise the key's intensity", "To what value?", "8", ()), ("raise the key's intensity", "How much?", "to 8 please", ()),
    ("the key looks weak", "Should I raise the key's Intensity to 8?", "yes", ()), ("set the key intensity to 6", "Done.", "a bit more", SET)])
def test_an_answer_goes_on_with_the_order(after, request_, reply, line, edits):
    assert after(request_, reply, line, edits=edits)


@pytest.mark.parametrize("request_,reply,line,edits", [
    ("raise the key's intensity", "To what value?", "6", ()), ("raise the fill's intensity", "To what value?", "8", ()),
    ("the key looks weak", "Should I raise the key's Intensity to 6?", "yes", ()), ("the key looks weak", "Should I warm it up?", "yes", ()),
    ("warm the key", "Should I leave the intensity alone?", "yes", ()), ("warm the key", "Is the key intensity okay as it is?", "yes", ()),
    ("raise the key's intensity", "Done. Should I warm it up too?", "yes", SET), ("set the key intensity to 6", "Done.", "nice", SET),
    ("set the key intensity to 6", "Done.", "no, not that", SET), ("set the key intensity to 9", "Done.", "a bit less", SET), ("set the key intensity to 6", "Done.", "that's enough", SET),
    ("raise the key's intensity", "Done, it is 6.", "now make it warmer", SET), ("set the fill intensity to 6", "Done.", "a bit more", [{**SET[0], "node": FILL}])])
def test_an_answer_to_something_else_does_not(after, request_, reply, line, edits):
    assert not after(request_, reply, line, edits=edits)


# -- the question -----------------------------------------------------------------------------

def test_the_question_says_what_it_does_to_the_light_and_a_yes_runs_it(turn, studio, monkeypatch):      # noqa: F811
    found = decision_hold.conflicts("houdini_set_parm", TO_8, "make the key warmer")
    text = decision_hold.plan(found)
    assert "Key light exposure stays at 5.5" in text
    assert "This would set /stage/key.%s to 8, which changes how bright that light is. Its Exposure was decided: 5.5." % INTENSITY in text
    calls = []
    monkeypatch.setattr(studio, "_held_tool_call", lambda name, given: calls.append((name, given)) or ({"ok": True}, None), raising=False)
    monkeypatch.setattr(studio, "_spatial_launch", lambda work: work(), raising=False)
    monkeypatch.setattr(studio, "_spatial_run_on_main", lambda fn: fn(), raising=False)
    monkeypatch.setattr(studio, "_show_turn_receipt", lambda *a, **k: None)
    studio._last_request_text = "make the key warmer"
    prompt_drive.hold(studio, {"tool": "houdini_set_parm", "input": dict(TO_8), "found": found})
    studio._send("yes")
    assert [(name, given["parm"], given["value"]) for name, given in calls] == [("houdini_set_parm", INTENSITY, 8)]


def test_a_decision_that_guards_no_node_is_asked_about_once(turn, studio):      # noqa: F811
    turn.decide({"decision": "The rim exposure stays at 2"})
    given = {"node": "/stage/rim_left", "parm": INTENSITY, "value": 8}
    found = decision_hold.conflicts("houdini_set_parm", given, "make the rims warmer")
    assert [c.get("note") for c in found] == [True] and "changes how bright that light is" in decision_hold.plan(found)
    assert not decision_hold.conflicts("houdini_set_parm", given, "make the rims warmer", asked=decision_hold.note_keys(found))
    assert not decision_hold.conflicts("houdini_set_parm", given, "raise the rim_left intensity")


def test_only_the_newest_decision_is_shown_and_a_new_light_is_not_held():
    old, new = (links.Memory(id=i, content="Key exposure", created_at=t, targets=[{"node": KEY, "parm": EXPOSURE, "value": 5}])
                for i, t in (("a", "2026-12-01"), ("b", "2026-12-02")))
    edit = {"op": "set_parm", "node": KEY, "parm": "intensity", "value": 4}
    assert [c["id"] for c in links.conflicts([old, new], [edit])] == ["b"]
    assert links.conflicts([old, new], [{**edit, "gone": True}]) == []
