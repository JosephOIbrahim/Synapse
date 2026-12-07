"""5.105.2: the hwebserver stops itself when Houdini announces it is quitting.

Houdini 22.0.400 crashed on exit (signal 11 in _haio.pyd, under
NET_WebServer::handleExit in UT_Exit) while this server was still up. The
adapter registers a hipFile event callback that stops the server on BeforeQuit.
These tests pin the wiring without a live Houdini. Whether BeforeQuit arrives
early enough to prevent the crash is a live question, checked separately.
"""
from __future__ import annotations

import types

import pytest

from synapse.server import hwebserver_adapter as adapter


class _HipFile:
    def __init__(self):
        self.callbacks = []

    def addEventCallback(self, fn):
        self.callbacks.append(fn)

    def removeEventCallback(self, fn):
        self.callbacks.remove(fn)


def _fake_hou():
    return types.SimpleNamespace(
        hipFile=_HipFile(),
        hipFileEventType=types.SimpleNamespace(BeforeQuit="BeforeQuit", AfterLoad="AfterLoad"),
    )


@pytest.fixture
def fake(monkeypatch):
    hou = _fake_hou()
    monkeypatch.setattr(adapter, "hou", hou)
    monkeypatch.setattr(adapter, "_quit_hooked", False)
    stops = []
    monkeypatch.setattr(adapter, "stop_hwebserver", lambda: stops.append(1))
    return hou, stops


def test_hook_registers_once(fake):
    hou, _ = fake
    adapter._hook_quit()
    adapter._hook_quit()
    assert hou.hipFile.callbacks == [adapter._on_hip_event]


def test_before_quit_stops_the_server(fake):
    hou, stops = fake
    adapter._on_hip_event(hou.hipFileEventType.BeforeQuit)
    assert stops == [1]


def test_other_hip_events_leave_the_server_running(fake):
    hou, stops = fake
    adapter._on_hip_event(hou.hipFileEventType.AfterLoad)
    assert stops == []


def test_a_failing_stop_never_escapes_into_houdinis_exit(fake, monkeypatch):
    hou, _ = fake

    def boom():
        raise RuntimeError("stop failed")

    monkeypatch.setattr(adapter, "stop_hwebserver", boom)
    adapter._on_hip_event(hou.hipFileEventType.BeforeQuit)   # must not raise


def test_unhook_removes_the_callback(fake):
    hou, _ = fake
    adapter._hook_quit()
    adapter._unhook_quit()
    assert hou.hipFile.callbacks == [] and adapter._quit_hooked is False


def test_no_hou_means_no_hook(monkeypatch):
    monkeypatch.setattr(adapter, "hou", None)
    monkeypatch.setattr(adapter, "_quit_hooked", False)
    adapter._hook_quit()
    assert adapter._quit_hooked is False


def test_stop_unhooks_before_shutting_down():
    import inspect
    src = inspect.getsource(adapter.stop_hwebserver)
    assert src.index("_unhook_quit()") < src.index("requestShutdown")
    assert "_hook_quit()" in inspect.getsource(adapter.start_hwebserver)
