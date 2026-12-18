"""The turn receipt credits every builder the worker may call.

THE GAP (the recorded D6 GUI test, 2026-10-02). After a turn that drew the
camera path the panel showed no receipt or history note. ``_turn_evidence``
credits a tool as a change only when its NAME carries one of the ``_MUTATORS``
keywords, and ``synapse_spatial_trail`` carried none. ``_on_done`` then hides
the receipt, so the artist's only way back was Houdini's own undo.
``synapse_solaris_assemble_chain`` had the same gap and nobody had met it yet.

THE PIN. The worker's builder allowlist is the short list of composite tools
the autonomous worker may run despite a 'review' gate: each one is a scene
change in one undo step, which is exactly what a receipt is for. Every name on
it must earn credit, so adding a builder without crediting it fails here and
not at the panel.

WHAT THIS DOES NOT CLAIM. The keyword list is still a name heuristic. Other
tools that are not read-only still carry no keyword: 30 of those the worker
may call, counted on 2026-10-02, among them houdini_modify_usd_prim and
houdini_reference_usd. Crediting from the undo stack instead of from names is
the fix, and it is not made here.

The ``test_identify_button`` convention: the real unbound method on a fake
self, with no QApplication and no Houdini.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qt_stub_window import qt_stub_window  # noqa: E402

with qt_stub_window():
    from synapse.panel.synapse_panel import SynapsePanel  # noqa: E402

from synapse.panel import worker_policy  # noqa: E402


def _evidence(tools):
    fake = SimpleNamespace(_turn_tools=list(tools), _MUTATORS=SynapsePanel._MUTATORS)
    return SynapsePanel._turn_evidence(fake)


@pytest.mark.parametrize("tool", sorted(worker_policy._WORKER_BUILDER_ALLOWLIST))
def test_every_builder_the_worker_may_call_earns_a_receipt(tool):
    credit, flags, _paths = _evidence([(tool, "ok", "")])
    assert credit == [("DECISION", tool, "")], (
        "%s changes the scene and is on the worker's builder allowlist, but no "
        "_MUTATORS keyword matches its name, so a turn that ran it shows no "
        "receipt and no REVERT" % tool)
    assert flags == [("ok", tool)]


def test_the_allowlist_still_holds_the_tools_this_pin_was_written_for():
    """If the allowlist is renamed or emptied the parametrize above passes
    vacuously. Name the four it must cover."""
    assert {"synapse_solaris_build_graph", "synapse_solaris_assemble_chain",
            "synapse_spatial_trail",
            "synapse_add_explode_control"} <= set(worker_policy._WORKER_BUILDER_ALLOWLIST)


def test_a_failed_builder_is_a_flag_and_never_a_credit():
    credit, flags, _paths = _evidence([("synapse_spatial_trail", "failed", "No trail drawn")])
    assert credit == []
    assert flags == [("fail", "synapse_spatial_trail — No trail drawn")]


def test_reads_stay_uncredited():
    """The trail's read-only twin measures and writes nothing: no receipt."""
    for tool in ("synapse_spatial_path", "houdini_stage_info", "houdini_query_prims",
                 # carry "render" and are registry read_only (the panel's
                 # model is refused cops_analyze_render, which force-cooks):
                 "synapse_assess_render_ready", "synapse_render_farm_status",
                 "synapse_render_processes", "cops_analyze_render"):
        credit, _flags, _paths = _evidence([(tool, "ok", "")])
        assert credit == [], tool


def test_a_turn_that_ends_on_an_error_still_shows_its_receipt():
    """The worker builds last_turn_check on the error path too (stop_reason
    "error"); the panel used to show only "We hit a snag" and hide what the
    turn made before the stop, with its history note."""
    from unittest.mock import MagicMock
    receipt = MagicMock()
    fake = SimpleNamespace(
        sender=lambda: None, _task_connection=None,
        _worker=SimpleNamespace(get_terminal_messages=lambda: None),
        _set_thinking=lambda on: None, _streaming_started=False,
        _chat=SimpleNamespace(append_system_message=lambda text: None),
        _set_busy=lambda busy: None, _show_turn_end_receipt=receipt,
        _refresh_token_surfaces=lambda: None, _refresh_engine_selector=lambda: None,
        _conversation_rebind_pending=False)
    SynapsePanel._on_error(fake, "boom")
    receipt.assert_called_once_with()


def test_a_turn_that_never_started_shows_no_receipt():
    """_start_worker can fail before a worker exists: no receipt then, or it
    would show the previous turn's credit again."""
    from unittest.mock import MagicMock
    receipt = MagicMock()
    fake = SimpleNamespace(
        sender=lambda: None, _task_connection=None, _worker=None,
        _set_thinking=lambda on: None, _streaming_started=False,
        _chat=SimpleNamespace(append_system_message=lambda text: None),
        _set_busy=lambda busy: None, _show_turn_end_receipt=receipt,
        _refresh_token_surfaces=lambda: None, _refresh_engine_selector=lambda: None,
        _conversation_rebind_pending=False)
    SynapsePanel._on_error(fake, "boom")
    receipt.assert_not_called()


@pytest.mark.parametrize("with_credit", [True, False])
def test_lost_reply_withholds_badge_and_revert_even_after_a_confirmed_edit(monkeypatch, with_credit):
    from unittest.mock import MagicMock
    from synapse.panel import capability_view as cv, turn_revert
    from synapse.panel import synapse_panel as panel_module

    monkeypatch.setattr(cv, "scene_readback", lambda *_: None)
    monkeypatch.setattr(panel_module.c, "repolish", lambda widget: None)
    before = ("Artist: setup",)
    after = ("SYNAPSE: second", "SYNAPSE: first") + before
    undo = MagicMock()
    undo.areEnabled.return_value = True
    undo.undoLabels.return_value = after
    monkeypatch.setattr(turn_revert, "hou_undos", lambda: undo)
    panel = SimpleNamespace(
        _turn_undo_before=before, _turn_undo_after=after, _receipt_stamp=MagicMock(),
        _receipt_badge=MagicMock(), _receipt_history=MagicMock(), _turn_receipt=MagicMock(),
        _sync_consent_slot=MagicMock(), _show_turn_receipt=MagicMock(), _chat=MagicMock(),
        _hide_turn_receipt=MagicMock(), _set_face=MagicMock(), _send=MagicMock())
    record = dict(version=1, state="changed" if with_credit else "failed",
                  changed=["/stage/fill"] if with_credit else [],
                  failed=[{"tool": "houdini_set_parm", "node": "/stage/key",
                           "unconfirmed": True, "later_read": {"parm": "tx", "value": 3}}])
    credit = [("DECISION", "houdini_set_parm", "")] if with_credit else []
    SynapsePanel._fill_turn_receipt(panel, credit, record)
    assert "Edit unconfirmed" in panel._receipt_stamp.setText.call_args.args[0]
    assert "returned 3" in panel._receipt_stamp.setText.call_args.args[0]
    panel._receipt_badge.hide.assert_called_once()
    panel._receipt_history.hide.assert_called_once()
    panel._show_turn_receipt.assert_not_called()
    assert panel._turn_undo_after is None
    assert SynapsePanel._on_revert(panel) is False
    assert SynapsePanel._on_revert(panel, "set_parm") is False
    panel._send.assert_not_called()
    undo.performUndo.assert_not_called()
