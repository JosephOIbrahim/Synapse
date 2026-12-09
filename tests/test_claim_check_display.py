"""claim_check: a reply that names the wrong display node (5.105.7 rc1).

Seat run 2026-12-09: build_graph returned display_node /stage/matte_grey and
display_kept "the display flag stayed on /stage/matte_grey: the new node is
not downstream of it". The reply said "All lights are merged into
light_merge which is now the display node."

The tool_results are built the way the worker stores them
(claude_worker._result_content, then model_reply.shape_tool_results on the
small-window path), so the check reads what the panel really keeps.
"""
from __future__ import annotations

import pytest

from synapse.panel import claim_check as C
from synapse.core.tool_results import cap_tool_results
from synapse.panel import model_reply as MR
from test_worker_tool_policy import claude_worker_module  # noqa: F401  (headless Qt stubs)

_result_content = None


@pytest.fixture(autouse=True)
def _worker_shape(claude_worker_module):
    """The worker's own tool_result text builder, imported headlessly."""
    global _result_content
    _result_content = claude_worker_module._result_content
    yield
    _result_content = None

SEAT_REPLY = "All lights are merged into light_merge which is now the display node."


def _graph_result(**extra):
    payload = {
        "status": "created",
        "nodes_created": [{"id": "n%d" % i, "path": "/stage/light_%d" % i} for i in range(12)]
        + [{"id": "merge", "path": "/stage/light_merge"}],
        "connections_made": [{"from": "/stage/light_%d" % i, "to": "/stage/light_merge",
                              "input": i} for i in range(12)],
        "display_node": "/stage/matte_grey",
        "display_kept": ("the display flag stayed on /stage/matte_grey: the new node "
                         "is not downstream of it"),
        "topology": "dag", "merge_points": ["/stage/light_merge"],
        "badges": {"enabled": True, "checked": 13, "warnings": [], "errors_on_reused": []},
        "warnings": ["x" * 300 for _ in range(6)], "dry_run": False,
    }
    payload.update(extra)
    return payload


def _turn(results, answer, small_window=True):
    msgs = [{"role": "user", "content": "Merge all the lights"}]
    for i, (name, payload, misses) in enumerate(results):
        use = {"type": "tool_use", "id": "c%d" % i, "name": name, "input": {}}
        block = {"type": "tool_result", "tool_use_id": "c%d" % i,
                 "content": _result_content(payload, misses), "is_error": False}
        shaped = cap_tool_results(MR.shape_tool_results([block], small_window=small_window,
                                                        calls=[use]))
        msgs.append({"role": "assistant", "content": [use]})
        msgs.append({"role": "user", "content": shaped})
    msgs.append({"role": "assistant", "content": [{"type": "text", "text": answer}]})
    return msgs


@pytest.mark.parametrize("small_window", [True, False])
@pytest.mark.parametrize("misses", [[], ["warnings: 1"]])
def test_the_seat_reply_is_flagged(small_window, misses):
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), misses)], SEAT_REPLY,
                 small_window)
    findings = C.reply_findings(SEAT_REPLY, msgs)
    assert findings["display"] == [
        "the reply says light_merge is the display node, but the last result reports "
        "the display flag on /stage/matte_grey"]
    note = C.reply_note(SEAT_REPLY, msgs)
    assert "light_merge is the display node" in note and "/stage/matte_grey" in note


@pytest.mark.parametrize("reply", [
    "The display flag is now on `light_merge`.",
    "I set the display flag on light_merge.",
    "I've set /stage/light_merge as the display node.",
    "light_merge, which is now the display node, combines all 12 lights.",
    "**light_merge** is the display node.",
])
def test_clear_display_claims_are_read(reply):
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), [])], reply)
    assert C.reply_findings(reply, msgs).get("display"), reply


@pytest.mark.parametrize("reply", [
    "All lights are merged into light_merge. You'll need to move the display flag to see it.",
    "To see the result, set the display flag on light_merge.",
    "light_merge is not the display node yet; the flag stayed on matte_grey.",
    "If you want light_merge as the display node, move the flag there.",
    "The display flag stayed on matte_grey because light_merge is not downstream of it.",
    "matte_grey is still the display node.",
    "/stage/matte_grey is the display node.",
    "Merged all 12 lights into light_merge.",
    "The material library is now the display node.",
    "The merge is now the display node.",
    "The OUTPUT null is now the display node.",
    "The display flag was on matte_grey; I moved it to light_merge.",
])
def test_advice_conditions_and_true_claims_are_quiet(reply):
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), [])], reply)
    assert "display" not in C.reply_findings(reply, msgs), reply


def test_no_display_node_in_results_is_quiet():
    payload = _graph_result()
    payload.pop("display_node")
    msgs = _turn([("synapse_solaris_build_graph", payload, [])], SEAT_REPLY)
    assert "display" not in C.reply_findings(SEAT_REPLY, msgs)


def test_the_latest_display_node_wins():
    later = _graph_result(display_node="/stage/light_merge", display_kept=None)
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), []),
                  ("synapse_solaris_build_graph", later, [])], SEAT_REPLY)
    assert "display" not in C.reply_findings(SEAT_REPLY, msgs)


def test_a_later_call_that_could_move_the_flag_keeps_it_quiet():
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), []),
                  ("houdini_execute_python", {"result": "ok"}, [])], SEAT_REPLY)
    assert "display" not in C.reply_findings(SEAT_REPLY, msgs)


def test_a_later_set_parm_does_not_hide_it():
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), []),
                  ("houdini_set_parm", {"node": "/stage/light_merge", "parm": "x",
                                        "observed": 1}, [])], SEAT_REPLY)
    assert C.reply_findings(SEAT_REPLY, msgs).get("display")


def test_display_node_survives_the_small_window_budget():
    """A result big enough to lose its ordinary keys keeps display_node:
    it is a truth the reply is checked against (model_reply._PRIORITY_KEYS)."""
    heavy = {"extra_%02d" % i: "y" * 400 for i in range(40)}
    heavy.update(_graph_result())       # display_node after 40 ordinary keys
    msgs = _turn([("synapse_solaris_build_graph", heavy, [])], SEAT_REPLY, small_window=True)
    stored = msgs[2]["content"][0]["content"]
    assert len(stored) <= MR.REPLY_BUDGET_CHARS + 200
    assert "/stage/matte_grey" in stored
    assert C.reply_findings(SEAT_REPLY, msgs).get("display")


def test_a_reply_naming_the_true_node_too_is_quiet():
    reply = "light_merge is now the display node. The display flag stays on matte_grey."
    msgs = _turn([("synapse_solaris_build_graph", _graph_result(), [])], reply)
    assert "display" not in C.reply_findings(reply, msgs)


def test_a_plain_name_the_request_used_is_still_read():
    """'merge' is prose unless the request built a node called merge."""
    payload = _graph_result()
    payload["nodes_created"].append({"id": "m", "path": "/stage/merge"})
    reply = "The merge is now the display node."
    msgs = _turn([("synapse_solaris_build_graph", payload, [])], reply, small_window=False)
    assert C.reply_findings(reply, msgs).get("display")
