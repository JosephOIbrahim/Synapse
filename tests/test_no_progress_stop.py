"""L4: a turn that has stopped changing the scene ends early, in words.

12-09: six of the day's 15 panel prompts ran to the 25-round cap and took
698 s of the 822 s total; the model re-inspected the same nodes 10-16 times.
Pinned here (panel/progress_watch.py, panel/claude_worker.py), on the real
worker with the MCP dispatch faked:

- once the turn has tried a write, 4 rounds in a row without a successful
  scene change, then another tool call: the turn ends before that call runs,
  outcome "no_progress";
- the same call with the same arguments a fourth time with no new call in
  between: the same;
- a read-only question is never stopped by the rounds rule, however many
  nodes it reads, nor for reading one node three times;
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


def test_a_question_that_reads_one_node_three_times_is_not_stopped(claude_worker_module, ledger_path,
                                                                   monkeypatch):
    cw = claude_worker_module
    script = [_read(i, "/stage/key") for i in range(3)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 3 and _row(ledger_path)["outcome"] == "completed"


def test_the_same_call_a_fourth_time_ends_the_turn(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    script = [_read(i, "/stage/key") for i in range(4)] + [_ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 3
    row = _row(ledger_path)
    assert row["outcome"] == "no_progress"
    assert row["no_progress"] == {"reason": "repeat", "call": "synapse_inspect_node", "times": 4}
    assert "for the fourth time" in _text(worker)
    assert _no_unpaired_call(worker._messages)


def test_a_loop_over_the_same_two_nodes_ends_the_turn(claude_worker_module, ledger_path, monkeypatch):
    """Nothing new between the repeats: reading A, B, A, B... is a loop."""
    cw = claude_worker_module
    script = [_read(i, "/stage/%s" % "ab"[i % 2]) for i in range(12)] + [_ANSWER]
    _, ran, _ = _run(cw, monkeypatch, script)
    assert len(ran) == 7
    assert _row(ledger_path)["no_progress"] == {"reason": "repeat", "call": "synapse_inspect_node",
                                                "times": 4}


def test_two_identical_calls_in_one_response_count_twice(claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    twice = ("tool_use", [
        {"type": "tool_use", "id": "a", "name": "synapse_inspect_node", "input": {"node": "/stage/k"}},
        {"type": "tool_use", "id": "b", "name": "synapse_inspect_node", "input": {"node": "/stage/k"}}])
    worker, ran, _ = _run(cw, monkeypatch, [_read(0, "/stage/k"), _read(1, "/stage/k"), twice, _ANSWER])
    assert len(ran) == 2 and _row(ledger_path)["outcome"] == "no_progress"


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
], ids=["noop"])
def test_a_write_that_changed_nothing_is_not_progress(claude_worker_module, ledger_path, monkeypatch,
                                                      payload):
    cw = claude_worker_module
    script = [_write(i, parm="p%d" % i) for i in range(6)] + [_ANSWER]
    worker, ran, _ = _run(cw, monkeypatch, script, {"houdini_set_parm": payload})
    assert len(ran) == 4 and _row(ledger_path)["outcome"] == "no_progress"
    assert "changed nothing it was meant to" in _text(worker) or "ran with misses" in _text(worker)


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
    assert len(ran) == 2 and _row(ledger_path)["outcome"] == "cap_hit"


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
    assert len(ran) == 4 and _row(ledger_path)["outcome"] == "completed"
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
    assert ran == [("synapse_inspect_node", json.dumps(key, sort_keys=True))] * 3
    assert _row(ledger_path)["no_progress"] == {"reason": "repeat", "call": "synapse_inspect_node",
                                                "times": 4}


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
