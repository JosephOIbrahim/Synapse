"""The post-build organiser hook, its setting and the overflow switch."""
import os
import sys
import tempfile
import types
from types import SimpleNamespace
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.modules.setdefault("hou", types.ModuleType("hou"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SYNAPSE_REDUCED_MOTION", "1")
if not os.environ.get("SYNAPSE_PANEL_SETTINGS"):
    os.environ["SYNAPSE_PANEL_SETTINGS"] = os.path.join(
        tempfile.mkdtemp(prefix="synapse_org_"), "panel_settings.json")

import pytest

from synapse.core import layout_direction
from synapse.core.errors import SynapseUserError
from synapse.panel import organise_hook as hook
from synapse.panel import settings as pset

STUDIO = {"departments": [], "fallback": "Shared", "reason": ""}
CHECK = {"version": 1, "state": "changed",
         "made": ["/stage/a", "/stage/b", "/obj/geo1/box1", "/stage/a"], "changed": [], "set": []}


@pytest.fixture(autouse=True)
def _own_direction_file(tmp_path, monkeypatch):
    monkeypatch.setenv(layout_direction.PATH_ENV, str(tmp_path / "direction.json"))


def run(check=CHECK, **kw):
    calls = []

    def apply(hou, net, paths, direction, studio, receipt):
        calls.append((net, paths, direction, studio, receipt))
        return {"status": "updated"}
    kw.setdefault("enabled", True)
    kw.setdefault("studio_map", STUDIO)
    out = hook.organise_after_turn(check, object(), apply=apply, **kw)
    return calls, out


def test_one_apply_per_network_with_receipt_in_vertical_by_default():
    calls, out = run()
    assert [c[0] for c in calls] == ["/obj/geo1", "/stage"] and len(out) == 2
    stage = dict((c[0], c) for c in calls)["/stage"]
    assert stage[1] == ["/stage/a", "/stage/b"] and stage[2] == "vertical"
    assert stage[4] == CHECK


@pytest.mark.parametrize("check", [None, {}, {"made": []}, {"made": ["relative"]}, {"changed": ["/stage/a"]}])
def test_no_made_nodes_means_no_call(check):
    assert run(check)[0] == []


def test_disabled_or_no_hou_means_no_call():
    assert run(enabled=False)[0] == []
    assert hook.organise_after_turn(CHECK, None, enabled=True, apply=lambda *a, **k: 1 / 0) == []


@pytest.mark.parametrize("error", [SynapseUserError("Undo is disabled"), ValueError("cycle"),
                                   KeyError("x"), OSError("disk")])
def test_errors_inside_are_caught_and_the_next_network_still_runs(error):
    seen = []

    def apply(hou, net, *a, **k):
        seen.append(net)
        if len(seen) == 1:
            raise error
    out = hook.organise_after_turn(CHECK, object(), apply=apply, studio_map=STUDIO, enabled=True)
    assert len(seen) == 2 and len(out) == 1


def test_hou_error_class_is_caught():
    class Err(Exception):
        pass
    fake = types.SimpleNamespace(Error=Err)

    def apply(*a, **k):
        raise Err("gone")
    assert hook.organise_after_turn(CHECK, fake, apply=apply, studio_map=STUDIO, enabled=True) == []


def _panel_stub(check):
    from synapse.panel.synapse_panel import SynapsePanel
    stub = SimpleNamespace(_worker=SimpleNamespace(last_turn_check=check), _last_request_text="build it")
    return SynapsePanel._organise_after_turn, stub


def test_on_done_calls_organise_before_the_receipt_snapshot():
    pytest.importorskip("synapse.panel.synapse_panel", exc_type=ImportError)
    import inspect
    from synapse.panel.synapse_panel import SynapsePanel
    src = inspect.getsource(SynapsePanel._on_done)
    assert src.index("\"_organise_after_turn\"") < src.index("_show_turn_end_receipt")


def test_it_follows_the_remembered_direction():
    assert {c[2] for c in run()[0]} == {"vertical"}
    assert layout_direction.set_direction("horizontal")
    assert {c[2] for c in run()[0]} == {"horizontal"}


def test_a_write_failure_is_reported():
    from synapse.server import network_organise as org

    def apply(*a):
        raise org.OrganiseWriteError("the network may be partly tidied (RuntimeError: x)")
    out = hook.organise_after_turn(CHECK, object(), enabled=True, apply=apply, studio_map=STUDIO)
    assert [r["status"] for r in out] == ["failed", "failed"]
    assert "partly tidied" in out[0]["reason"]


def test_the_setting_is_on_until_the_artist_turns_it_off(tmp_path):
    path = tmp_path / "s.json"
    assert pset.ORGANISE_BUILDS_DEFAULT is True
    assert pset.organise_builds(pset.load_settings(path)) is True
    path.write_text('{"organise_builds": "no"}')
    assert pset.organise_builds(pset.load_settings(path)) is True
    st = pset.load_settings(path)
    st["organise_builds"] = False
    assert pset.save_settings(st, path)
    assert pset.organise_builds(pset.load_settings(path)) is False


def test_the_one_constant_reaches_an_artist_who_never_chose(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    assert pset.save_settings(pset.load_settings(path), path)      # an unrelated save
    monkeypatch.setattr(pset, "ORGANISE_BUILDS_DEFAULT", False)
    assert pset.organise_builds(pset.load_settings(path)) is False


def test_the_panel_runs_nothing_while_the_setting_is_off():
    pytest.importorskip("synapse.panel.synapse_panel", exc_type=ImportError)
    method, stub = _panel_stub(CHECK)
    with mock.patch.object(hook, "organise_after_turn") as call:
        with mock.patch.object(pset, "organise_builds", return_value=False):
            method(stub)
        call.assert_not_called()
        call.return_value = []
        with mock.patch.object(pset, "organise_builds", return_value=True):
            method(stub)
        args, kwargs = call.call_args
        assert args[0] == CHECK and "build it" not in args and kwargs == {"enabled": True}


def test_the_panel_says_a_partial_pass_and_survives_any_error():
    pytest.importorskip("synapse.panel.synapse_panel", exc_type=ImportError)
    method, stub = _panel_stub(CHECK)
    posted = []
    stub._chat = SimpleNamespace(append_system_message=posted.append)
    failed = [{"status": "failed", "network": "/stage", "reason": "boom"}]
    with mock.patch.object(pset, "organise_builds", return_value=True):
        with mock.patch.object(hook, "organise_after_turn", return_value=failed):
            method(stub)
        assert len(posted) == 1 and "partway: boom" in posted[0]
        with mock.patch.object(hook, "organise_after_turn", side_effect=ZeroDivisionError("x")):
            method(stub)
        with mock.patch.dict(sys.modules, {"hou": None}):
            method(stub)
    assert len(posted) == 1


def test_overflow_switch_is_checked_says_what_it_does_and_persists(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from PySide6 import QtWidgets
    monkeypatch.setenv("SYNAPSE_PANEL_SETTINGS", str(tmp_path / "panel_settings.json"))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from synapse.panel.synapse_panel import SynapsePanel
    p = SynapsePanel()

    def action():
        [act] = [a for a in p._build_overflow_menu().actions()
                 if a.text().startswith("Organise after each build")]
        return act
    try:
        act = action()
        assert act.isCheckable() and act.isChecked()
        assert "request" not in act.text() + act.toolTip()
        for said in ("colour them by department", "box each department", "how many it holds",
                     "box or a note is an undo step", "the model can read them"):
            assert said in act.toolTip()
        act.setChecked(False)
        assert pset.organise_builds() is False
        assert not action().isChecked()
    finally:
        p.close()
        app.processEvents()


@pytest.mark.parametrize("undo_step, words", [
    (True, "It is one step in Houdini's Undo history."),
    (False, "It has no Undo step of its own. Undoing the build takes the nodes away.")])
def test_a_tidy_that_stopped_partway_says_how_to_take_it_back(undo_step, words):
    pytest.importorskip("synapse.panel.synapse_panel", exc_type=ImportError)
    method, stub = _panel_stub(CHECK)
    said = []
    stub._chat = SimpleNamespace(append_system_message=said.append)
    failed = [{"status": "failed", "network": "/stage", "reason": "x", "undo_step": undo_step}]
    with mock.patch.object(hook, "organise_after_turn", return_value=failed), \
            mock.patch.object(pset, "organise_builds", return_value=True):
        method(stub)
    assert said == ["Organise after build stopped partway: x. " + words]
