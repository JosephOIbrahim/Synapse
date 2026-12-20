"""A missing scene hash authorizes no history movement."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import shared.bridge as b  # noqa: E402
from shared.bridge import LosslessExecutionBridge  # noqa: E402


def _fake_hou(raises: bool):
    def perform_undo():
        if raises:
            raise RuntimeError("undo stack empty")

    return SimpleNamespace(undos=SimpleNamespace(performUndo=perform_undo))


def _run(monkeypatch, raises: bool):
    from unittest.mock import Mock
    host = _fake_hou(raises)
    host.undos.performUndo = Mock(wraps=host.undos.performUndo)
    monkeypatch.setattr(b, "hou", host, raising=False)
    bridge = LosslessExecutionBridge()
    integrity = SimpleNamespace(scene_hash_before="", delta_hash="")
    note = bridge._guarded_rollback(integrity, "/obj")
    host.undos.performUndo.assert_not_called()
    return integrity, note


def test_undo_raised_is_rollback_incomplete(monkeypatch):
    integrity, note = _run(monkeypatch, raises=True)
    assert integrity.delta_hash == "rollback_incomplete"
    assert note and "Inspect the scene" in note
    assert note.startswith("SYNAPSE did not undo this operation on /obj") and "rollback incomplete" not in note


def test_even_available_undo_is_not_authority(monkeypatch):
    integrity, note = _run(monkeypatch, raises=False)
    assert integrity.delta_hash == "rollback_incomplete"
    assert note and "Changes may remain" in note
