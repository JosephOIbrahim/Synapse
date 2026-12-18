"""The model's copy of a tool reply (panel/model_reply.py).

Fixture: two replies from the 5.105.6 seat run (2026-12-09, panel
conversation.json), the composer path replaced with a neutral one.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from synapse.panel import model_reply as M

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "seat_replies_20261209.json")
                     .read_text(encoding="utf-8"))


def _block(payload, is_error=False, tool_use_id="t1"):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return {"type": "tool_result", "tool_use_id": tool_use_id, "content": text,
            "is_error": is_error}


def _shaped(payload, **kw):
    out = M.shape_tool_results([_block(payload)], **kw)[0]["content"]
    return json.loads(out)


# ── A1: telemetry out, the result in ────────────────────────────────────────

def test_create_node_keeps_name_path_type_and_drops_telemetry():
    reply = FIXTURE["create_node"]
    before = len(json.dumps(reply))
    out = _shaped(reply)
    assert out["name"] == "ground"
    assert out["path"] == "/stage/geo_set/sopnet/create/ground"
    assert out["type"] == "grid"
    assert out["undo"] == "Check the next step before Ctrl+Z. This group was for node create"
    assert "_integrity" not in out and "memory_loop" not in out
    text = json.dumps(out)
    assert "composer" not in text and "Octavius" not in text and "sha256" not in text
    assert len(text) < 200 < before


def test_set_parm_keeps_parms_and_observed_and_drops_the_duplicate_receipt():
    reply = FIXTURE["set_parm"]
    out = _shaped(reply)
    assert out["node"] == reply["node"]
    assert out["parm"] == reply["parm"]
    assert out["observed"] == reply["observed"]
    assert out["parms"] == reply["parms"]
    assert out["mismatch"] is False
    for gone in ("_integrity", "memory_loop", "receipt", "authored", "value"):
        assert gone not in out
    assert len(json.dumps(out)) < 400 < len(json.dumps(reply))


def test_model_relevant_fields_survive():
    reply = dict(FIXTURE["set_parm"])
    reply.update({
        "success": True, "name": "shot_cam", "path": "/stage/shot_cam", "type": "camera",
        "warnings": ["w"], "hint": "h", "similar": ["a", "b"], "parms_missed": [{"parm": "x"}],
        "noop_warning": {"stage_unchanged": True, "note": "The stage did not change."},
        "tuple_values": [{"parm": "aspectratiox", "tuple": "aspectratio", "value": [2.39, 9.0],
                          "note": "aspectratio is now (2.39, 9)"}],
        "orphaned_upstream": ["/stage/old"], "brand_new_field": {"kept": 1},
        "synapse_reported_misses": {"note": "n", "misses": ["m"]},
    })
    out = _shaped(reply)
    for key in ("success", "name", "path", "type", "warnings", "hint", "similar",
                "parms_missed", "noop_warning", "tuple_values", "orphaned_upstream",
                "brand_new_field", "synapse_reported_misses", "observed", "parms"):
        assert out[key] == reply[key], key


def test_a_receipt_that_did_not_match_is_kept_short():
    reply = copy.deepcopy(FIXTURE["set_parm"])
    reply["receipt"]["readback"]["state"] = "mismatch"
    reply["receipt"]["readback"]["observed"] = 7
    out = _shaped(reply)
    assert out["receipt"]["readback"]["state"] == "mismatch"
    assert out["receipt"]["readback"]["observed"] == 7
    assert "request" not in out["receipt"] and "target" not in out["receipt"]


def test_recalled_memories_under_memory_loop_stay():
    reply = {"context": "x", "memory_loop": {
        "status": "SUCCESS", "stage": {"composer_file": "C:\\studio\\composer.py"},
        "memories": [{"id": "m1", "summary": "dome light uses an HDRI"}]}}
    out = _shaped(reply)
    assert out["memory_loop"] == {"memories": [{"id": "m1", "summary": "dome light uses an HDRI"}]}


def test_forecast_outcome_is_dropped_but_a_handler_outcome_sentence_stays():
    out = _shaped({"name": "a", "outcome": {"forecast_id": "f", "brier": 0.25, "verdict": "HIT"}})
    assert "outcome" not in out
    out = _shaped({"name": "a", "outcome": "built: 3 nodes"})
    assert out["outcome"] == "built: 3 nodes"


def test_nested_results_are_stripped_too():
    out = _shaped({"results": [{"name": "a", "_integrity": {"x": 1}}]})
    assert out == {"results": [{"name": "a"}]}


def test_text_list_and_image_content_shapes():
    blocks = [
        _block("OK"),
        {"type": "tool_result", "tool_use_id": "t2", "content": [
            {"type": "text", "text": json.dumps({"name": "a", "_integrity": {}})},
            {"type": "image", "source": {"data": "xx"}}]},
    ]
    out = M.shape_tool_results(blocks)
    assert out[0]["content"] == "OK"
    assert json.loads(out[1]["content"][0]["text"]) == {"name": "a"}
    assert out[1]["content"][1] == {"type": "image", "source": {"data": "xx"}}


def test_the_given_blocks_are_not_changed():
    """The worker's logs, ledger, status line and integrity tracker read the
    full result; only the copy returned here is shaped."""
    blocks = [_block(FIXTURE["create_node"]), _block(FIXTURE["set_parm"], tool_use_id="t2")]
    original = copy.deepcopy(blocks)
    out = M.shape_tool_results(blocks, small_window=True)
    assert blocks == original
    assert out[0] is not blocks[0]
    assert "_integrity" in blocks[0]["content"]


def test_a_success_reply_stays_one_json_object():
    """recall_card and other history readers json.loads the stored content."""
    out = M.shape_tool_results([_block(FIXTURE["set_parm"])])[0]["content"]
    assert isinstance(json.loads(out), dict)


# ── A2: the reply budget on the small-window path ───────────────────────────

def _compact_inspect(n_folders=8, per_folder=12):
    """The shape introspection.inspect_node_detail(compact=True) returns for a
    Karma Render Settings LOP with many non-default parms (built here: the
    real one needs Houdini)."""
    params = {}
    for f in range(n_folders):
        params["Folder %d > Sub" % f] = [
            {"name": "xn__karmaglobalparm%d_%d_abc" % (f, i), "label": "Parm %d %d" % (f, i),
             "value": [0.5, 1.0, 2.0] if i % 3 == 0 else i}
            for i in range(per_folder)]
    return {"name": "karma_xpu", "path": "/stage/karma_xpu", "type": "karmarendersettings",
            "category": "Lop", "connections": {"inputs": [{"index": 0, "path": "/stage/shot_cam"}],
                                               "outputs": []},
            "issues": {"errors": [], "warnings": ["w1"], "bypass": False, "display_flag": True},
            "parameters": params, "expressions": [{"parm": "p%d" % i, "expression": "@fstart"} for i in range(20)],
            "keyframed_parms": [], "spare_parms": [], "compact": {"omitted_default_parms": 310},
            "hda": {"label": "Karma Render Settings", "sections": ["a"] * 12}}


def test_compact_inspect_is_over_budget_and_is_cut_structurally():
    reply = _compact_inspect()
    assert len(json.dumps(reply)) > M.REPLY_BUDGET_CHARS
    text = M.shape_tool_results([_block(reply)], small_window=True,
                                calls=[{"id": "t1", "name": "synapse_inspect_node"}])[0]["content"]
    assert len(text) <= M.REPLY_BUDGET_CHARS
    out = json.loads(text)
    assert (out["name"], out["path"], out["type"]) == ("karma_xpu", "/stage/karma_xpu",
                                                        "karmarendersettings")
    assert out["issues"]["warnings"] == ["w1"]
    assert "parameters" in out
    assert list(out)[-1] == M.REST_KEY
    assert "houdini_get_parm" in out[M.REST_KEY]


def test_misses_and_errors_come_first_and_lists_say_how_many_more():
    reply = {"nodes_created": [{"id": "n%d" % i, "path": "/stage/n%d" % i} for i in range(80)],
             "parms_missed": [{"node": "/stage/n1", "parm": "focal"}],
             "error": "one node failed", "name": "graph",
             "similar": ["focalLength", "focus", "fstop"]}
    out = json.loads(M.shape_tool_results([_block(reply)], small_window=True)[0]["content"])
    assert list(out)[:4] == ["parms_missed", "error", "name", "similar"]
    assert out["parms_missed"] == reply["parms_missed"]
    assert out["similar"] == reply["similar"]
    assert out["nodes_created"][-1].startswith("…") and "more" in out["nodes_created"][-1]
    assert out[M.REST_KEY].startswith("Cut to fit this model's window")


def test_every_tool_gets_the_budget_including_unknown_ones():
    reply = {"items": ["x" * 50] * 200}
    text = M.shape_tool_results([_block(reply)], small_window=True,
                                calls=[{"id": "t1", "name": "a_tool_added_later"}])[0]["content"]
    assert len(text) <= M.REPLY_BUDGET_CHARS
    assert "a_tool_added_later again" in json.loads(text)[M.REST_KEY]


def test_plain_text_is_cut_at_a_word_with_the_rest_line():
    text = "word " * 1000
    out = M.shape_tool_results([_block(text)], small_window=True)[0]["content"]
    assert len(out) <= M.REPLY_BUDGET_CHARS
    assert out.splitlines()[-1].startswith("Cut to fit this model's window")


def test_large_window_is_not_budgeted():
    reply = _compact_inspect()
    out = json.loads(M.shape_tool_results([_block(reply)], small_window=False)[0]["content"])
    assert out == reply


def test_a_reply_within_budget_is_unchanged():
    reply = {"name": "a", "path": "/stage/a", "type": "null"}
    assert json.loads(M.shape_tool_results([_block(reply)], small_window=True)[0]["content"]) == reply


@pytest.mark.parametrize("attrs,expected", [
    ({"_compact_inspect": True}, True),
    ({"_window": 16384}, True),
    ({"_window": 32768}, True),
    ({"_window": 200000}, False),
    ({"_stable_history": True}, True),
    ({}, False),
])
def test_small_path_reads_the_worker(attrs, expected):
    class W:
        pass
    w = W()
    for k, v in attrs.items():
        setattr(w, k, v)
    assert M.small_path(w) is expected


def test_priority_keys_alone_over_budget_still_fit_as_json():
    reply = {"error": "e" * 3000,
             "parms_missed": [{"node": "/stage/n%d" % i, "parm": "p\"%d\\" % i, "value": "v" * 80}
                              for i in range(60)],
             "warnings": ['w "quoted" \\ ' * 20] * 40}
    text = M.shape_tool_results([_block(reply)], small_window=True)[0]["content"]
    assert len(text) <= M.REPLY_BUDGET_CHARS
    out = json.loads(text)
    assert list(out)[-1] == M.REST_KEY


def test_flag_state_in_an_inspect_issues_block_survives_the_budget():
    reply = _compact_inspect(n_folders=20, per_folder=30)
    reply["issues"] = {"errors": [], "warnings": [], "bypass": False,
                       "display_flag": True, "render_flag": False}
    out = json.loads(M.shape_tool_results([_block(reply)], small_window=True)[0]["content"])
    assert out["issues"]["bypass"] is False
    assert out["issues"]["display_flag"] is True and out["issues"]["render_flag"] is False


def test_a_gateway_result_is_shaped_as_the_tool_it_ran():
    import json as _json
    from synapse.panel.model_reply import shape_tool_results
    result = {"type": "tool_result", "tool_use_id": "g1", "content": _json.dumps(
        {"nodes": [{"path": "/stage/n%d" % i, "parms": {"a%d" % j: j for j in range(20)}}
                   for i in range(40)]})}
    direct = {"type": "tool_use", "id": "g1", "name": "synapse_inspect_node",
              "input": {"node": "/stage"}}
    gateway = {"type": "tool_use", "id": "g1", "name": "synapse_call_tool",
               "input": {"name": "synapse_inspect_node", "args": {"node": "/stage"}}}
    as_direct = shape_tool_results([result], small_window=True, calls=[direct])
    assert shape_tool_results([result], small_window=True, calls=[gateway]) == as_direct
    unnamed = dict(gateway, input={"args": {}})
    assert shape_tool_results([result], small_window=True, calls=[unnamed]) != as_direct
