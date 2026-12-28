"""The per-turn self-check record (panel/turn_check.py) and its worker seam.

The record is built with no model call from the request's calls, the request
record of created nodes, the ledger row and the final text. The pure helper
is tested directly; the worker tests reuse the PySide-stubbing fixture from
test_worker_tool_policy (as test_turn_usage_ledger does).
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

from synapse.core import request_scope as RS  # noqa: E402
from synapse.panel import turn_check as T  # noqa: E402
from test_worker_tool_policy import claude_worker_module  # noqa: E402,F401


def _use(i, name, **inp):
    return {"type": "tool_use", "id": "c%d" % i, "name": name, "input": inp}


def _res(i, payload, is_error=False):
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return {"type": "tool_result", "tool_use_id": "c%d" % i, "content": text,
            "is_error": is_error}


def _turn(pairs, answer="Done."):
    msgs = [{"role": "user", "content": "earlier request"},
            {"role": "assistant", "content": [_use(90, "houdini_set_parm", node="/obj/old",
                                                   parm="tx", value=1)]},
            {"role": "user", "content": [_res(90, {"node": "/obj/old", "parm": "tx",
                                                   "value": 1})]},
            {"role": "assistant", "content": [{"type": "text", "text": "Set it."}]},
            {"role": "user", "content": "now this request"}]
    for use, res in pairs:
        msgs.append({"role": "assistant", "content": [use]})
        msgs.append({"role": "user", "content": [res]})
    msgs.append({"role": "assistant", "content": [{"type": "text", "text": answer}]})
    return msgs


_DONE = {"outcome": "completed", "cap": None}


def _sets(rec):
    """The set entries' node, parm and value (asked/landed are tested below)."""
    return [{k: e[k] for k in ("node", "parm", "value")} for e in rec["set"]]


def _set_ok(i, node, parm, value, **extra):
    result = {"node": node, "parm": parm, "value": value, "observed": value,
              "mismatch": False}
    result.update(extra)
    return (_use(i, "houdini_set_parm", node=node, parm=extra.get("parm_requested", parm),
                 value=value), _res(i, result))


# ---------------------------------------------------------------------------
# One test per state
# ---------------------------------------------------------------------------

def test_state_changed_from_a_successful_set_parm():
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0)])
    rec = T.build_turn_check(msgs, [], _DONE, T.reply_text(msgs))
    assert rec["state"] == "changed"
    assert rec["stop_reason"] == ""
    assert rec["changed"] == ["/stage/key"]
    assert _sets(rec) == [{"node": "/stage/key", "parm": "exposure", "value": 2.0}]
    assert rec["failed"] == []
    assert rec["version"] == 1 and rec["source"] == "calls"
    # The earlier request's call is not this request's.
    assert "/obj/old" not in rec["changed"]


def test_state_unchanged_when_only_reads_ran():
    msgs = _turn([(_use(1, "synapse_inspect_node", node="/stage/key"),
                   _res(1, {"node": "/stage/key"}))], "It is a light.")
    rec = T.build_turn_check(msgs, [], _DONE, T.reply_text(msgs))
    assert rec["state"] == "unchanged"
    assert rec["made"] == [] and rec["changed"] == [] and rec["set"] == []
    assert rec["unbacked"] == {}


def test_state_failed_when_the_last_changing_call_failed():
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0),
                  (_use(2, "houdini_set_parm", node="/stage/karma", parm="samples", value=9),
                   _res(2, {"error": "Couldn't find parameter samples on /stage/karma. " + "x" * 300},
                        is_error=True)),
                  (_use(3, "synapse_inspect_node", node="/stage/karma"),
                   _res(3, {"node": "/stage/karma"}))])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert rec["state"] == "failed"
    assert rec["changed"] == ["/stage/key"]
    assert rec["failed"] == [{"tool": "houdini_set_parm", "node": "/stage/karma",
                              "why": rec["failed"][0]["why"]}]
    assert rec["failed"][0]["why"].startswith("Couldn't find parameter samples")
    assert len(rec["failed"][0]["why"]) == T.WHY_CHARS


def test_a_failure_followed_by_a_success_is_changed_not_failed():
    msgs = _turn([(_use(1, "houdini_set_parm", node="/stage/key", parm="x", value=1),
                   _res(1, "no such parm", is_error=True)),
                  _set_ok(2, "/stage/key", "exposure", 1.0)])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert rec["state"] == "changed"
    assert rec["failed"][0]["why"] == "no such parm"


def _stopped(ledger, reason):
    """A stopped turn names its reason and still says what it did."""
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0),
                  (_use(2, "houdini_set_parm", node="/stage/karma", parm="x", value=1),
                   _res(2, "no such parm", is_error=True))])
    rec = T.build_turn_check(msgs, ["/stage/new"], ledger, "")
    assert rec["state"] == "stopped"
    assert rec["stop_reason"] == reason
    assert rec["made"] == ["/stage/new"]
    assert rec["changed"] == ["/stage/key"]
    assert _sets(rec) == [{"node": "/stage/key", "parm": "exposure", "value": 2.0}]
    assert rec["failed"] == [{"tool": "houdini_set_parm", "node": "/stage/karma",
                              "why": "no such parm"}]


def test_stopped_artist():
    _stopped({"outcome": "stopped", "cap": None}, "artist")


def test_stopped_no_progress():
    _stopped({"outcome": "no_progress", "no_progress": {"reason": "repeat"}}, "no_progress")


@pytest.mark.parametrize("ledger", [
    {"outcome": "truncated", "cap": None},                          # token-limit stop
    {"outcome": "no_progress", "no_progress": {"reason": "cut", "rounds": 2}},
])
def test_stopped_cut(ledger):
    _stopped(ledger, "cut")


@pytest.mark.parametrize("wrap_up", ["closed", "answered", None])
def test_stopped_rounds_cap(wrap_up):
    _stopped({"outcome": "cap_hit", "cap": "rounds", "wrap_up": wrap_up}, "rounds_cap")


def test_stopped_time_cap():
    _stopped({"outcome": "cap_hit", "cap": "time", "wrap_up": "closed"}, "time_cap")


def test_stopped_token_cap():
    _stopped({"outcome": "cap_hit", "cap": "tokens", "wrap_up": "answered"}, "token_cap")


@pytest.mark.parametrize("ledger", [
    {"outcome": "error", "cap": None},          # a raise ended the turn
    {"outcome": "error", "cap": "rounds"},      # entered the last round, then raised
    {"outcome": "something_new"},
])
def test_stopped_error(ledger):
    _stopped(ledger, "error")


def test_a_completed_turn_is_not_stopped():
    rec = T.build_turn_check(_turn([]), [], {"outcome": "completed", "cap": "rounds"}, "")
    assert rec["stop_reason"] == "" and rec["state"] == "unchanged"


# ---------------------------------------------------------------------------
# made / set details
# ---------------------------------------------------------------------------

def test_a_node_made_and_deleted_in_the_request_is_not_made():
    scope = RS.RequestScope("test")
    scope.record(["/stage/a", "/stage/b", "/stage/b/inner"])
    scope.forget("/stage/b")        # what _note_request_effects does on delete
    msgs = _turn([(_use(1, "houdini_create_node", parent="/stage", type="null"),
                   _res(1, {"path": "/stage/a"})),
                  (_use(2, "houdini_delete_node", node="/stage/b"),
                   _res(2, {"deleted": "/stage/b"}))])
    rec = T.build_turn_check(msgs, scope.created(), _DONE, "")
    assert rec["made"] == ["/stage/a"]
    assert rec["state"] == "changed"


def test_a_repaired_parm_name_appears_in_set():
    msgs = _turn([_set_ok(1, "/stage/key", "xn__inputsintensity_i0a", 0.5,
                          parm_requested="lightintensity",
                          note="'lightintensity' resolved to 'xn__inputsintensity_i0a'")])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert _sets(rec) == [{"node": "/stage/key", "parm": "xn__inputsintensity_i0a",
                           "value": 0.5}]


def test_the_parms_form_gives_one_entry_per_resolved_name_and_flags_none():
    parms_result = {"node": "/stage/cam", "parm": ["focal", "xn__inputsaperture_x"],
                    "parms": {"focal": 50, "xn__inputsaperture_x": 41.4},
                    "parm_requested": {"xn__inputsaperture_x": "aperture"},
                    "value": [50, 41.4]}
    msgs = _turn([(_use(1, "houdini_set_parm", node="/stage/cam",
                        parms={"focal": 50, "aperture": 41.4}), _res(1, parms_result)),
                  (_use(2, "houdini_set_parm", node="/stage/OUT", flags={"display": True}),
                   _res(2, {"node": "/stage/OUT", "flags": {"display": True}})),
                  _set_ok(3, "/stage/cam", "res", [1920, 1080])])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert _sets(rec) == [{"node": "/stage/cam", "parm": "focal", "value": 50},
                          {"node": "/stage/cam", "parm": "xn__inputsaperture_x", "value": 41.4},
                          {"node": "/stage/cam", "parm": "res", "value": [1920, 1080]}]
    assert rec["changed"] == ["/stage/cam", "/stage/OUT"]


def test_set_keeps_the_first_fifty_in_call_order():
    pairs = [_set_ok(i, "/obj/n%d" % i, "tx", i) for i in range(1, 61)]
    rec = T.build_turn_check(_turn(pairs), [], _DONE, "")
    assert len(rec["set"]) == T.SET_CAP == 50
    assert [e["value"] for e in rec["set"]] == list(range(1, 51))
    assert len(rec["changed"]) == 60


def test_changed_covers_connect_keyframe_and_assign_material():
    msgs = _turn([
        (_use(1, "houdini_connect_nodes", source="/obj/geo/a", target=" /obj/geo/b "),
         _res(1, {"source": "/obj/geo/a", "target": "/obj/geo/b"})),
        (_use(2, "houdini_set_keyframe", node="/obj/geo/b", parm="tx", value=1, frame=1),
         _res(2, {"node": "/obj/geo/b", "parm": "tx"})),
        (_use(3, "houdini_assign_material", node="/stage/sop", prim_pattern="/geo",
              material_path="/materials/m"),
         _res(3, {"node_path": "/stage/assign1"})),
        (_use(4, "cops_connect", source="/img/a", target="/img/b"),
         _res(4, {"ok": True})),
        (_use(5, "houdini_layout_network", node="/obj"), _res(5, {"ok": True})),
    ])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert rec["changed"] == ["/obj/geo/b", "/stage/assign1", "/img/b"]
    assert rec["set"] == []


def test_a_gateway_call_is_read_as_its_inner_tool():
    gateway = {"type": "tool_use", "id": "c1", "name": "synapse_call_tool",
               "input": {"name": "houdini_set_parm",
                         "args": {"node": "/stage/key", "parm": "exposure", "value": 3}}}
    msgs = _turn([(gateway,
                   _res(1,{"node": "/stage/key", "parm": "exposure", "value": 3}))])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert _sets(rec) == [{"node": "/stage/key", "parm": "exposure", "value": 3}]
    assert rec["state"] == "changed"


def test_unbacked_is_reply_findings_as_today():
    from synapse.panel.claim_check import reply_findings
    msgs = _turn([(_use(1, "synapse_inspect_node", node="/stage/a"), _res(1, {}))],
                 "I deleted the old nodes.")
    text = T.reply_text(msgs)
    assert text == "I deleted the old nodes."
    rec = T.build_turn_check(msgs, [], _DONE, text)
    assert rec["unbacked"] == reply_findings(text, msgs)
    assert rec["unbacked"]["unbacked"] == ["delete"]


def test_reply_text_skips_harness_endings_and_earlier_requests():
    from synapse.panel.history_view import ending_block
    msgs = _turn([])
    msgs[-1] = {"role": "assistant", "content": [ending_block("I stopped: no progress.")]}
    assert T.reply_text(msgs) == ""     # not the previous request's "Set it."
    # Narration from an earlier round of this request is not the answer.
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0)])
    msgs[-3]["content"].insert(0, {"type": "text", "text": "I created a light first."})
    msgs[-1] = {"role": "assistant", "content": [{"type": "tool_use", "id": "z",
                                                  "name": "x", "input": {}}]}
    assert T.reply_text(msgs) == ""


@pytest.mark.parametrize("messages, scope, ledger, text", [
    (None, None, None, None),
    ("garbage", 7, "ledger", 3),
    ([1, "x", {"role": "user"}, {"content": [None, 5, {"type": "tool_use"}]}], ["/a", None, 3],
     {"outcome": object()}, ""),
    ([{"role": "user", "content": "go"},
      {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": None,
                                         "input": "notadict"},
                                        {"type": "tool_use", "id": "b",
                                         "name": "houdini_set_parm", "input": None}]},
      {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "b",
                                    "content": [{"type": "text", "text": "[1,2"}],
                                    "is_error": False}]}],
     object(), {"outcome": "no_progress", "no_progress": "x"}, None),
])
def test_never_raises_on_garbage(messages, scope, ledger, text):
    rec = T.build_turn_check(messages, scope, ledger, text)
    assert set(rec) == {"version", "state", "stop_reason", "made", "changed", "set",
                        "landed_differently", "failed", "unbacked", "source"}
    assert rec["state"] in ("changed", "unchanged", "failed", "stopped")
    assert T.reply_text(messages) in ("",) or isinstance(T.reply_text(messages), str)


# ---------------------------------------------------------------------------
# The worker seam
# ---------------------------------------------------------------------------

class _Provider:
    id = "fake"
    model_identity = "fake-model-1"

    def __init__(self, script):
        self._script = list(script)
        self.last_usage = None

    def resolve_key(self):
        return "key"

    def key_error_message(self):
        return "no key"

    def stream(self, **_kw):
        self.last_usage = {"input_tokens": 1, "output_tokens": 1}
        return self._script.pop(0)


@pytest.fixture
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "usage" / "turns.jsonl"
    monkeypatch.setenv("SYNAPSE_USAGE_LEDGER", str(path))
    return path


def _worker(cw, provider, request_text="set the exposure"):
    w = cw.ClaudeWorker([{"role": "user", "content": request_text}], tools=[],
                        provider=provider)
    for sig in ("tool_status", "activity_changed", "token_received",
                "stream_done", "stream_error"):
        setattr(w, sig, MagicMock())
    return w


def test_the_worker_sets_last_turn_check_and_the_ledger_row_carries_it(
        claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    # The MCP envelope the panel's client returns (one JSON text block), with
    # the handler's repaired parm name inside: the worker unwraps it
    # (core.tool_results.unpack_tool_result) before it reaches the history.
    def _mcp(name, inp):
        payload = {"node": inp.get("node"), "parm": "xn__inputsintensity_i0a",
                   "parm_requested": inp.get("parm"), "value": inp.get("value"),
                   "observed": inp.get("value"), "mismatch": False}
        return {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
    monkeypatch.setattr(cw, "try_mcp_tool_call", _mcp)
    blocks = [{"type": "tool_use", "id": "t1", "name": "houdini_set_parm",
               "input": {"node": "/stage/key", "parm": "intensity", "value": 2}}]
    w = _worker(cw, _Provider([("tool_use", blocks),
                               ("end_turn", [{"type": "text",
                                              "text": "I deleted the old light. Intensity is 2."}])]),
                request_text="set the intensity")
    # The gate would send this false "deleted" back to the model
    # (tests/test_truth_gate.py). Off here, so the finding itself is recorded.
    w._truth_gate = None
    w._request_scope = RS.begin("test")
    try:
        w._request_scope.record(["/stage/key_made"])
        assert w.last_turn_check is None
        w._conversation_loop("key")
    finally:
        RS.end(w._request_scope)
    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    rec = rows[0]["turn_check"]
    assert rec == w.last_turn_check
    assert rec["state"] == "changed"
    assert rec["made"] == ["/stage/key_made"]
    assert rec["changed"] == ["/stage/key"]
    assert _sets(rec) == [{"node": "/stage/key", "parm": "xn__inputsintensity_i0a", "value": 2}]
    # The same findings the claim check recorded on the row today.
    assert rec["unbacked"]["unbacked"] == ["delete"]
    assert rec["unbacked"] == rows[0]["reply_findings"]


def test_worker_refuses_exposure_in_ledger_before_dispatch(
        claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    mcp = MagicMock(return_value=None)
    monkeypatch.setattr(cw, "try_mcp_tool_call", mcp)
    blocks = [_use(1, "houdini_set_parm", node="/stage/key", parm="exposure", value=2)]
    w = _worker(cw, _Provider([("tool_use", blocks),
                               ("end_turn", [{"type": "text", "text": "Exposure is 2."}])]))
    w._dispatch_off_main = MagicMock()
    monkeypatch.setattr(cw, "_wait_budget", lambda _: 0)
    w._conversation_loop("key")
    mcp.assert_not_called()
    w._dispatch_off_main.assert_not_called()
    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["turn_check"] == w.last_turn_check
    rec = rows[0]["turn_check"]
    assert rec["state"] == "failed"
    assert rec["changed"] == rec["made"] == rec["set"] == []
    assert len(rec["failed"]) == 1 and "states no Exposure for this light" in rec["failed"][0]["why"]
    assert not rec["failed"][0].get("unconfirmed")


@pytest.mark.parametrize("route", ["timeout", "unreadable", "null_content"])
@pytest.mark.parametrize("second", ["houdini_set_parm", "houdini_get_parm"])
def test_worker_distinguishes_lost_non_translation_edit_from_read(
        claude_worker_module, ledger_path, monkeypatch, route, second):
    cw = claude_worker_module
    blocks = [_use(1, "houdini_set_parm", node="/obj/box1", parm="width", value=2),
              _use(2, second, node="/obj/box2", parm="width",
                   **({"value": 3} if second == "houdini_set_parm" else {}))]

    def dispatch(name, args):
        if args["node"] == "/obj/box1":
            payload = dict(args, observed=2, mismatch=False)
            return {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
        if route == "unreadable":
            raise ValueError("unreadable result")
        if route == "null_content":
            return {"isError": False, "content": None}

    monkeypatch.setattr(cw, "try_mcp_tool_call", dispatch)
    monkeypatch.setattr(cw, "_wait_budget", lambda _: 0)
    w = _worker(cw, _Provider([("tool_use", blocks),
                               ("end_turn", [{"type": "text", "text": "Check the second box."}])]),
                request_text="Set the first width and check the second.")
    w._dispatch_off_main = MagicMock()
    w._conversation_loop("key")
    assert w._dispatch_off_main.call_count == int(route == "timeout")
    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["turn_check"] == w.last_turn_check
    rec = w.last_turn_check
    assert rec["changed"] == ["/obj/box1"]
    assert _sets(rec) == [{"node": "/obj/box1", "parm": "width", "value": 2}]
    assert len(rec["failed"]) == 1
    assert bool(rec["failed"][0].get("unconfirmed")) == (second == "houdini_set_parm")


def test_the_worker_row_survives_a_turn_check_that_cannot_build(
        claude_worker_module, ledger_path, monkeypatch):
    cw = claude_worker_module
    import synapse.panel.turn_check as tc

    def boom(*_a, **_k):
        raise RuntimeError("no")
    monkeypatch.setattr(tc, "build_turn_check", boom)
    w = _worker(cw, _Provider([("end_turn", [{"type": "text", "text": "hi"}])]))
    w._conversation_loop("key")
    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["turn_check"] is None
    assert rows[0]["outcome"] == "completed"
    assert w.last_turn_check is None


# ---------------------------------------------------------------------------
# asked / landed: the row speaks for what the parm read back, not the request
# ---------------------------------------------------------------------------

def _run_26481e():
    path = os.path.join("C:/synapse-build/loop-runs/v5.105.7/dialogue-loop/runsL/26481e/p1.json")
    return path if os.path.exists(path) else None


# The call and result exactly as run 26481e (dialogue-loop runsL/26481e/p1.json,
# messages 17-18) recorded them: asked "1600 900 1", read back "8192 8192 1".
_R26481E_USE = {"type": "tool_use", "id": "HysfqEVcNNm90zvmCCu7MdQ3Mt36763Y",
                "name": "houdini_set_parm",
                "input": {"node": "/out/karma_settings", "parm": "resolutionMenu",
                          "value": "1600 900 1", "mode": "replace"}}
_R26481E_RESULT = {
    "type": "tool_result", "tool_use_id": "HysfqEVcNNm90zvmCCu7MdQ3Mt36763Y",
    "content": json.dumps({
        "synapse_reported_misses": {"note": "This call ran but reported misses. Name each one to the artist.",
                                    "misses": ["readback mismatch"]},
        "authored": {"keyframe_count": [1], "mode": "replace"}, "mismatch": True,
        "node": "/out/karma_settings", "observed": "8192 8192 1", "parm": "resolutionMenu",
        "receipt": {"write": "applied", "readback": {"state": "mismatch", "requested": "1600 900 1",
                                                     "observed": "8192 8192 1", "raw_authored": None}},
        "undo": "One Ctrl+Z reverses: set parameter", "value": "1600 900 1"}),
    "is_error": False}


def test_26481e_resolution_menu_landed_differently():
    msgs = _turn([(_R26481E_USE, _R26481E_RESULT)])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    entry = rec["set"][0]
    assert entry["asked"] == "1600 900 1" and entry["landed"] == "8192 8192 1"
    assert entry["as_asked"] is False
    assert rec["landed_differently"] == [{"node": "/out/karma_settings", "parm": "resolutionMenu",
                                          "asked": "1600 900 1", "landed": "8192 8192 1"}]
    assert rec["changed"] == [] and rec["state"] == "unchanged"
    from synapse.panel import capability_view as cv
    text, tone, rows = cv.turn_row(rec)
    assert "1 value landed differently" in text and "made no changes" not in text
    assert tone == "warn"
    assert ("/out/karma_settings", "resolutionMenu asked 1600 900 1, landed 8192 8192 1") in rows


def test_26481e_as_recorded_on_disk():
    path = _run_26481e()
    if path is None:
        pytest.skip("run 26481e not on this machine")
    with open(path, encoding="utf-8") as fh:
        msgs = json.load(fh)["turn_messages"]
    rec = T.build_turn_check(msgs, [], _DONE, "")
    off = [e for e in rec["landed_differently"] if e["parm"] == "resolutionMenu"]
    assert off and off[0]["asked"] == "1600 900 1" and off[0]["landed"] == "8192 8192 1"
    ok = [e for e in rec["set"] if e["parm"] == "rendersettings"]
    assert ok and ok[0]["as_asked"] is True


def test_landed_uses_readbacks_tolerance_not_a_new_one():
    from synapse.server import parm_authored
    near = 2.0 + 1e-12
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0, observed=near, mismatch=None)])
    assert T.build_turn_check(msgs, [], _DONE, "")["set"][0]["as_asked"] is True
    far = 2.0 + 1e-6
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0, observed=far, mismatch=None)])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert rec["set"][0]["as_asked"] is False and rec["landed_differently"]
    assert parm_authored._close(2.0, near) and not parm_authored._close(2.0, far)


def test_a_clamped_value_is_landed_differently_and_a_good_one_is_changed():
    msgs = _turn([_set_ok(1, "/stage/key", "exposure", 2.0),
                  _set_ok(2, "/obj/geo/scatter", "npts", -5, observed=0, mismatch=True)])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert rec["changed"] == ["/stage/key"]
    assert rec["landed_differently"] == [{"node": "/obj/geo/scatter", "parm": "npts",
                                          "asked": -5, "landed": 0}]
    assert rec["state"] == "changed"


def test_parms_form_splits_the_read_back_per_parm():
    result = {"authored": {"wrote": ["/out/karma_settings/res_fraction",
                                     "/out/karma_settings/res_overridex",
                                     "/out/karma_settings/res_overridey"]},
              "mismatch": True, "node": "/out/karma_settings",
              "observed": ["specific", 1, 2], "parm": ["res_fraction", "res_override"],
              "parms": {"res_fraction": "specific", "res_override": 1}}
    msgs = _turn([(_use(1, "houdini_set_parm", node="/out/karma_settings",
                        parms={"res_fraction": "specific", "res_override": 1}), _res(1, result))])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    by = {e["parm"]: e for e in rec["set"]}
    assert by["res_fraction"]["landed"] == "specific" and by["res_fraction"]["as_asked"] is True
    assert by["res_override"]["landed"] == [1, 2] and by["res_override"]["as_asked"] is False
    assert rec["changed"] == ["/out/karma_settings"]


def test_no_read_back_keeps_the_old_entry_and_counts_as_changed():
    msgs = _turn([(_use(1, "houdini_set_parm", node="/stage/key", parm="exposure", value=3),
                   _res(1, {"node": "/stage/key", "parm": "exposure", "value": 3}))])
    rec = T.build_turn_check(msgs, [], _DONE, "")
    assert rec["set"][0]["landed"] is None and "as_asked" not in rec["set"][0]
    assert rec["changed"] == ["/stage/key"] and rec["landed_differently"] == []
