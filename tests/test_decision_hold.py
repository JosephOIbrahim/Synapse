"""Ask before a change that goes against a saved decision.

Two halves: a real worker turn that must stop at the held call, and the real panel's
question. The saved decisions come through the bridge's check, stubbed here; the check
itself is tested with session/tracker.py.
"""
import json
from types import SimpleNamespace

import pytest

from synapse.panel import decision_hold
from test_prompt_panel import panel  # noqa: F401 -- fixture
from test_task_history import provider, results

KEY, PAPER = "/stage/key", "/stage/mat/paper"
FOUND = {"id": "d1", "decision": "Key light exposure stays at 3", "reasoning": "it blew out above that",
         "date": "2026-12-01", "decided_by": "", "node": KEY, "parm": "exposure", "decided": 3, "asked": 5}


class Bridge:
    """What handle_decision_check promises: another value on a decided parameter, or a delete or bypass."""
    LINKS = {(KEY, "exposure"): 3, ("/stage/cam", "focalLength"): 35, ("/obj/box", "divisions"): 4,
             ("/stage/mat/paper", "roughness"): 0.4}

    def handle_decision_check(self, payload):
        out = []
        for e in payload["edits"]:
            for (node, parm), value in self.LINKS.items():
                if node == e["node"] and (e["op"] != "set_parm" or (e["parm"] == parm and e["value"] != value)):
                    out.append({**FOUND, "op": e["op"], "node": node, "parm": parm, "decided": value, "asked": e.get("value")})
        return {"conflicts": out}


@pytest.fixture
def bridge(monkeypatch):
    from synapse.server import main_thread
    from synapse.session import tracker
    b = Bridge()
    monkeypatch.setattr(tracker, "get_bridge", lambda: b)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    return b


CONFLICTING = [
    ("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 5}),
    ("houdini_set_parm", {"node": KEY, "parms": {"intensity": 1, "exposure": 2}}),
    ("houdini_delete_node", {"node": "/stage/cam"}),
    ("houdini_set_parm", {"node": "/obj/box", "flags": {"bypass": True}}),
    ("houdini_set_parm", {"node": "/stage/mat/paper", "parm": "roughness", "value": 0.9}),
]
HARMLESS = [
    ("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 3}),                 # the same value
    ("houdini_set_parm", {"node": KEY, "parm": "intensity", "value": 5}),                # another parameter
    ("houdini_set_parm", {"node": "/stage/key2", "parm": "exposure", "value": 5}),       # another node
    ("houdini_set_parm", {"node": "/obj/box", "flags": {"display": True}}),              # only shown
    ("houdini_create_node", {"parent": "/stage", "type": "light", "name": "key"}),       # nothing existed
]


@pytest.mark.parametrize("tool,given", CONFLICTING)
def test_a_change_against_a_decision_is_found(bridge, tool, given):
    found = decision_hold.conflicts(tool, given)
    assert len(found) == 1
    assert "Decided on 2026-12-01: Key light" in decision_hold.plan(found)


@pytest.mark.parametrize("tool,given", HARMLESS)
def test_a_harmless_change_is_not(bridge, tool, given):
    assert decision_hold.conflicts(tool, given) == []


def test_a_broken_or_missing_check_holds_nothing(bridge, monkeypatch):
    from synapse.session import tracker
    monkeypatch.setattr(tracker, "get_bridge", lambda: SimpleNamespace())
    assert decision_hold.conflicts(*CONFLICTING[0]) == []
    def broken(_):
        raise RuntimeError("store is locked")
    monkeypatch.setattr(tracker, "get_bridge", lambda: SimpleNamespace(handle_decision_check=broken))
    assert decision_hold.conflicts(*CONFLICTING[0]) == []


def test_the_question_says_when_no_reason_was_saved():
    text = decision_hold.plan([{**FOUND, "reasoning": "", "decided_by": "Sam", "op": "set_parm"}])
    assert "by Sam" in text and "No reason was saved with it." in text
    assert "This would set /stage/key.exposure to 5. The decision was 3." in text
    text = decision_hold.plan([{**FOUND, "op": "delete"}])
    assert "This would delete /stage/key." in text


def test_a_decision_is_linked_only_to_edits_its_words_name():
    done = [{"op": "set_parm", "node": KEY, "parm": "exposure", "value": 2},
            {"op": "set_parm", "node": KEY, "parm": "exposure", "value": 3},
            {"op": "set_parm", "node": "/stage/cam", "parm": "focalLength", "value": 85},
            {"op": "set_parm", "node": "/stage/fill", "parm": "enable", "value": 1},
            {"op": "delete", "node": "/stage/old"}]
    assert decision_hold.targets("Exposure stays at 3, 1 stop down", done) == [
        {"node": KEY, "parm": "exposure", "value": 3}]
    assert decision_hold.targets("Keep the fill on", done) == [
        {"node": "/stage/fill", "parm": "enable", "value": 1}]
    assert decision_hold.targets("We like it moody", done) == []


# -- a real worker turn -----------------------------------------------------------------

def _use(i, name, given):
    return {"type": "tool_use", "id": i, "name": name, "input": given}


@pytest.fixture
def turn(bridge, monkeypatch):
    pytest.importorskip("PySide6")
    from synapse.panel import claude_worker
    ran = []
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call",
                        lambda name, given: ran.append((name, dict(given))) or {"ok": True})
    monkeypatch.setattr(claude_worker, "unpack_tool_result", lambda r: (r, False))

    def go(calls, asks=True, earlier=()):
        script = iter([("tool_use", calls), ("end_turn", [{"type": "text", "text": "All set."}])])
        fake = provider(lambda _: next(script))
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": "change the look"}],
                                            tools=[], provider=fake)
        worker._asks_before_undoing, worker._earlier_edits = asks, list(earlier)
        worker.run()
        return worker, ran, fake
    return go


def test_the_turn_stops_at_the_held_call(turn):
    worker, ran, fake = turn([
        _use("a", "houdini_set_parm", {"node": PAPER, "parm": "roughness", "value": 0.9}),
        _use("b", "houdini_set_parm", {"node": PAPER, "parm": "metalness", "value": 1})])
    assert ran == [] and len(fake.requests) == 1              # neither call ran, no second model round
    held = worker._held_call
    assert held["tool"] == "houdini_set_parm" and held["input"]["value"] == 0.9 and held["more"] == 1
    blocks = results(worker._messages)
    assert [b["tool_use_id"] for b in blocks] == ["a", "b"] and all(b["is_error"] for b in blocks)
    assert json.loads(blocks[0]["content"])["outcome"] == "held"


def test_nothing_is_held_when_nobody_can_answer(turn):
    worker, _, fake = turn([
        _use("a", "houdini_set_parm", {"node": PAPER, "parm": "roughness", "value": 0.9})], asks=False)
    assert getattr(worker, "_held_call", None) is None and len(fake.requests) == 2


def test_a_decision_carries_the_edits_that_ran_not_the_models(turn):
    worker, ran, _ = turn([
        _use("a", "houdini_set_parm", {"node": "/stage/fill", "parm": "coneangle", "value": 2}),
        _use("b", "synapse_decide", {"decision": "The fill stays at 2",
                                     "targets": [{"node": "/obj/wrong", "parm": "tx", "value": 2}]})])
    assert ran[-1][0] == "synapse_decide"
    assert ran[-1][1]["targets"] == [{"node": "/stage/fill", "parm": "coneangle", "value": 2}]


def test_a_decision_about_the_turn_before_is_linked_too(turn):
    _, ran, _ = turn([_use("b", "synapse_decide", {"decision": "Keep it at 85"})],
                     earlier=[{"op": "set_parm", "node": "/stage/cam", "parm": "focalLength", "value": 85}])
    assert ran[-1][1]["targets"][0]["node"] == "/stage/cam"


# -- the real panel's question ----------------------------------------------------------

@pytest.fixture
def asked(panel, monkeypatch):  # noqa: F811
    from synapse.panel import prompt_drive
    panel.calls = []
    panel._held_tool_call = lambda tool, given: panel.calls.append((tool, given)) or ({"ok": True}, None)
    panel._spatial_launch = lambda work: work()
    panel._spatial_run_on_main = lambda fn: fn()
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *a, **k: None)
    panel._last_request_text = "make the key brighter"
    prompt_drive.hold(panel, {"tool": "houdini_set_parm", "input": {"node": KEY, "parm": "exposure", "value": 5},
                              "found": [{**FOUND, "op": "set_parm"}], "more": 1})
    return panel


def test_yes_runs_exactly_the_held_call_once(asked):
    assert "it blew out above that" in asked.said[-1] and asked.calls == []
    asked._send("yes")
    assert asked.calls == [("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 5})]
    assert "still says the old value" in asked.said[-1] and "1 more step." in asked.said[-1]
    asked._send("yes")
    assert len(asked.calls) == 1


def test_no_changes_nothing(asked):
    asked._send("no")
    asked._send("yes")
    assert asked.calls == []


REFUSED = "I can't set the exposure on key to 5: a saved decision keeps it at 3. Let me know to override the decision."


def test_the_same_request_after_a_no_asks_again(asked, bridge):
    from synapse.panel import prompt_drive
    line = "set the exposure on /stage/key to 5"
    asked._last_request_text = line
    prompt_drive.hold(asked, {"tool": "houdini_set_parm", "input": {"node": KEY, "parm": "exposure", "value": 5},
                              "found": [{**FOUND, "op": "set_parm"}], "more": 0})
    asked._send("it's fine as it is")
    assert asked._send(line + ".") is True
    assert asked.calls == [] and "Change it anyway?" in asked.said[-1]
    asked._send("yes")
    assert asked.calls == [("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 5})]


def test_a_yes_to_a_reply_about_the_held_change_asks_and_does_not_run_it(asked, bridge):
    asked._send("no")
    asked._messages[:] = [{"role": "user", "content": "brighter key"}, {"role": "assistant", "content": REFUSED}]
    asked._send("yes, override it")
    assert asked.calls == [] and "Change it anyway?" in asked.said[-1]
    asked._send("yes")
    assert len(asked.calls) == 1
    asked._send("yes")
    assert len(asked.calls) == 1


@pytest.mark.parametrize("node, reply, line", [
    (KEY, "Should I delete key instead?", "yes"),
    (KEY, "Per your decision I left the dome off. Want a rim light too?", "yes"),
    (KEY, "Press the Enter key in the parameter field. Shall I continue with the fog?", "ok"),
    (KEY, "I renamed it to monkey1. Should I add a turntable?", "sure"),
    (KEY, "I set /stage/key exposure to 3 as decided. Want the fill at 2?", "yes please"),
    (KEY, "I can't change the key exposure: a saved decision keeps it at 3. Want a rim light instead?", "yes"),
    (KEY + "/", "Hello there.", "ok"),
])
def test_a_yes_to_another_question_never_brings_the_held_change_back(asked, bridge, monkeypatch, node, reply, line):
    from synapse.panel import prompt_drive
    given = {"node": node, "parm": "exposure", "value": 5}
    prompt_drive.hold(asked, {"tool": "houdini_set_parm", "input": given, "found": [{**FOUND, "op": "set_parm"}], "more": 0})
    asked._send("no")
    monkeypatch.setattr(decision_hold, "conflicts", lambda *_: pytest.fail("the held change was looked up"))
    asked._messages[:] = [{"role": "user", "content": "x"}, {"role": "assistant", "content": reply}]
    asked._send(line)
    assert asked.calls == [] and "Change it anyway?" not in asked.said[-1]


def test_a_refusal_may_name_only_the_parameter(asked, bridge):
    # The local model's own words in the window check, with this test's node.
    asked._send("no")
    asked._messages[:] = [{"role": "user", "content": "x"}, {"role": "assistant", "content":
        "I can't set the exposure to 5. That change is held because it conflicts with the saved decision to keep it at 3.\n\n"
        "If you want to go ahead anyway, you can change it manually in Houdini or let me know to override the decision."}]
    asked._send("yes")
    assert asked.calls == [] and "Change it anyway?" in asked.said[-1]


def test_the_declined_change_is_forgotten_once_the_talk_moves_on(asked, bridge):
    asked._send("no")
    asked._messages[:] = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "The dome light is on."}]
    asked._send("thanks, and what is the fill at?")
    asked._messages[:] = [{"role": "user", "content": "x"}, {"role": "assistant", "content": REFUSED}]
    asked._send("yes")
    assert asked.calls == [] and "Change it anyway?" not in asked.said[-1]


def test_a_yes_about_something_else_does_not_bring_the_held_change_back(asked, bridge):
    asked._send("no")
    asked._messages[:] = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "The dome light is on."}]
    asked._send("yes")
    assert asked.calls == [] and "Nothing is waiting" in asked.said[-1]


def test_a_decision_that_no_longer_stands_is_not_asked_about(asked, bridge, monkeypatch):
    asked._send("no")
    monkeypatch.setattr(bridge, "LINKS", {})
    asked._messages[:] = [{"role": "user", "content": "x"}, {"role": "assistant", "content": REFUSED}]
    asked._send("yes")
    assert asked.calls == [] and "Change it anyway?" not in asked.said[-1]


def test_a_failed_change_is_not_called_done(asked):
    asked._held_tool_call = lambda tool, given: (None, "The node is locked.")
    asked._send("yes")
    assert asked.said[-1] == "The change was not made. The node is locked."


# -- the panel is closed while the question waits -------------------------------------------

@pytest.fixture
def reopen(asked, bridge, monkeypatch):  # noqa: F811
    """Ask with a stored chat, then open the panel again from what was stored."""
    from synapse.panel import prompt_drive
    from synapse.server import session_store
    disk = {}
    monkeypatch.setattr(session_store, "save_conversation_pinned",
                        lambda messages, path: disk.update(chat=json.dumps(messages)) or True)
    scene = {"hip": "/shot/a.hip", "id": 7}
    monkeypatch.setattr(prompt_drive, "_hip", lambda: scene["hip"])
    monkeypatch.setattr(prompt_drive, "_node_id", lambda given: scene["id"], raising=False)
    asked._messages[:] = [{"role": "user", "content": "brighter"}, {"role": "assistant", "content": decision_hold.HELD}]
    given = {"node": KEY, "parm": "exposure", "value": 5}
    asked._last_request_text = "set the exposure on key to 5"
    prompt_drive.hold(asked, {"tool": "houdini_set_parm", "input": given, "found": [{**FOUND, "op": "set_parm"}], "more": 0})
    asked.disk, asked.scene = disk, scene

    def again(restarted=False, **moved):
        scene.update(moved)
        if restarted:
            __import__("synapse.panel.prompt_drive", fromlist=["x"])._WAITING.clear()
        asked._messages = json.loads(disk["chat"])
        asked._prompt_talk = asked._prompt_declined = None
        asked._prompt_hip = ""
        return asked
    return again


def test_a_yes_after_the_panel_is_reopened_makes_the_change_once(reopen):
    p = reopen()
    p._send("yes")
    assert p.calls == [("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 5})]
    p._send("yes")
    reopen()._send("yes")
    assert len(p.calls) == 1


def test_a_yes_in_two_panels_makes_the_change_once(reopen):
    p = reopen()
    first = json.loads(p.disk["chat"])
    p._send("yes")
    p._messages, p._prompt_talk = first, None           # the other panel never heard of that
    p._send("yes")
    assert len(p.calls) == 1 and "Change it anyway?" in p.said[-1]


def test_two_panels_that_both_show_it_run_it_once(reopen):
    from synapse.panel import prompt_drive
    p = reopen()
    question = prompt_drive._question(list(prompt_drive._WAITING.values())[-1]["values"])
    prompt_drive._settle(p, question)                   # answered over there
    prompt_drive.held(p, question.values)
    assert p.calls == [] and p.said[-1] == prompt_drive.ANSWERED


@pytest.fixture
def new_modules(monkeypatch):
    """What Houdini does each time a panel opens: the .pypanel's own lines drop the panel's
    modules, so the next import makes new ones. The old ones come back after the test."""
    import sys
    from synapse import panel as package
    from test_panel_reload_memory_owner import invalidate
    from synapse.panel import prompt_drive as first
    modules, names = dict(sys.modules), dict(vars(package))
    waiting = first._WAITING

    def drop():
        old = sys.modules["synapse.panel.prompt_drive"]
        invalidate(sys.modules)
        from synapse.panel import prompt_drive
        assert prompt_drive is not old
        monkeypatch.setattr(prompt_drive, "_hip", old._hip)
        monkeypatch.setattr(prompt_drive, "_node_id", old._node_id)
        return prompt_drive
    yield drop
    waiting.clear()
    for name in [n for n in sys.modules if n.startswith("synapse.panel.")]:
        del sys.modules[name]
    sys.modules.update({n: m for n, m in modules.items() if n.startswith("synapse.panel.")})
    vars(package).clear()
    vars(package).update(names)


def test_one_yes_is_enough_after_houdini_made_the_modules_anew(reopen, new_modules):
    new_modules()
    p = reopen()
    p._send("yes")
    assert p.calls == [("houdini_set_parm", {"node": KEY, "parm": "exposure", "value": 5})]
    p._send("yes")
    new_modules()
    reopen()._send("yes")
    assert len(p.calls) == 1


def test_two_panels_with_modules_of_their_own_run_it_once(reopen, new_modules):
    from synapse.panel import prompt_drive as first
    p = reopen()
    chat = json.loads(p.disk["chat"])
    second = new_modules()
    held = list(second._WAITING.values())[-1]["values"]
    second.held(p, dict(held))
    p._messages = chat
    first.held(p, dict(held))
    assert len(p.calls) == 1 and p.said[-1] == first.ANSWERED


def test_another_scene_expires_it_after_new_modules_too(reopen, new_modules):
    new_modules()
    p = reopen(hip="/shot/b.hip")
    p._send("yes")
    assert p.calls == [] and "has expired" in p.said[-1]


def test_what_outlives_the_modules_holds_plain_values_only(reopen):
    from synapse.panel import prompt_drive
    assert prompt_drive._WAITING and json.loads(json.dumps(prompt_drive._WAITING)) == prompt_drive._WAITING


def test_after_a_restart_a_yes_only_asks_again(reopen):
    p = reopen(restarted=True)
    p._send("yes")
    assert p.calls == [] and "Change it anyway?" in p.said[-1] and "was not used" in p.said[-2]
    p._send("yes")
    assert len(p.calls) == 1
    reopen(restarted=True)._send("yes")
    assert len(p.calls) == 1


def test_after_a_restart_the_same_request_asks_again_without_the_model(reopen):
    p = reopen(restarted=True)
    p._send("set the exposure on key to 5")
    assert p.calls == [] and "Change it anyway?" in p.said[-1]
    p._send("yes")
    assert len(p.calls) == 1


@pytest.mark.parametrize("moved", [{"hip": "/shot/b.hip"}, {"id": 8}])
def test_a_yes_never_reaches_another_scene(reopen, moved):
    p = reopen(**moved)
    p._send("yes")
    assert p.calls == []
    assert ("has expired" if "hip" in moved else "Change it anyway?") in p.said[-1]


def test_a_no_is_remembered_after_the_panel_is_reopened(reopen):
    reopen()._send("no")
    p = reopen()
    p._send("yes")
    assert p.calls == [] and "Nothing is waiting" in p.said[-1]


def test_the_question_is_not_brought_back_once_the_chat_went_on(reopen):
    p = reopen()
    p._messages += [{"role": "user", "content": "x"}, {"role": "assistant", "content": "The dome is on."}]
    p._send("yes")
    assert p.calls == [] and "Nothing is waiting" in p.said[-1]


# -- with the real saved decisions --------------------------------------------------------

def test_the_real_check_and_the_question_agree(monkeypatch):
    from synapse.memory import decision_links as links
    from synapse.server import main_thread
    from synapse.session import tracker
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    lamp = {"id": "d9", "decision": "Key exposure stays at 3", "reasoning": "it blew out", "date": "2026-12-01T10:00:00",
            "decided_by": "", "node": "/stage/lights/key", "parm": "exposure", "decided": 3, "asked": None, "op": "delete"}
    assert hasattr(links, "who_decided") and hasattr(tracker.SynapseBridge, "handle_decision_check")
    monkeypatch.setattr(tracker, "get_bridge", lambda: SimpleNamespace(handle_decision_check=lambda _: {"conflicts": [lamp]}))
    text = decision_hold.plan(decision_hold.conflicts("houdini_delete_node", {"node": "/stage/lights"}))
    assert "This would delete /stage/lights, and /stage/lights/key is inside it." in text
    assert "Decided on 2026-12-01: " in text
