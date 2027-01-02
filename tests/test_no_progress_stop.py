"""L4: a turn that has stopped changing the scene ends early, in words.

12-09: six of the day's 15 panel prompts ran to the 25-round cap and took
698 s of the 822 s total; the model re-inspected the same nodes 10-16 times.
Pinned here (panel/progress_watch.py, panel/claude_worker.py), on the real
worker with the MCP dispatch faked:

- once the turn has tried a write, 4 rounds in a row without a successful
  scene change, then another tool call: the turn ends before that call runs,
  outcome "no_progress";
- the same call with the same arguments a fourth time with no new call in
  between: the same; a repeat of a read that already answered is not run
  (the model gets the earlier answer and is asked to narrow), and the next
  ask after that reply ends the turn;
- a read-only question is never stopped by the rounds rule, however many
  nodes it reads;
- the two read rounds right after a failed write are not counted (5.105.7
  seat request A), and a read-only loop still stops;
- nodes a failed build left in the scene are named in the stop (request B);
- a no-op write and a failed write are not a change; a write that landed
  with misses is;
- a real change clears both counts;
- the history ends on an assistant message with no unpaired tool call.
"""
from __future__ import annotations

import json
import os
import sys
from unittest.mock import MagicMock

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_ROOT, os.path.join(_ROOT, "python"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401


class _Provider:
    id = "fake"
    model_identity = "fake-model-1"

    def __init__(self, script):
        self._script = list(script)
        self.last_usage = None
        self.calls = 0

    def resolve_key(self):
        return "key"

    def key_error_message(self):
        return "no key"

    def stream(self, **_kw):
        self.calls += 1
        return self._script.pop(0)


def _read(i, node=None):
    return ("tool_use", [{"type": "tool_use", "id": "r%d" % i, "name": "synapse_inspect_node",
                          "input": {"node": node or "/stage/node_%d" % i}}])


def _write(i, parm="tx"):
    return ("tool_use", [{"type": "tool_use", "id": "w%d" % i, "name": "houdini_set_parm",
                          "input": {"node": "/stage/node_%d" % i, "parm": parm, "value": i}}])


_ANSWER = ("end_turn", [{"type": "text", "text": "Here is what I found."}])
_NOOP = {"status": "ok", "noop_warning": {"stage_unchanged": True, "inactive_parms": [],
                                          "note": "the write landed but the stage did not change"}}


@pytest.fixture
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "usage" / "turns.jsonl"
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(path))
    monkeypatch.delenv("SYNAPSE_NO_PROGRESS_ROUNDS", raising=False)
    monkeypatch.delenv("SYNAPSE_REPEAT_CALLS", raising=False)
    return path


def _run(cw, monkeypatch, script, results=None):
    """Run one turn. ``results`` maps a tool name to the payload the fake MCP
    dispatch returns (default: a plain success)."""
    ran = []

    def dispatch(name, tool_input):
        ran.append((name, json.dumps(tool_input, sort_keys=True)))
        payload = (results or {}).get(name, {"status": "ok"})
        return payload(tool_input) if callable(payload) else payload
    monkeypatch.setattr(cw, "try_mcp_tool_call", dispatch)
    provider = _Provider(script)
    worker = cw.ClaudeWorker([{"role": "user", "content": "Fix the key light."}], tools=[],
                             provider=provider, enforce_worker_policy=False)
    for sig in ("tool_status", "activity_changed", "token_received",
                "stream_done", "stream_error"):
        setattr(worker, sig, MagicMock())
    worker._conversation_loop("key")
    return worker, ran, provider


def _row(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1
    return rows[0]


def _text(worker):
    return "".join(call.args[0] for call in worker.token_received.emit.call_args_list)


def _no_unpaired_call(messages):
    calls = {b["id"] for m in messages if m["role"] == "assistant" and isinstance(m["content"], list)
             for b in m["content"] if b.get("type") == "tool_use"}
    results = {b["tool_use_id"] for m in messages if m["role"] == "user" and isinstance(m["content"], list)
               for b in m["content"] if b.get("type") == "tool_result"}
    return calls == results


def test_four_rounds_without_a_change_then_another_call_ends_the_turn(claude_worker_module, ledger_path,
                                                                       monkeypatch):
    cw = claude_worker_module
    # A write that changed nothing, then reads that do not fix it.
    script = [_write(0)] + [_read(i) for i in range(1, 6)] + [_ANSWER]
    worker, ran, provider = _run(cw, monkeypatch, script, {"houdini_set_parm": _NOOP})
    assert len(ran) == 4 and provider.calls == 5           # the fifth request's call never ran
    row = _row(ledger_path)
    assert row["outcome"] == "no_progress"
    assert row["no_progress"] == {"reason": "rounds", "rounds": 4}
    last = worker._messages[-1]
    assert last["role"] == "assistant" and last["content"][-1]["type"] == "text"
    assert _no_unpaired_call(worker._messages)
    said = _text(worker)
    assert "changed nothing in the scene" in said and "What I tried:" in said
    assert "synapse_inspect_node" in said and "/stage/node_3" in said


def test_a_read_only_question_that_answers_is_not_stopped(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    worker, ran, _ = _run(cw, monkeypatch, [_read(i) for i in range(4)] + [_ANSWER])
    assert len(ran) == 4
    assert _row(ledger_path)["outcome"] == "completed"
    assert worker._messages[-1]["content"][0]["text"] == "Here is what I found."


def test_a_question_that_walks_many_nodes_round_by_round_is_not_stopped(claude_worker_module,
                                                                        ledger_path, monkeypatch):
    """Review: five rounds of reads on different nodes stopped at round five.
    A turn that has only read is a question, not a stalled build."""
    cw = claude_worker_module
    script = [_read(i) for i in range(10)] + [_read(0), _read(1), _ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 12 and _row(ledger_path)["outcome"] == "completed"


def test_a_question_that_reads_one_node_twice_gets_the_answer_and_is_not_stopped(
        claude_worker_module, ledger_path, monkeypatch):
    # Was: three identical reads all ran. Now the second is answered from the
    # first without running (the repeat reply), and the turn still answers.
    cw = claude_worker_module
    script = [_read(i, "/stage/key") for i in range(2)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    row = _row(ledger_path)
    assert len(ran) == 1 and row["outcome"] == "completed" and row["repeat_replies"] == 1


def test_the_same_read_a_third_time_ends_the_turn(claude_worker_module, ledger_path, monkeypatch):
    # Was: the fourth identical read ended the turn after three ran. A read
    # now runs once, is answered once by the repeat reply, and the third ask stops.
    cw = claude_worker_module
    script = [_read(i, "/stage/key") for i in range(4)] + [_ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 1
    row = _row(ledger_path)
    assert row["outcome"] == "no_progress"
    assert row["no_progress"] == {"reason": "repeat", "call": "synapse_inspect_node", "times": 3,
                                  "nudged": True}
    assert "for the third time" in _text(worker)
    assert _no_unpaired_call(worker._messages)


def test_a_loop_over_the_same_two_nodes_ends_the_turn(claude_worker_module, ledger_path, monkeypatch):
    """Nothing new between the repeats: reading A, B, A, B... is a loop."""
    cw = claude_worker_module
    # Was: 7 ran, stopped at the fourth ask. Now A, B, A run; B and A get the
    # repeat reply; the next B ends the turn.
    script = [_read(i, "/stage/%s" % "ab"[i % 2]) for i in range(12)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 3
    assert _row(ledger_path)["no_progress"] == {"reason": "repeat", "call": "synapse_inspect_node",
                                                "times": 3, "nudged": True}


def test_two_identical_calls_in_one_response_count_twice(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    twice = ("tool_use", [
        {"type": "tool_use", "id": "a", "name": "synapse_inspect_node", "input": {"node": "/stage/k"}},
        {"type": "tool_use", "id": "b", "name": "synapse_inspect_node", "input": {"node": "/stage/k"}}])
    # Was: two reads then the pair. Now the first of the pair gets the repeat
    # reply and the second, in the same response, ends the turn.
    worker, ran, _ = _run(cw, monkeypatch, [_read(0, "/stage/k"), twice, _ANSWER])
    assert len(ran) == 1 and _row(ledger_path)["outcome"] == "no_progress"
    assert _row(ledger_path)["no_progress"]["times"] == 3


def test_a_write_loop_that_changes_nothing_ends_the_turn(claude_worker_module, ledger_path, monkeypatch):
    """Writes that change nothing, each followed by a read of a new node: the
    repeat rule never fires, the rounds rule does."""
    cw = claude_worker_module
    script = []
    for i in range(6):
        script += [_write(i, parm="p%d" % i), _read(10 + i)]
    _, ran, _ = _run(cw, monkeypatch, script + [_ANSWER], {"houdini_set_parm": _NOOP})
    assert len(ran) == 4
    assert _row(ledger_path)["no_progress"] == {"reason": "rounds", "rounds": 4}


def test_a_real_change_clears_both_counts(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    # Read, write, read the same node again: a check of the change, every time.
    script = []
    for i in range(4):
        script += [_read(10 + i, "/stage/key"), _write(i)]
    # Three reads, a write, three reads, a write: never four idle rounds.
    script += [_read(20), _read(21), _read(22), _write(9), _read(23), _read(24), _read(25), _ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == len(script) - 1
    assert _row(ledger_path)["outcome"] == "completed"


@pytest.mark.parametrize("payload", [
    {"status": "ok", "noop_warning": {"stage_unchanged": True, "inactive_parms": [],
                                      "note": "the write landed but the stage did not change"}},
    {"status": "ok", "unchanged": "It held this value already, so nothing was written."},
], ids=["noop", "held it already"])
def test_a_write_that_changed_nothing_is_not_progress(claude_worker_module, ledger_path, monkeypatch,
                                                      payload):
    cw = claude_worker_module
    script = [_write(i, parm="p%d" % i) for i in range(6)] + [_ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script, {"houdini_set_parm": payload})
    assert len(ran) == 4 and _row(ledger_path)["outcome"] == "no_progress"
    assert "changed nothing it was meant to" in _text(worker) or "ran with misses" in _text(worker)


def test_the_same_write_again_and_again_ends_the_turn(claude_worker_module, ledger_path, monkeypatch):
    """A local model sent one houdini_set_parm four times, and each was its own undo step."""
    answers = iter([{"status": "ok"}] + [{"status": "ok", "unchanged": "It held this value already."}] * 9)
    _, ran, _ = _run(claude_worker_module, monkeypatch, [_write(1) for _ in range(9)] + [_ANSWER],
                     {"houdini_set_parm": lambda _given: next(answers)})
    assert len(ran) <= 4 and _row(ledger_path)["outcome"] == "no_progress"


def test_a_failed_write_is_not_progress(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module

    def refuse(name, tool_input):
        raise RuntimeError("Node not found: %s" % tool_input["node"])
    monkeypatch.setattr(cw, "try_mcp_tool_call", refuse)
    provider = _Provider([_write(i) for i in range(6)] + [_ANSWER])
    worker = cw.ClaudeWorker([{"role": "user", "content": "Fix it."}], tools=[],
                             provider=provider, enforce_worker_policy=False)
    for sig in ("tool_status", "activity_changed", "token_received", "stream_done", "stream_error"):
        setattr(worker, sig, MagicMock())
    worker._conversation_loop("key")
    assert provider.calls == 5 and _row(ledger_path)["outcome"] == "no_progress"
    assert "failed" in _text(worker)


def test_a_steady_build_runs_to_its_answer(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    script = [_write(i) for i in range(12)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 12 and _row(ledger_path)["outcome"] == "completed"


def test_the_limits_can_be_changed_and_switched_off(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    monkeypatch.setenv("SYNAPSE_NO_PROGRESS_ROUNDS", "0")
    monkeypatch.setenv("SYNAPSE_REPEAT_CALLS", "0")
    script = [_read(i, "/stage/key") for i in range(8)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 8 and _row(ledger_path)["outcome"] == "completed"
    ledger_path.unlink()
    monkeypatch.setenv("SYNAPSE_NO_PROGRESS_ROUNDS", "2")
    monkeypatch.delenv("SYNAPSE_REPEAT_CALLS")
    script = [_write(i, parm="p%d" % i) for i in range(5)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script, {"houdini_set_parm": _NOOP})
    assert len(ran) == 2 and _row(ledger_path)["outcome"] == "no_progress"


def test_the_round_cap_still_wins_on_the_last_round(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    monkeypatch.setattr(cw, "_MAX_TOOL_ITERATIONS", 3)
    script = [_read(0, "/stage/key"), _read(1, "/stage/key"), _read(2, "/stage/key")]
    _, ran, _ = _run(cw, monkeypatch, script)
    # Was 2 ran: the second identical read now gets the repeat reply instead.
    assert len(ran) == 1 and _row(ledger_path)["outcome"] == "cap_hit"


def test_a_headless_turn_opens_and_closes_a_request_record(claude_worker_module, ledger_path,
                                                             monkeypatch):
    """run_turn_blocking (harness/bench) skips run(); it opens the same
    request record run() does, so the delete and unlock rules judge it alike."""
    cw = claude_worker_module
    from synapse.core import request_scope
    seen = []

    class _Seeing(_Provider):
        def stream(self, **kw):
            seen.append([s.label for s in request_scope.active_scopes()])
            return super().stream(**kw)
    cw.run_turn_blocking("Hi.", timeout=30, system_prompt="BASE", provider=_Seeing([_ANSWER]))
    assert len(seen) == 1 and "headless" in seen[0]
    assert not any(s.label == "headless" for s in request_scope.active_scopes())


def test_a_headless_turn_fits_the_models_window_as_the_panel_does(claude_worker_module, ledger_path,
                                                                  monkeypatch):
    from synapse.panel.system_prompt import build_system_prompt
    sent = {}

    def turn(window):
        class _Sized(_Provider):
            def context_window(self):
                return window

            def stream(self, **kw):
                sent[window] = len(kw["tools"]), len(str(kw["system"]))
                return super().stream(**kw)
        claude_worker_module.run_turn_blocking(
            "Hi.", timeout=30, provider=_Sized([_ANSWER]),
            system_prompt=build_system_prompt({"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"}))
    turn(16384)
    turn(200000)
    assert sent[16384][0] < 20 < sent[200000][0]
    assert sent[16384][1] < sent[200000][1]


def test_a_why_question_reaches_the_model_with_the_record_and_the_scene(claude_worker_module, ledger_path,
                                                                         monkeypatch):
    from synapse.panel.system_prompt import build_system_prompt
    cw, sent, ran = claude_worker_module, [], []
    found = json.dumps({"found": True, "count": 1, "matches": [{"id": "d", "summary": "Second key added", "content": "x", "date": "2026-11-10"}]})

    def run(self, block):
        ran.append(block["name"])
        return {"type": "tool_result", "tool_use_id": block["id"], "content": found, "is_error": False}
    monkeypatch.setattr(cw.ClaudeWorker, "_execute_tool_block", run)

    class _Small(_Provider):
        def context_window(self):
            return 16384

        def context_window_source(self):
            return "llama.cpp /props"

        def stream(self, **kw):
            sent.append(json.dumps(kw["messages"]))
            return super().stream(**kw)
    done = cw.run_turn_blocking(
        "Why did we add a second key light?", timeout=30, provider=_Small([_ANSWER]),
        system_prompt=build_system_prompt({"network": "/stage/lookdev", "selection": [], "frame": 1, "hip": "a.hip"}))
    assert ran == ["synapse_recall"] and len(sent) == 1
    assert "Second key added" in sent[0] and "/stage/lookdev" in sent[0]
    assert [m["role"] for m in done] == ["user", "assistant", "user", "assistant"]


def test_a_build_that_opens_with_reads_gets_its_first_write(claude_worker_module, ledger_path,
                                                            monkeypatch):
    cw = claude_worker_module
    script = [_read(i) for i in range(4)] + [_write(0), _write(1), _ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 6 and _row(ledger_path)["outcome"] == "completed"


def test_a_decision_record_is_not_a_scene_change(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module

    def decide(i):
        return ("tool_use", [{"type": "tool_use", "id": "d%d" % i, "name": "synapse_decide",
                              "input": {"decision": "use a dome light %d" % i}}])
    script = [decide(i) for i in range(4)] + [_read(9), _ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 4 and _row(ledger_path)["outcome"] == "no_progress"


def test_what_counts_as_a_scene_change_on_the_short_roster():
    """The rounds rule reads bridge_adapter.is_read_only (the bridge-skip
    list) less progress_watch.NOT_SCENE_CHANGES. Pinned for the 15 tools a
    16,384-token model is offered, so a new tool is classified on purpose."""
    from synapse.panel import worker_policy as wp
    from synapse.panel.progress_watch import ProgressWatch
    from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
    watch = ProgressWatch()
    roster = [t["name"] for t in wp.fit_roster_to_window(get_anthropic_tools_for_worker(), 16384)]
    changes = sorted(name for name in roster if watch._changes_scene(name))
    assert changes == sorted([
        "houdini_assign_material", "houdini_connect_nodes", "houdini_create_material",
        "houdini_create_node", "houdini_delete_node", "houdini_layout_network",
        "houdini_set_parm", "synapse_light_by_role", "synapse_solaris_build_graph"])


def _exec(i, code=None):
    return ("tool_use", [{"type": "tool_use", "id": "x%d" % i, "name": "houdini_execute_python",
                          "input": {"content": code or "print(hou.node('/stage/n%d').parms())" % i}}])


def _hashes(before, after):
    return {"status": "ok", "_integrity": {"scene_hash_before": before, "scene_hash_after": after,
                                           "fidelity": 1.0}}


def test_python_that_only_reads_is_not_progress(claude_worker_module, ledger_path, monkeypatch):
    """Review: execute_python reads counted as scene changes, so L4 never
    fired on them. With no hash in the result, a run is not progress."""
    cw = claude_worker_module
    _, ran, _ = _run(cw, monkeypatch, [_exec(i) for i in range(25)] + [_ANSWER])
    assert len(ran) == 4
    assert _row(ledger_path)["no_progress"] == {"reason": "rounds", "rounds": 4}
    ledger_path.unlink()
    _, ran, _ = _run(cw, monkeypatch, [_exec(i, "print(1)") for i in range(25)] + [_ANSWER])
    assert len(ran) == 3
    assert _row(ledger_path)["no_progress"]["reason"] == "repeat"


def test_python_whose_hashes_moved_is_progress(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    _, ran, _ = _run(cw, monkeypatch, [_exec(i) for i in range(8)] + [_ANSWER],
                     {"houdini_execute_python": lambda tool_input: _hashes("aa", "bb")})
    assert len(ran) == 8 and _row(ledger_path)["outcome"] == "completed"
    ledger_path.unlink()
    _, ran, _ = _run(cw, monkeypatch, [_exec(i) for i in range(8)] + [_ANSWER],
                     {"houdini_execute_python": lambda tool_input: _hashes("aa", "aa")})
    assert len(ran) == 4 and _row(ledger_path)["outcome"] == "no_progress"


def test_scene_changed_reads_the_integrity_block():
    from synapse.panel.progress_watch import scene_changed
    assert scene_changed(_hashes("a", "b")) is True
    assert scene_changed(_hashes("a", "a")) is False
    assert scene_changed(_hashes("a", "")) is None            # hash not taken
    assert scene_changed({"status": "ok"}) is None
    nested = {"content": [{"type": "text", "text": json.dumps(_hashes("1", "2"))}]}
    assert scene_changed(nested) is True
    assert scene_changed("text") is None


def _build(i):
    return ("tool_use", [{"type": "tool_use", "id": "b%d" % i, "name": "synapse_solaris_build_graph",
                          "input": {"graph": i}}])


_PARTIAL = {"status": "ok", "parms_missed": ["key.exposure", "rim.color"]}


def test_a_build_with_misses_changed_the_scene(claude_worker_module, ledger_path, monkeypatch):
    """Review: a partial build_graph (misses, no noop_warning) made nodes, yet
    it did not reset the counts or the idle rounds."""
    cw = claude_worker_module
    x = "/stage/x"
    script = [_read(0, x), _read(1, x), _build(0), _read(2, x), _ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script, {"synapse_solaris_build_graph": _PARTIAL})
    # Was 4: the second read of x gets the repeat reply; after the build the
    # read of x runs again (a third ask with no change between would stop).
    assert len(ran) == 3 and _row(ledger_path)["outcome"] == "completed"
    ledger_path.unlink()
    # The rounds rule: a write that changed nothing arms it, three reads
    # follow, then the partial build; the reads after it are checks of it.
    script = [_write(0), _read(1), _read(2), _build(0), _read(3), _read(4), _read(5), _ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script,
                     {"houdini_set_parm": _NOOP, "synapse_solaris_build_graph": _PARTIAL})
    assert len(ran) == 7 and _row(ledger_path)["outcome"] == "completed"
    ledger_path.unlink()
    # The same with the integrity hash unmoved: it does not overrule the write.
    unmoved = dict(_PARTIAL, _integrity={"scene_hash_before": "aa", "scene_hash_after": "aa"})
    _, ran, _ = _run(cw, monkeypatch, script,
                     {"houdini_set_parm": _NOOP, "synapse_solaris_build_graph": unmoved})
    assert len(ran) == 7 and _row(ledger_path)["outcome"] == "completed"


def _gw(i, inner, args):
    return ("tool_use", [{"type": "tool_use", "id": "g%d" % i, "name": "synapse_call_tool",
                          "input": {"name": inner, "args": args}}])


def test_a_gateway_read_is_judged_as_the_read_it_runs(claude_worker_module, ledger_path, monkeypatch):
    """A synapse_call_tool read is a read of its inner tool, with the direct
    call's repeat key (args sent as an object or as a JSON string), not a
    write that changed the scene."""
    cw = claude_worker_module
    key = {"node": "/stage/key"}
    script = [_read(0, "/stage/key"), _gw(1, "synapse_inspect_node", key), _read(2, "/stage/key"),
              _gw(3, "synapse_inspect_node", json.dumps(key)), _ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    # Was: three ran, the fourth stopped. The gateway repeat now gets the
    # repeat reply (same key as the direct call) and the third ask stops.
    assert ran == [("synapse_inspect_node", json.dumps(key, sort_keys=True))]
    assert _row(ledger_path)["no_progress"] == {"reason": "repeat", "call": "synapse_inspect_node",
                                                "times": 3, "nudged": True}


def test_a_question_asked_through_the_gateway_is_not_stopped(claude_worker_module, ledger_path,
                                                             monkeypatch):
    cw = claude_worker_module
    script = [_gw(i, "synapse_inspect_node", {"node": "/stage/n%d" % i}) for i in range(10)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 10 and _row(ledger_path)["outcome"] == "completed"


def test_gateway_writes_are_judged_as_the_write_they_run(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    write = {"node": "/stage/key", "parm": "tx", "value": 1}
    # A write that changed nothing arms the rounds rule; gateway reads do not reset it.
    script = [_gw(0, "houdini_set_parm", write)] + [
        _gw(i, "synapse_inspect_node", {"node": "/stage/n%d" % i}) for i in range(1, 6)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script, {"houdini_set_parm": _NOOP})
    assert len(ran) == 4 and _row(ledger_path)["no_progress"] == {"reason": "rounds", "rounds": 4}
    ledger_path.unlink()
    # A gateway write that landed is a change: a steady build runs to its answer.
    script = [_gw(i, "houdini_set_parm", dict(write, value=i)) for i in range(8)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 8 and _row(ledger_path)["outcome"] == "completed"


def test_a_gateway_call_that_names_no_tool_is_not_a_write():
    from synapse.panel.progress_watch import ProgressWatch, effective_call
    assert effective_call({"name": "synapse_call_tool", "input": {"args": {}}})[0] == "synapse_call_tool"
    watch = ProgressWatch(is_read_only=lambda name: name == "synapse_inspect_node")
    watch.record({"name": "synapse_call_tool", "input": {"name": " "}}, True, None, False)
    watch.record({"name": "synapse_find_tool", "input": {"query": "light"}}, False, 0, False)
    watch.end_round(2)
    assert not watch.armed and watch.idle_rounds == 0


# -- 5.105.7 seat run, candidate 1 (12-09): requests A-D -----------------------

def _call(i, name, **args):
    return {"type": "tool_use", "id": "s%d" % i, "name": name, "input": args}


def _lookup(i, query="light", context="lop", **more):
    return ("tool_use", [_call(i, "synapse_knowledge_lookup", query=query, context=context, **more)])


_LOOKUP_ANSWER = ("lop/light: intensity, exposure, color ... "
                  "Ask again with parm=<the artist's words> for one parameter.")


def _left_karma_error():
    """The failed build's text, from the real handler wording."""
    from synapse.server.handlers_solaris_graph import _badge_failure_error
    error = _badge_failure_error("1 new node(s) showed an error badge after cooking: "
                                 "/stage/karma: Unable to evaluate the camera", False, True)
    return "%s -- %s" % (error, getattr(error, "suggestion", ""))


def _replay(watch, rounds):
    """Drive a watch as the worker does. ``rounds``: lists of (block, is_error,
    result text). Returns (stop or None, indices of rounds that ran, replies)."""
    ran, replies = [], []
    for number, calls in enumerate(rounds):
        stop = watch.check([block for block, _, _ in calls])
        if stop is not None:
            return stop, ran, replies
        for index, (block, is_error, text) in enumerate(calls):
            if index in watch.nudges:
                replies.append(watch.nudges[index])
                watch.record_nudge(block)
            else:
                watch.record(block, is_error, 0, False, result=text)
        watch.end_round(len(calls))
        ran.append(number)
    return None, ran, replies


def _watch():
    from synapse.panel.progress_watch import ProgressWatch
    return ProgressWatch()


def test_seat_a_the_round_after_the_lookup_runs(ledger_path):
    set_parm = _call(1, "houdini_set_parm", node="/stage/cam", parm="focal", value=35)
    rounds = [
        [(_call(0, "synapse_solaris_build_graph", graph=1), False, "{}")],
        [(set_parm, True, "parm not found: focal")],
        [(_call(2, "synapse_inspect_node", node="/stage/cam"), False, "{}")],
        [(dict(set_parm, id="s3"), True, "parm not found: focal")],
        [(_call(4, "synapse_knowledge_lookup", query="camera", context="lop"), False, "focalLength")],
        [(_call(5, "houdini_set_parm", node="/stage/cam", parm="focalLength", value=35), False, "{}")],
    ]
    stop, ran, _ = _replay(_watch(), rounds)
    assert stop is None and ran == [0, 1, 2, 3, 4, 5]


def test_seat_a_on_the_worker(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    bad = {"node": "/stage/cam", "parm": "focal", "value": 35}

    def set_parm(tool_input):
        if tool_input["parm"] == "focal":
            return {"isError": True, "content": [{"type": "text", "text": "parm not found: focal"}]}
        return {"status": "ok"}
    script = [("tool_use", [_call(0, "synapse_solaris_build_graph", graph=1)]),
              ("tool_use", [_call(1, "houdini_set_parm", **bad)]),
              ("tool_use", [_call(2, "synapse_inspect_node", node="/stage/cam")]),
              ("tool_use", [_call(3, "houdini_set_parm", **bad)]),
              ("tool_use", [_call(4, "synapse_knowledge_lookup", query="camera", context="lop")]),
              ("tool_use", [_call(5, "houdini_set_parm", node="/stage/cam", parm="focalLength",
                                  value=35)]),
              _ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script, {"houdini_set_parm": set_parm})
    assert len(ran) == 6 and ran[-1][0] == "houdini_set_parm" and "focalLength" in ran[-1][1]
    assert _row(ledger_path)["outcome"] == "completed"


def test_a_read_only_loop_after_a_failed_write_still_stops():
    """Two read rounds are forgiven after the failed write; then reads count."""
    rounds = [[(_call(0, "houdini_set_parm", node="/stage/a", parm="x", value=1), True, "no")]]
    rounds += [[(_call(i, "synapse_inspect_node", node="/stage/n%d" % i), False, "{}")]
               for i in range(1, 20)]
    stop, ran, _ = _replay(_watch(), rounds)
    # The write (1) + 2 forgiven reads + 3 counted reads = 4 counted rounds.
    assert stop == {"reason": "rounds", "rounds": 6} and ran == [0, 1, 2, 3, 4, 5]


def test_seat_b_the_stop_names_the_node_a_failed_build_left(claude_worker_module, ledger_path,
                                                           monkeypatch):
    cw = claude_worker_module
    left = _left_karma_error()
    builds = iter([left] + ["invalid graph: no output node"] * 10)

    def build(_tool_input):
        return {"isError": True, "content": [{"type": "text", "text": next(builds)}]}
    script = [_lookup(0, "karma"), _lookup(1, "camera"),
              ("tool_use", [_call(2, "synapse_solaris_build_graph", graph=1)]),
              ("tool_use", [_call(3, "synapse_solaris_build_graph", graph=2)]),
              ("tool_use", [_call(4, "synapse_inspect_scene")]),
              ("tool_use", [_call(5, "synapse_inspect_scene")]),
              ("tool_use", [_call(6, "synapse_solaris_build_graph", graph=3)]),
              ("tool_use", [_call(7, "synapse_inspect_scene", depth=2)]),
              _ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script, {"synapse_solaris_build_graph": build})
    row = _row(ledger_path)
    assert row["outcome"] == "no_progress" and row["no_progress"]["reason"] == "rounds"
    said = _text(worker)
    assert "/stage/karma was left in the scene" in said
    assert "changed nothing in the scene" not in said
    assert "did not get closer to the request" in said
    assert _no_unpaired_call(worker._messages)


def test_seat_b_on_the_watch():
    left = _left_karma_error()
    rounds = [
        [(_call(0, "synapse_knowledge_lookup", query="karma"), False, "...")],
        [(_call(1, "synapse_knowledge_lookup", query="camera"), False, "...")],
        [(_call(2, "synapse_solaris_build_graph", graph=1), True, left)],
        [(_call(3, "synapse_solaris_build_graph", graph=2), True, "invalid graph")],
        [(_call(4, "synapse_inspect_scene"), False, "{}")],
        [(_call(5, "synapse_inspect_scene"), False, "{}")],
        [(_call(6, "synapse_solaris_build_graph", graph=3), True, "invalid graph")],
        [(_call(7, "synapse_inspect_scene", depth=2), False, "{}")],
    ]
    watch = _watch()
    stop, ran, replies = _replay(watch, rounds)
    assert stop is not None and stop["reason"] == "rounds" and ran == list(range(7))
    assert len(replies) == 1                       # the second identical inspect_scene
    assert watch.left == {"/stage/karma": "was left in the scene by a build that failed and was "
                                          "not rolled back"}
    assert "/stage/karma was left in the scene" in watch.closing_text(stop)


def test_seat_c_the_second_identical_lookup_gets_the_reply_the_third_stops(
        claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    script = [_lookup(i) for i in range(4)] + [_ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script,
                          {"synapse_knowledge_lookup": {"status": "ok", "answer": _LOOKUP_ANSWER}})
    assert len(ran) == 1
    row = _row(ledger_path)
    assert row["no_progress"] == {"reason": "repeat", "call": "synapse_knowledge_lookup",
                                  "times": 3, "nudged": True}
    assert row["repeat_replies"] == 1
    # The reply reached the history intact, after shaping and capping.
    replies = [b["content"] for m in worker._messages if m["role"] == "user"
               and isinstance(m["content"], list) for b in m["content"]
               if b.get("type") == "tool_result" and b.get("tool_use_id") == "s1"]
    assert len(replies) == 1
    reply = replies[0] if isinstance(replies[0], str) else json.dumps(replies[0])
    assert "Not run again" in reply and "parm=<the artist" in reply
    assert "Ask again with parm=" in reply           # the earlier answer, carried along
    assert "for the third time" in _text(worker)
    assert _no_unpaired_call(worker._messages)


def test_seat_c_on_the_watch():
    rounds = [[(_call(i, "synapse_knowledge_lookup", query="light", context="lop"), False,
                _LOOKUP_ANSWER)] for i in range(4)]
    stop, ran, replies = _replay(_watch(), rounds)
    assert ran == [0, 1] and len(replies) == 1
    assert stop["times"] == 3 and stop["nudged"] is True


def test_seat_d_calls_from_an_earlier_request_do_not_count(claude_worker_module, ledger_path,
                                                         monkeypatch):
    """D stopped after two identical lookups with "for the third time". The
    seat ledger row for it is outcome completed / end_turn (the model wrote
    that text, copying C's stop from history). The watch is per request: a
    call the previous request made is not a repeat in this one."""
    cw = claude_worker_module
    camera = {"query": "camera", "context": "lop"}
    earlier = [
        {"role": "user", "content": "What are the camera parms?"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "p0",
                                           "name": "synapse_knowledge_lookup", "input": camera}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p0", "content": "..."}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "p1",
                                           "name": "synapse_knowledge_lookup", "input": camera}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1", "content": "..."}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Here they are."}]},
        {"role": "user", "content": "And the focal length?"},
    ]
    ran = []

    def dispatch(name, tool_input):
        ran.append(name)
        return {"status": "ok"}
    monkeypatch.setattr(cw, "try_mcp_tool_call", dispatch)
    provider = _Provider([_lookup(0, "camera"), _lookup(1, "camera"), _ANSWER])
    worker = cw.ClaudeWorker(earlier, tools=[], provider=provider, enforce_worker_policy=False)
    for sig in ("tool_status", "activity_changed", "token_received", "stream_done", "stream_error"):
        setattr(worker, sig, MagicMock())
    worker._conversation_loop("key")
    row = _row(ledger_path)
    assert ran == ["synapse_knowledge_lookup"]      # the first ask of this request ran
    assert row["outcome"] == "completed" and row["repeat_replies"] == 1


def test_a_failed_read_repeated_is_not_answered_from_memory():
    """Only a successful read is answered by the repeat reply."""
    rounds = [[(_call(i, "synapse_inspect_node", node="/stage/gone"), True, "not found")]
              for i in range(5)]
    stop, ran, replies = _replay(_watch(), rounds)
    assert replies == [] and ran == [0, 1, 2] and stop["times"] == 4


def test_a_status_read_is_never_answered_from_an_earlier_run():
    """A poll's answer moves without a scene change: three polls all run."""
    rounds = [[(_call(i, "synapse_render_farm_status", job="j1"), False, "running %d%%" % i)]
              for i in range(3)]
    stop, ran, replies = _replay(_watch(), rounds)
    assert stop is None and ran == [0, 1, 2] and replies == []
    rounds = [[(_call(i, "tops_get_work_items", node="/tasks/t"), False, "{}")] for i in range(3)]
    stop, ran, replies = _replay(_watch(), rounds)
    assert stop is None and replies == []


def test_a_read_that_failed_then_answered_gets_the_reply_on_its_next_ask():
    read = lambda i: _call(i, "synapse_inspect_node", node="/stage/k")  # noqa: E731
    rounds = [[(read(0), True, "busy")], [(read(1), False, "{}")], [(read(2), False, "{}")]]
    stop, ran, replies = _replay(_watch(), rounds)
    assert stop is None and ran == [0, 1, 2] and len(replies) == 1


def test_a_failed_write_between_two_reads_drops_the_remembered_answer():
    read = lambda i: _call(i, "synapse_inspect_node", node="/stage/k")  # noqa: E731
    write = lambda i: _call(i, "houdini_set_parm", node="/stage/k", parm="tx", value=1)  # noqa: E731
    # The second write is not new, so the read after it is a second ask with
    # nothing new between; the failed write may have changed the node.
    rounds = [[(read(0), False, "{}")], [(write(1), True, "?")], [(read(2), False, "{}")],
              [(write(3), True, "?")], [(read(4), False, "{}")]]
    stop, ran, replies = _replay(_watch(), rounds)
    assert stop is None and ran == [0, 1, 2, 3, 4] and replies == []


# -- the node list in the stop (5.105.7 seat run, defect 2) -----------------------

_SHADERS = ["/stage/assign_matte_grey_shader", "/stage/assign_matte_grey_shader1",
            "/stage/assign_matte_grey_shader2"]


def _made(watch, name, payload, i=1, is_error=False, misses=0, noop=False, **args):
    watch.record(_call(i, name, **args), is_error, misses, noop, result=json.dumps(payload))


def test_assigns_that_reported_misses_are_listed():
    watch = _watch()
    for i, path in enumerate(_SHADERS):
        # As the worker writes it: the misses key leads, material_error follows.
        _made(watch, "houdini_assign_material",
              {"synapse_reported_misses": {"note": "n", "misses": ["material not found"]},
               "node_path": path, "material_path": "/materials/x", "material_error": "material not found"},
              i=i, misses=1, noop=i == 2, prim_pattern="/a", material_path="/materials/x")
    # Siblings that share a name prefix are not inside one another.
    assert watch.left_nodes() == _SHADERS


def test_only_the_topmost_created_node_is_listed():
    watch = _watch()
    _made(watch, "houdini_create_material",
          {"shader_path": "/stage/mat/mat_shader", "matlib_path": "/stage/mat"})
    assert watch.left_nodes() == ["/stage/mat"]
    said = watch.closing_text({"reason": "rounds", "rounds": 4})
    assert "/stage/mat was made in this request." in said and "mat_shader" not in said


@pytest.mark.parametrize("args, payload", [
    ({"node": "/stage/mat"}, {"deleted": "/stage/mat", "name": "mat"}),
    ({"path": "/stage/mat/"}, {"deleted": "/stage/mat/", "name": "mat"}),
    ({"node_path": "/stage/mat"}, {"status": "ok"}),
])
def test_a_deleted_node_and_what_was_in_it_are_not_listed(args, payload):
    watch = _watch()
    _made(watch, "houdini_create_material",
          {"shader_path": "/stage/mat/mat_shader", "matlib_path": "/stage/mat"})
    _made(watch, "houdini_create_node", {"path": "/stage/mat2"}, i=2, type="null")
    _made(watch, "houdini_delete_node", payload, i=3, is_error=True, **args)
    assert watch.left_nodes() == ["/stage/mat", "/stage/mat2"]      # a failed delete removed nothing
    _made(watch, "houdini_delete_node", payload, i=4, **args)
    assert watch.left_nodes() == ["/stage/mat2"]


def test_reused_edited_and_previewed_nodes_are_not_listed():
    watch = _watch()
    _made(watch, "synapse_solaris_build_graph",
          {"status": "updated", "nodes_created": [{"id": "a", "path": "/stage/a"}],
           "nodes_reused": [{"id": "b", "path": "/stage/b"}]})
    _made(watch, "houdini_set_parm", {"node": "/stage/c", "path": "/stage/c"}, i=2, node="/stage/c")
    _made(watch, "synapse_solaris_build_graph",
          {"status": "preview", "dry_run": True, "nodes_created": [{"id": "d", "path": "/stage/d"}]}, i=3)
    assert watch.left_nodes() == ["/stage/a"]


def test_an_assign_through_the_gateway_is_listed_on_the_worker(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    script = [("tool_use", [_gw(1, "houdini_assign_material",
                                {"prim_pattern": "/a", "material_path": "/materials/x"})[1][0]])]
    script += [_write(i) for i in range(2, 8)] + [_ANSWER]
    worker, _, _ = _run(cw, monkeypatch, script, {
        "houdini_assign_material": {"node_path": _SHADERS[0], "material_error": "material not found"},
        "houdini_set_parm": _NOOP})
    assert "%s was made in this request." % _SHADERS[0] in _text(worker)
