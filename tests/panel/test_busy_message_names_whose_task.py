"""A refused send says whose task is still running.

Red on v5.105.0: a second press while the artist's own request was still
running said "A SYNAPSE panel task is still running on this workstation",
which read as some other task (Joe's desk check, 2026-12-06).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qt_stub_window import qt_stub_window  # noqa: E402

with qt_stub_window():
    from synapse.panel import synapse_panel as _sp  # noqa: E402


@pytest.fixture
def panel_mod():
    return _sp


class _Panel:
    pass


def _registry_holding(panel_mod, monkeypatch, worker):
    from synapse.host.panel_workers import PanelWorkerRegistry
    registry = PanelWorkerRegistry()
    if worker is not None:
        registry.bind(registry.reserve(), worker)
    monkeypatch.setattr(panel_mod, "_ACTIVE_PANEL_WORKERS", registry)


def _message(panel_mod, own_worker):
    panel = _Panel()
    panel._worker = own_worker
    return panel_mod.SynapsePanel._busy_message(panel)


def test_own_request_still_running(panel_mod, monkeypatch):
    mine = object()
    _registry_holding(panel_mod, monkeypatch, mine)
    assert _message(panel_mod, mine) == (
        "Your last request is still running. Wait for it to finish, or press Stop.")


def test_another_panels_task(panel_mod, monkeypatch):
    _registry_holding(panel_mod, monkeypatch, object())
    said = _message(panel_mod, object())
    assert said.startswith("Another SYNAPSE panel in this Houdini is still running a task.")


def test_this_panel_never_ran_one(panel_mod, monkeypatch):
    _registry_holding(panel_mod, monkeypatch, object())
    assert _message(panel_mod, None).startswith("Another SYNAPSE panel")


def test_the_old_wording_is_gone(panel_mod):
    src = open(panel_mod.__file__, encoding="utf-8").read()
    assert "still running on this workstation" not in src
    assert src.count("self._chat.append_system_message(self._busy_message())") == 3    # a click on the decisions says it too
