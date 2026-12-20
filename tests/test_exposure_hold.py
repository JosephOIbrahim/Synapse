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
    assert worker._exposure_read_only is True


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
