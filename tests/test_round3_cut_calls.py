"""Round 3 (12-12 dialogue loop): a tool call the model did not finish is never run.

From the record: a custom-model reply ran 4,096 tokens (its max_tokens), the
stream ended with finish_reason "length", and the call arrived with arguments
that were not a whole call. It was dispatched as build_graph({}) and reported
"status": "created" with nothing built. Neutral names only.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "python"))

from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401
from test_solaris_insert_splice import _worker, _last_row  # noqa: E402


class _Body:
    def __init__(self, lines):
        self._data = ("\n".join(lines) + "\n").encode("utf-8")

    def read(self, n):
        out, self._data = self._data[:n], self._data[n:]
        return out


def _sse(*chunks):
    return ["data: " + json.dumps(c) for c in chunks] + ["data: [DONE]"]


def _tool_delta(index, name=None, args="", call_id=None):
    fn = {"arguments": args}
    if name:
        fn["name"] = name
    entry = {"index": index, "function": fn}
    if call_id:
        entry["id"] = call_id
    return {"choices": [{"delta": {"tool_calls": [entry]}, "finish_reason": None}]}


def _finish(reason):
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def _parse(lines):
    from synapse.panel.providers.nemotron_provider import NemotronProvider
    p = NemotronProvider(model="m", max_tokens=8)
    stop, blocks = p._parse_sse_stream(_Body(lines), lambda t: None, lambda: False)
    return p, stop, blocks


def test_a_call_cut_by_the_length_limit_is_marked_not_whole():
    # The record's shape: a little text, a build call whose arguments stop mid-way.
    p, stop, blocks = _parse(_sse(
        {"choices": [{"delta": {"content": "Building the scene now."}, "finish_reason": None}]},
        _tool_delta(0, "synapse_solaris_build_graph", '{"nodes": [{"id": "a", "type": "sph',
                    call_id="c1"),
        _finish("length")))
    assert stop == "tool_use"
    call = [b for b in blocks if b["type"] == "tool_use"][0]
    assert p.last_cut == {"c1": {"reason": "length", "chars": len('{"nodes": [{"id": "a", "type": "sph')}}
    assert call["input"] == {}


def test_empty_arguments_at_the_length_limit_are_cut_too():
    p, _stop, _blocks = _parse(_sse(_tool_delta(0, "synapse_solaris_build_graph", "", call_id="c1"),
                                    _finish("length")))
    assert p.last_cut["c1"]["reason"] == "length"


def test_bad_json_without_a_length_stop_is_cut():
    p, _stop, _blocks = _parse(_sse(_tool_delta(0, "houdini_set_parm", "{not json", call_id="c1"),
                                    _finish("tool_calls")))
    assert p.last_cut == {"c1": {"reason": "bad_json", "chars": 9}}


def test_whole_calls_are_not_marked():
    p, stop, blocks = _parse(_sse(
        _tool_delta(0, "houdini_set_parm", '{"node": "/obj/a", "parm": "tx", "value": 1}',
                    call_id="c1"),
        _finish("tool_calls")))
    assert stop == "tool_use" and p.last_cut == {}
    assert blocks[0]["input"]["parm"] == "tx"


def test_at_the_length_limit_earlier_whole_calls_still_run():
    p, _stop, _blocks = _parse(_sse(
        _tool_delta(0, "houdini_set_parm", '{"node": "/obj/a", "parm": "tx", "value": 1}',
                    call_id="c1"),
        _tool_delta(1, "houdini_set_parm", '{"node": "/obj/a", "pa', call_id="c2"),
        _finish("length")))
    assert set(p.last_cut) == {"c2"}


class _CutProvider:
    """A model that sends a cut build call, then answers in words."""
    id = "fake"
    model_identity = "fake-model-1"

    def __init__(self):
        self.last_usage = None
        self.last_cut = {}
        self.seen = []
        self._n = 0

    def resolve_key(self):
        return "key"

    def key_error_message(self):
        return "no key"

    def stream(self, *, messages, **_kw):
        self.seen.append(json.loads(json.dumps(messages, default=str)))
        self._n += 1
        if self._n == 1:
            self.last_cut = {"c1": {"reason": "length", "chars": 40}}
            return "tool_use", [
                {"type": "text", "text": "Building the scene now."},
                {"type": "tool_use", "id": "c1", "name": "synapse_solaris_build_graph", "input": {}}]
        self.last_cut = {}
        return "end_turn", [{"type": "text", "text": "I could not finish that call."}]


@pytest.fixture
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "usage" / "turns.jsonl"
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(path))
    return path


def test_the_worker_does_not_run_a_cut_call_and_tells_the_model(claude_worker_module, ledger_path):
    provider = _CutProvider()
    w = _worker(claude_worker_module, provider)
    ran = []
    w._execute_tool_block = lambda block: ran.append(block) or {"content": "created", "is_error": False}
    w._conversation_loop("key")
    assert ran == []                                  # nothing reached Houdini
    second = provider.seen[1]
    results = [c for m in second if m["role"] == "user" and isinstance(m["content"], list)
               for c in m["content"] if c.get("type") == "tool_result"]
    assert results and results[-1]["is_error"] is True
    assert "cut off" in results[-1]["content"] and "Nothing ran in Houdini" in results[-1]["content"]
    row = _last_row(ledger_path)
    assert row.get("cut_calls") == 1


def test_an_empty_build_is_refused_not_created(monkeypatch):
    import types
    if "hdefereval" not in sys.modules:
        hde = types.ModuleType("hdefereval")
        hde.executeInMainThreadWithResult = lambda fn: fn()
        hde.executeDeferred = lambda fn: fn()
        monkeypatch.setitem(sys.modules, "hdefereval", hde)
    from synapse.server import handlers_solaris_graph as hsg
    from synapse.core.errors import SynapseUserError
    monkeypatch.setattr(hsg, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(hsg, "hou", types.ModuleType("hou"), raising=False)
    for payload in ({}, {"nodes": []}, {"parent": "/stage", "nodes": [], "connections": []}):
        with pytest.raises(SynapseUserError, match="Nothing to build"):
            hsg.SolarisGraphMixin()._handle_solaris_build_graph(payload)


# ── Breaker review fixes (port onto 62ed694b) ─────────────────────────────


class _ScriptProvider:
    """Each step is (stop_reason, blocks, last_cut). ``last_cut`` is set as the
    real provider sets it: fresh for every reply."""
    id = "fake"
    model_identity = "fake-model-1"

    def __init__(self, script):
        self._script = list(script)
        self.last_usage = None
        self.last_cut = {}
        self.calls = 0

    def resolve_key(self):
        return "key"

    def key_error_message(self):
        return "no key"

    def stream(self, **_kw):
        self.calls += 1
        stop, blocks, cut = self._script.pop(0)
        self.last_cut = cut
        return stop, blocks


def _run(cw, monkeypatch, provider, result=None):
    ran = []

    def dispatch(name, tool_input):
        ran.append((name, json.dumps(tool_input, sort_keys=True)))
        return result or {"status": "ok"}
    monkeypatch.setattr(cw, "try_mcp_tool_call", dispatch)
    worker = cw.ClaudeWorker([{"role": "user", "content": "Build it."}], tools=[],
                             provider=provider, enforce_worker_policy=False)
    from unittest.mock import MagicMock
    for sig in ("tool_status", "activity_changed", "token_received", "stream_done", "stream_error"):
        setattr(worker, sig, MagicMock())
    worker._conversation_loop("key")
    return worker, ran


def _said(worker):
    return "".join(call.args[0] for call in worker.token_received.emit.call_args_list)


def _call(call_id, name="synapse_solaris_build_graph", tool_input=None):
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input or {}}


_CUT = {"reason": "length", "chars": 40}
_DONE = ("end_turn", [{"type": "text", "text": "Done."}], {})


@pytest.fixture
def clean_limits(monkeypatch):
    monkeypatch.delenv("SYNAPSE_NO_PROGRESS_ROUNDS", raising=False)
    monkeypatch.delenv("SYNAPSE_REPEAT_CALLS", raising=False)


def test_fix3_two_all_cut_rounds_in_a_row_end_the_turn(claude_worker_module, ledger_path,
                                                         clean_limits, monkeypatch):
    # Was: cut calls never reached the watch, so this ran to the 25-round cap.
    script = [("tool_use", [{"type": "text", "text": "Building."}, _call("c%d" % i)],
               {"c%d" % i: dict(_CUT)}) for i in range(30)]
    provider = _ScriptProvider(script)
    worker, ran = _run(claude_worker_module, monkeypatch, provider)
    assert ran == [] and provider.calls == 2
    row = _last_row(ledger_path)
    assert row["outcome"] == "no_progress"
    assert row["no_progress"] == {"reason": "cut", "rounds": 2}
    assert row["cut_calls"] == 2
    said = _said(worker)
    # Pinned: what happened, that nothing was built, and what the artist can do.
    assert said.endswith(
        "I stopped without finishing this request: my replies kept hitting their length "
        "limit, 2 rounds in a row, so no tool call was finished. Nothing was built or "
        "changed in Houdini.\n\nYou can ask again with a smaller request.")
    last = worker._messages[-1]
    assert last["role"] == "assistant" and last["content"][-1]["type"] == "text"
    assert not any(b.get("type") == "tool_use" for b in last["content"])


def test_fix3_a_round_that_ran_something_resets_the_cut_count(claude_worker_module, ledger_path,
                                                                clean_limits, monkeypatch):
    whole = ("tool_use", [_call("w1", "houdini_set_parm",
                                {"node": "/stage/a", "parm": "tx", "value": 1})], {})
    script = [("tool_use", [_call("c1")], {"c1": dict(_CUT)}), whole,
              ("tool_use", [_call("c2")], {"c2": dict(_CUT)}), _DONE]
    worker, ran = _run(claude_worker_module, monkeypatch, _ScriptProvider(script))
    assert len(ran) == 1 and _last_row(ledger_path)["outcome"] == "completed"


def test_fix4_a_cut_empty_call_is_not_a_repeat_of_an_earlier_real_one(
        claude_worker_module, ledger_path, clean_limits, monkeypatch):
    # Was: the cut call's stand-in {} reached watch.check() and matched the
    # real {} call before it: a "repeat" stop on a call that never ran.
    # The real call changed nothing (a no-op write), so its count is kept.
    monkeypatch.setenv("SYNAPSE_REPEAT_CALLS", "2")
    script = [("tool_use", [_call("r1", "houdini_set_parm")], {}),
              ("tool_use", [_call("c1", "houdini_set_parm")], {"c1": dict(_CUT)}),
              _DONE]
    noop = {"status": "ok", "noop_warning": {"stage_unchanged": True, "inactive_parms": [],
                                             "note": "the write landed but the stage did not change"}}
    worker, ran = _run(claude_worker_module, monkeypatch, _ScriptProvider(script), noop)
    row = _last_row(ledger_path)
    assert len(ran) == 1
    assert row["outcome"] == "completed" and "no_progress" not in row
    assert row["cut_calls"] == 1


def test_fix4_a_repeat_reply_lands_on_its_own_call_next_to_a_cut_one(
        claude_worker_module, ledger_path, clean_limits, monkeypatch):
    read = {"node": "/stage/key"}
    script = [("tool_use", [_call("r1", "synapse_inspect_node", read)], {}),
              ("tool_use", [_call("c1"), _call("r2", "synapse_inspect_node", read)],
               {"c1": dict(_CUT)}),
              _DONE]
    worker, ran = _run(claude_worker_module, monkeypatch, _ScriptProvider(script))
    row = _last_row(ledger_path)
    assert len(ran) == 1 and row["repeat_replies"] == 1 and row["cut_calls"] == 1
    results = {c["tool_use_id"]: c for m in worker._messages
               if m["role"] == "user" and isinstance(m["content"], list)
               for c in m["content"] if c.get("type") == "tool_result"}
    assert "cut off" in str(results["c1"]["content"])
    assert "Not run again" in str(results["r2"]["content"])


def test_fix5_a_whole_call_at_the_length_limit_gets_its_own_words(claude_worker_module):
    p, _stop, blocks = _parse(_sse(
        _tool_delta(0, "houdini_set_parm", '{"node": "/obj/a", "parm": "tx", "value": 1}',
                    call_id="c1"),
        _finish("length")))
    assert p.last_cut["c1"]["reason"] == "length_after"
    cut_call_text = claude_worker_module.cut_call_text
    text = cut_call_text("houdini_set_parm", p.last_cut["c1"])
    assert "ended at its length limit right after this houdini_set_parm call" in text
    assert "Nothing ran" in text and "send it again" in text.lower()
    assert "characters" not in text and "cut off" not in text
    # A call cut mid-way keeps the cut-off wording.
    assert "cut off" in cut_call_text("x", {"reason": "length", "chars": 9})


def test_fix6_a_mock_providers_last_cut_is_not_cut_data(claude_worker_module, ledger_path,
                                                         clean_limits, monkeypatch):
    from unittest.mock import MagicMock
    class _MockCutProvider(_ScriptProvider):
        def stream(self, **kw):
            result = super().stream(**kw)
            self.last_cut = MagicMock()          # what getattr on a mock provider gives
            return result

    script = [("tool_use", [_call("w1", "houdini_set_parm",
                                  {"node": "/stage/a", "parm": "tx", "value": 1})], {}), _DONE]
    worker, ran = _run(claude_worker_module, monkeypatch, _MockCutProvider(script))
    assert len(ran) == 1
    assert "cut_calls" not in _last_row(ledger_path)


def _graph_handler(monkeypatch):
    import types
    if "hdefereval" not in sys.modules:
        hde = types.ModuleType("hdefereval")
        hde.executeInMainThreadWithResult = lambda fn: fn()
        hde.executeDeferred = lambda fn: fn()
        monkeypatch.setitem(sys.modules, "hdefereval", hde)
    from synapse.server import handlers_solaris_graph as hsg
    monkeypatch.setattr(hsg, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(hsg, "hou", types.ModuleType("hou"), raising=False)
    return hsg


@pytest.mark.parametrize("payload,error", [
    ({"nodes": None}, "must be lists; nodes is None"),
    ({"nodes": [None]}, "Node 1 in the list is None, not an object"),
    ({"nodes": [], "display_node": []}, "display_node"),
    ({"nodes": [], "connections": [{"from": "a", "to": "b"}]}, "Connections require"),
])
def test_fix1_a_malformed_empty_build_keeps_its_own_error(monkeypatch, payload, error):
    from synapse.core.errors import SynapseUserError
    hsg = _graph_handler(monkeypatch)
    with pytest.raises(SynapseUserError, match=error):
        hsg.SolarisGraphMixin()._handle_solaris_build_graph(payload)


def test_fix1_an_empty_dry_run_is_still_a_preview(monkeypatch):
    hsg = _graph_handler(monkeypatch)
    result = hsg.SolarisGraphMixin()._handle_solaris_build_graph({"dry_run": True})
    assert result["status"] == "preview" and result["nodes_created"] == []


def test_fix2_a_template_that_expands_to_no_nodes_is_refused(monkeypatch):
    from synapse.core.errors import SynapseUserError
    hsg = _graph_handler(monkeypatch)
    monkeypatch.setattr(hsg, "expand_template",
                        lambda *a, **k: {"nodes": [], "connections": []})
    with pytest.raises(SynapseUserError, match="Nothing to build.*expanded to no nodes"):
        hsg.SolarisGraphMixin()._handle_solaris_build_graph({"template": "empty_one"})
    # A dry run of it creates nothing and says "preview", as before.
    result = hsg.SolarisGraphMixin()._handle_solaris_build_graph(
        {"template": "empty_one", "dry_run": True})
    assert result["status"] == "preview"


@pytest.mark.parametrize("cut", [
    {"reason": "length", "chars": 4096},
    {"reason": "length_after", "chars": 120},
    {"reason": "bad_json", "chars": 9},
])
def test_the_cut_reply_reaches_the_model_whole_on_the_history_view_path(claude_worker_module, cut):
    """The seat sends history through panel/history_view.py, which shapes tool
    results on the small-window path (error replies cut to ERROR_BUDGET_CHARS,
    model_reply.py). The cut reply must arrive whole: what was missing and the
    fix first, within that budget."""
    from synapse.panel import history_view
    from synapse.panel.model_reply import ERROR_BUDGET_CHARS
    name = "synapse_solaris_component_builder"          # a long tool name
    text = claude_worker_module.cut_call_text(name, cut)
    assert len(text) <= ERROR_BUDGET_CHARS
    assert text.startswith("Not run:") and "Nothing ran in Houdini" in text
    messages = [
        {"role": "user", "content": "Build it."},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": name,
                                           "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1",
                                      "content": text, "is_error": True}]},
    ]
    sent = history_view._budgeted(messages, 2)
    got = sent["content"][0]["content"]
    got = got if isinstance(got, str) else "".join(
        b.get("text", "") for b in got if isinstance(b, dict))
    assert got == text


def test_the_cut_stop_text_for_bad_json_says_so():
    from synapse.panel.progress_watch import cut_closing_text
    text = cut_closing_text(2, ["bad_json", "length"])
    assert "not valid JSON" in text and "no tool call was finished" in text
    assert "Nothing was built or changed in Houdini" in text
    assert text.endswith("You can ask again with a smaller request.")
