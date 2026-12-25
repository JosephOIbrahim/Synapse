"""An edit asked for once lands once, and a timeout is not "nothing happened" (5.109 pass 3).

Stand-ins: a scripted model, and ``try_mcp_tool_call`` or ``run_on_main`` in place of Houdini."""
from __future__ import annotations

import json
import types
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PySide6")

from synapse.panel import claude_worker as cw
from synapse.panel import prompt_drive
from synapse.panel.tool_executor import MCPOutcomeUnknown, ToolExecutor

LOST = "The tool reply was invalid after possible execution. Check the scene before trying the command again."


def _timeout(said, started):
    """Taken from the module in use: tests/test_main_thread.py puts a fresh copy in its place."""
    from synapse.server import main_thread
    exc = main_thread.MainThreadTimeout(said)
    exc.started = started
    return exc


def _worker():
    worker = cw.ClaudeWorker(messages=[], enforce_worker_policy=False)
    worker.tool_status = MagicMock()
    return worker


def _send(worker, name, given, times=2):
    return [worker._execute_tool_block({"id": "t%d" % i, "name": name, "input": given}) for i in range(times)]


def _houdini(monkeypatch, fail=None):
    ran = []

    def mcp(name, given):
        ran.append(name)
        if fail is not None and len(ran) == 1:
            raise fail
        return {"content": [{"type": "text", "text": "{}"}]}
    monkeypatch.setattr(cw, "try_mcp_tool_call", mcp)
    return ran


ADDS = [("houdini_create_node", {"parent": "/stage", "type": "domelight"}),
        ("houdini_create_material", {"name": "oak"}),
        ("houdini_set_usd_attribute", {"prim_path": "/a", "attribute_name": "b", "value": 1})]
SAME_AGAIN = [("houdini_set_parm", {"node": "/stage/k", "parm": "tx", "value": 2}),
              ("houdini_connect_nodes", {"source": "/stage/a", "target": "/stage/m"}),
              ("houdini_delete_node", {"node": "/stage/a"})]


@pytest.mark.parametrize("name, given", ADDS)
@pytest.mark.parametrize("fail", [
    MCPOutcomeUnknown(LOST),
    RuntimeError("Changes may remain. no room for the node")])
def test_a_call_that_may_have_run_is_not_sent_again(monkeypatch, name, given, fail):
    ran = _houdini(monkeypatch, fail)
    worker = _worker()
    _, second = _send(worker, name, given)
    assert ran == [name]
    body = json.loads(second["content"])
    assert second["is_error"] and body["outcome"] == "unknown_outcome" and body["dispatched"] == "no"


@pytest.mark.parametrize("name, given", SAME_AGAIN)
def test_a_call_that_lands_the_same_state_may_be_sent_again(monkeypatch, name, given):
    ran = _houdini(monkeypatch, MCPOutcomeUnknown(LOST))
    _, second = _send(_worker(), name, given)
    assert ran == [name, name] and not second["is_error"]


@pytest.mark.parametrize("name, given", ADDS)
def test_the_same_call_twice_on_purpose_still_runs_twice(monkeypatch, name, given):
    ran = _houdini(monkeypatch)
    worker = _worker()
    _send(worker, name, given)
    _send(_worker(), name, given, times=1)           # and in the next request
    assert ran == [name] * 3


def test_a_clean_refusal_or_another_input_does_not_hold_the_tool(monkeypatch):
    ran = _houdini(monkeypatch, RuntimeError("Invalid node type name"))
    worker = _worker()
    _send(worker, *ADDS[0])
    assert len(ran) == 2                             # the parent may be there now
    ran = _houdini(monkeypatch, MCPOutcomeUnknown(LOST))
    worker = _worker()
    _send(worker, *ADDS[0], times=1)
    _send(worker, "houdini_create_node", {"parent": "/stage", "type": "camera"}, times=1)
    assert len(ran) == 2


@pytest.mark.parametrize("started, again", [(True, False), (False, True)])
def test_the_fallback_route_reads_a_timeout_the_same_way(monkeypatch, started, again):
    monkeypatch.setattr(cw, "try_mcp_tool_call", lambda *a: None)
    ran = []

    def off_main(request):
        ran.append(1)
        exc = _timeout("Houdini's main thread didn't respond in time -- "
                       "The call may still be running; check the scene before trying again.", started)
        request.error, request.failure = "Exception: %s" % exc, exc
        request.done.set()
    worker = _worker()
    worker._dispatch_off_main = off_main
    first, _ = _send(worker, *ADDS[0])
    assert len(ran) == (2 if again else 1)
    assert ('"unknown_outcome"' in first["content"]) is (not again)


# -- a typed edit that outlasts the wait ----------------------------------------------------

class _Panel:
    def __init__(self):
        self.said, self.answers = [], []
        self._spatial_launch = lambda work: work()
        self._spatial_run_on_main = lambda fn: fn()
        self._chat = types.SimpleNamespace(
            append_system_message=self.said.append,
            append_synapse_message=lambda text, **kw: self.answers.append(text))

    def _hide_turn_receipt(self):
        pass


def _times_out(monkeypatch, started):
    from synapse.server import main_thread

    def run_on_main(fn, **kw):
        exc = _timeout("Houdini's main thread didn't respond in time", started)
        raise exc
    monkeypatch.setattr(main_thread, "run_on_main", run_on_main)


@pytest.mark.parametrize("started, says", [(True, prompt_drive.LOST), (False, prompt_drive.TOO_BUSY)])
def test_a_simulation_that_outlasts_the_wait_is_not_called_unbuilt(monkeypatch, started, says):
    _times_out(monkeypatch, started)
    monkeypatch.setitem(__import__("sys").modules, "hou", types.ModuleType("hou"))
    panel = _Panel()
    prompt_drive.simulation(panel, "sand", "make a sand pile")
    assert panel.said == [says]


def test_a_subnet_that_outlasts_the_wait_is_not_called_unmade(monkeypatch):
    def execute(self, request):
        exc = _timeout("late", True)
        request.error, request.failure = "Exception: late", exc
    monkeypatch.setattr(ToolExecutor, "execute_tool_off_main", execute)
    panel = _Panel()
    prompt_drive.subnet(panel, {"nodes": ["/obj/geo1/a", "/obj/geo1/b"]}, "put these in a subnet")
    assert panel.said == [prompt_drive.LOST]


def test_the_reply_is_offered_again_while_houdini_is_still_cooking():
    panel, tries = _Panel(), []

    def busy_twice(fn):
        tries.append(1)
        if len(tries) < 3:
            exc = _timeout("busy", False)
            raise exc
        return fn()
    panel._spatial_run_on_main = busy_twice
    prompt_drive._edit(panel, lambda: (None, "boom"), lambda r, e: ("", "Not done. %s" % e), "x", {})
    assert len(tries) == 3 and panel.said == ["Not done. boom"] and panel._spatial_running is False


def test_the_refused_second_send_adds_no_second_row():
    from synapse.panel import turn_check
    messages = [{"role": "user", "content": "add a dome light"}]
    for i, result in enumerate(({"outcome": "unknown_outcome"}, {"outcome": "unknown_outcome", "dispatched": "no"})):
        messages += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": str(i), "name": ADDS[0][0], "input": ADDS[0][1]}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": str(i), "is_error": True,
                                          "content": json.dumps(result)}]}]
    assert len(turn_check.build_turn_check(messages, [], {"outcome": "completed"}, "")["failed"]) == 1
