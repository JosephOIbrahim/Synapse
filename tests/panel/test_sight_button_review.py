"""Review of the Sight button and the footer order: each test is a fault found, and fails until it is fixed."""
import json
import os
import re
import threading
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402

if not isinstance(QtWidgets.QApplication, type):
    pytest.skip("Real Qt required, not a mock QApplication", allow_module_level=True)

from synapse.host import retina_worker  # noqa: E402
from synapse.panel import render_check  # noqa: E402
from synapse.panel import sight_button as sb  # noqa: E402
from synapse.sight import renders, settings, viewport  # noqa: E402
from synapse.sight.contract import UNCHANGED, Finding, Shot, View  # noqa: E402
from synapse.sight.turn import TurnSight  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
PY = "C:/tools/python.exe"
ROOT = Path(__file__).resolve().parents[2]
VIEW = View("view1", "persp1", "/stage", "/cam", (1,), (960, 540), 1.0, "GL", "/stage/out")


@pytest.fixture
def saved(tmp_path, monkeypatch):
    path = tmp_path / "sight.json"
    monkeypatch.setenv(settings.PATH_ENV, str(path))
    monkeypatch.delenv(settings.ON_ENV, raising=False)
    monkeypatch.delenv(retina_worker.ENV_VAR, raising=False)
    monkeypatch.setattr(settings, "_paused", False)
    monkeypatch.setattr(retina_worker, "run_hello", lambda python: {"ok": True})

    def write(on, python=PY):
        checked = {"python": python, "opencv": "5.1.0", "gpu": True, "gpu_name": ""}
        path.write_text(json.dumps({"on": on, "python": python, "checked": checked}), encoding="utf-8")

    write.read = lambda: json.loads(path.read_text(encoding="utf-8"))
    return write


def _button(on_main=lambda fn: fn()):
    button, work = sb.SightButton(), []
    button.sight = sb.SightController(button, lambda line: None, launch=work.append, on_main=on_main)
    return button, work


def _off_the_main_thread(call):
    thread = threading.Thread(target=call)
    thread.start()
    thread.join(10)


def test_a_busy_houdini_does_not_leave_the_button_stuck(saved):
    # run_on_main gives up after 10 s (a cook): _busy stays True, the button stays disabled, Sight cannot be switched off.
    def gives_up(fn):
        raise RuntimeError("Houdini's main thread is busy")
    saved(on=False)
    button, work = _button(on_main=gives_up)
    button.click()
    try:
        work.pop()()
    except RuntimeError:
        pass
    button.sight.refresh()
    assert settings.status()["on"] and button.isEnabled() and button.text() == "Sight on"


def test_keyboard_focus_shows_the_real_state(saved):
    # Only hover refreshes: after another session turns Sight on, a keyboard user still reads "off".
    saved(on=False)
    button, _ = _button()
    saved(on=True)
    QtWidgets.QApplication.sendEvent(button, QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn,
                                                               QtCore.Qt.FocusReason.TabFocusReason))
    assert button.text() == "Sight on"


def test_a_click_on_a_stale_on_does_not_turn_sight_on(saved):
    # The click acts on the real state, not the shown one: pressing "on" to stop it starts it.
    saved(on=True)
    button, work = _button()
    saved(on=False)
    button.click()
    for job in work:
        job()
    assert saved.read()["on"] is False


def test_off_between_the_check_and_the_save_is_not_overwritten(saved, monkeypatch):
    # turn_on tests the off-counter, then saves (up to 2 s behind another session's lock): an Off in between is lost.
    saved(on=False)
    real = settings._update

    def update(**change):
        if change.get("on") is True:
            settings.turn_off()
        return real(**change)
    monkeypatch.setattr(settings, "_update", update)
    settings.turn_on()
    assert saved.read()["on"] is False


class Eyes:
    """A viewer whose view changed, switched off while the last picture is being taken."""

    def take(self, folder, tag, like=None):
        if tag == "after2":
            settings.turn_off()
        return Shot(path=os.path.join(folder, tag), view=VIEW)

    def comparable(self, a, b):
        return "" if self.same else "the camera moved"

    def shows(self, view, nodes):
        return True


def test_off_stops_the_closing_picture_worker(saved):
    # turn._alone starts its worker without _stop_if_off(), unlike _run.
    saved(on=True)
    eyes, started, calls = Eyes(), [], []
    # The "before" pair agrees; the closing pair is against a view that moved.
    eyes.comparable = lambda a, b: "the camera moved"
    sight = TurnSight(viewport=eyes, sleep=lambda s: None,
                      compare=lambda *a, **k: started.append(1) or Finding(UNCHANGED))

    def turn():
        sight.before()
        calls.append(sight.closing())
    _off_the_main_thread(turn)
    assert calls == [None] and started == []


def test_off_stops_a_picture_already_waiting_for_the_main_thread(saved, monkeypatch):
    # The off check is made before the take is queued; a click handled first still gets a picture taken.
    saved(on=True)
    taken = []

    def on_main(fn, label):
        if settings.is_on():
            settings.turn_off()        # the click Qt handles before the queued job
        return fn()
    monkeypatch.setattr(viewport, "_on_main", on_main)
    monkeypatch.setattr(viewport, "_take", lambda folder, tag, like: taken.append(tag) or (tag, VIEW))
    _off_the_main_thread(TurnSight(sleep=lambda s: None).before)
    assert taken == []


def test_off_while_a_render_is_copied_starts_no_comparison_worker(saved, monkeypatch):
    # render_check._look checks before the copy (up to 2 GB), and the worker then starts anyway.
    saved(on=True)
    started = []
    key = renders.Key("s.hip", "/out/a", "/cam", "v", 1, (8, 8), "x")
    store = renders.RenderStore()
    store._kept = [renders.Kept(key, "a.exr", 1, "a")]
    store._keep = lambda known, size_of: settings.turn_off() and renders.Kept(key, "b.exr", 1, "b")
    monkeypatch.setattr(renders, "_store", store)
    monkeypatch.setattr(retina_worker, "run_change", lambda *a, **k: started.append(1) or Finding(UNCHANGED))
    render_check._look({"product": "b.exr"})
    assert started == []


def test_a_button_that_reads_off_while_paused_starts_no_render_worker(saved, monkeypatch):
    # Paused reads "Sight off" and a click only resumes, yet finished renders are still compared.
    saved(on=True)
    settings.pause_for_session()
    started = []
    monkeypatch.setattr(renders, "look", lambda known: started.append(1) or ())
    assert _button()[0].text() == "Sight off"
    render_check._look({"product": "b.exr"})
    assert started == []


def test_a_forced_on_tooltip_does_not_contradict_itself_when_paused(saved, monkeypatch):
    # SYNAPSE_SIGHT=1 and paused: "A click starts looking again" beside "a click cannot change that".
    monkeypatch.setenv(settings.ON_ENV, "1")
    saved(on=True)
    settings.pause_for_session()
    tip = _button()[0].toolTip()
    assert not (sb.PAUSED_NOTE in tip and "a click cannot change that" in tip)


def test_a_forced_on_tooltip_does_not_claim_sight_is_on_without_a_python(saved, monkeypatch):
    # SYNAPSE_SIGHT=1 with no Python: the button reads off, the tooltip says the variable "keeps sight on".
    monkeypatch.setenv(settings.ON_ENV, "1")
    button = _button()[0]
    assert button.text() == "Sight off" and "keeps sight on" not in button.toolTip()


def test_the_help_map_lists_the_footer_in_its_drawn_order():
    # The panel's help page still draws the old order and has no Sight button.
    page = (ROOT / "docs" / "help" / "index.html").read_text(encoding="utf-8")
    cells = re.search(r'<div class="cells">(.*?)</div>', page, re.S).group(1)
    ids = re.findall(r'href="#c-(\w+)"', cells)
    assert ids == ["sight", "render", "identify", "flow", "build", "saved", "updates", "commands",
                   "models", "where", "world"]


def test_a_lost_answer_ends_the_busy_face_from_the_worker_thread_and_is_said_once(saved, monkeypatch):
    # The worker may not touch the button itself, and a job that timed out can still run later.
    monkeypatch.setattr(retina_worker, "run_hello", lambda python: {"why": "it has no OpenCV"})
    path = Path(os.environ[settings.PATH_ENV])
    path.write_text(json.dumps({"on": False, "python": PY, "checked": {}}), encoding="utf-8")
    queued, said, work = [], [], []

    def gives_up(fn):
        queued.append(fn)
        raise RuntimeError("Houdini's main thread is busy")
    button = sb.SightButton()
    button.sight = sb.SightController(button, said.append, launch=work.append, on_main=gives_up)
    button.click()
    assert not button.isEnabled()
    _off_the_main_thread(work.pop())
    _APP.processEvents()
    queued.pop()()
    assert button.isEnabled() and button.text() == "Sight off" and len(said) == 1


def test_a_mouse_press_on_a_stale_face_cannot_change_it_under_the_finger(saved):
    # A press gives mouse focus first; neither that nor a panel refresh may redraw what was pressed.
    saved(on=True)
    button, work = _button()
    saved(on=False)
    QtWidgets.QApplication.sendEvent(button, QtGui.QFocusEvent(QtCore.QEvent.Type.FocusIn,
                                                               QtCore.Qt.FocusReason.MouseFocusReason))
    button.setDown(True)
    button.sight.refresh()
    assert button.text() == "Sight on"
    button.setDown(False)
    button.click()
    assert work == [] and saved.read()["on"] is False
    assert button.text() == "Sight off" and settings.status()["says"] in button.toolTip()


def test_a_take_asked_for_before_the_off_is_not_taken(saved, monkeypatch):
    # The turn's own count goes with the take, so an Off between its check and the take still counts.
    saved(on=True)
    taken = []
    monkeypatch.setattr(viewport, "_on_main", lambda fn, label: fn())
    monkeypatch.setattr(viewport, "_take", lambda folder, tag, like: taken.append(tag) or (tag, VIEW))
    with settings.looking(settings.off_count()):
        settings.turn_off()
        shot = viewport.take("folder", "before1")
    assert taken == [] and shot.path == "" and shot.why == "Sight was switched off."
    assert viewport.take("folder", "probe").path == "probe"         # asked for now: the probe still works


@pytest.mark.parametrize("python", [PY, ""])
def test_the_tooltip_ends_with_the_firefly_check_only_where_there_is_one(saved, python):
    saved(on=False, python=python)
    last = _button()[0].toolTip().splitlines()[-1]
    assert (last == sb.FIREFLY_NOTE) is bool(python)


@pytest.mark.parametrize("forced,state,says", [
    ("0", sb.OFF, "cannot switch sight on"), ("0", sb.SETUP, "cannot switch sight on"),
    ("1", sb.ON, "cannot switch sight off"), ("1", sb.PAUSED, "cannot switch sight off"),
    ("1", sb.SETUP, "once a Python is named"), ("", sb.ON, ""),
])
def test_the_forced_note_fits_the_state(monkeypatch, forced, state, says):
    monkeypatch.setenv(settings.ON_ENV, forced)
    note = sb.forced_note(state)
    assert says in note and bool(note) is bool(forced) and note.count(".") <= 1


def test_every_cell_of_the_help_map_has_a_row_and_no_row_names_a_position(saved):
    page = (ROOT / "docs" / "help" / "index.html").read_text(encoding="utf-8")
    cells = re.search(r'<div class="cells">(.*?)</div>', page, re.S).group(1)
    for name in re.findall(r'href="#(c-\w+)"', cells):
        assert 'id="%s"' % name in page
    assert not re.search(r"(First|Second|Third) row|Three rows|Beside Render", page)


def test_a_prompted_edit_redraws_the_button_since_its_look_can_pause_sight(saved, monkeypatch):
    from unittest.mock import MagicMock
    from synapse.panel import look, prompt_drive
    saved(on=True)
    button = _button()[0]

    def paused_by_the_look(call, touched, unread=True):
        settings.pause_for_session()
        return {}, None, ""
    monkeypatch.setattr(look, "around", paused_by_the_look)
    panel = MagicMock()
    panel._spatial_running = panel._recipe_running = False
    panel._refresh_sight = button.sight.refresh
    panel._spatial_launch = panel._spatial_run_on_main = lambda work: work()
    prompt_drive._edit(panel, lambda: ({}, None), lambda result, error: ("Done.", ""), "line", {"changed": []})
    assert button.text() == "Sight off"
