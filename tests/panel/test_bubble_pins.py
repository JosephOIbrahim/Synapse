"""Every SYNAPSE panel button carries the same info bubble.

Hover shows the tooltip; press and hold (~500 ms) shows a bubble with the same
text, and releasing after the bubble appeared does not fire the click.

Scope. COVERED: every QAbstractButton the real panel owns after construction,
with each face shown once (the buttons Qt builds in the main tree, hidden ones
included), plus any button added later. OUT OF SCOPE, built only on demand and not reachable offscreen without
driving a dialog: the Connection, Doctor, Notifications, Project rules, Saved
networks, Render workspace and Selection inspector dialogs, the model picker
popup, consent cards (built when a proposal arrives) and QMenu actions (not
buttons). Disabled buttons receive no mouse events from Qt, so they keep the
hover tooltip only.
"""
import gc
import os
import re
import sys
import weakref
import tempfile
import types

import pytest

sys.modules.setdefault("hou", types.ModuleType("hou"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SYNAPSE_REDUCED_MOTION", "1")
if not os.environ.get("SYNAPSE_PANEL_SETTINGS"):
    os.environ["SYNAPSE_PANEL_SETTINGS"] = os.path.join(
        tempfile.mkdtemp(prefix="synapse_bubbles_"), "panel_settings.json")

try:
    from PySide6 import QtWidgets
    _HAVE_QT = "PySide" in getattr(QtWidgets.QApplication, "__module__", "")
except Exception:  # pragma: no cover
    _HAVE_QT = False

qt = pytest.mark.skipif(not _HAVE_QT, reason="PySide unavailable - run via hython")
_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return _APP


def _panel():
    _app()
    from synapse.panel.synapse_panel import SynapsePanel
    p = SynapsePanel()
    p.resize(340, 760)
    p.show()
    _app().processEvents()
    for face in ("work", "token", "review", "direct"):
        try:
            p._set_face(face)
        except (KeyError, ValueError, AttributeError):
            pass
        _app().processEvents()
    return p


def _dispose(p):
    from PySide6.QtCore import QTimer
    for t in p.findChildren(QTimer):
        t.stop()
    p.close()
    p.deleteLater()
    _app().processEvents()


@pytest.fixture(autouse=True)
def _no_armed_freeze_chain():
    yield
    try:
        from synapse.server.freeze_chain import shutdown_freeze_chain
        shutdown_freeze_chain()
    except ImportError:
        pass


def _bad(button):
    from synapse.panel import bubbles
    text = bubbles.bubble_text(button)
    return (not text) or bubbles.is_placeholder(text) or text == button.text().strip()


def _describe(button):
    return "%s %r %r" % (type(button).__name__, button.objectName(), button.text())


# ------------------------------------------------------------------ pure rules
@qt
def test_bubble_text_precedence():
    from synapse.panel import bubbles
    _app()
    b = QtWidgets.QPushButton("x")
    b.setObjectName("DsBubbleUnitTest")
    b.setToolTip("tip")
    assert bubbles.bubble_text(b) == "tip"
    bubbles.BUBBLES["DsBubbleUnitTest"] = "registry"
    try:
        assert bubbles.bubble_text(b) == "registry"
        bubbles.set_bubble(b, "explicit")
        assert bubbles.bubble_text(b) == "explicit"
        bubbles.set_bubble(b, lambda: "live")
        assert bubbles.bubble_text(b) == "live"
        bubbles.set_bubble(b, lambda: int("x"))   # a failing callable falls through
        assert bubbles.bubble_text(b) == "registry"
    finally:
        bubbles.BUBBLES.pop("DsBubbleUnitTest", None)


@qt
def test_planted_bare_button_fails_the_check():
    """Negative control: a button with no text for the bubble is caught."""
    _app()
    bare = QtWidgets.QPushButton("Bare")
    assert _bad(bare)
    bare.setToolTip("Does one thing.")
    assert not _bad(bare)
    bare.setToolTip("TODO")
    assert _bad(bare)


# -------------------------------------------------------------------- the pin
@qt
def test_every_panel_button_has_a_bubble():
    from synapse.panel import bubbles
    p = _panel()
    try:
        buttons = bubbles.all_buttons(p)
        assert len(buttons) >= 25, "the walk found too few buttons: %d" % len(buttons)
        missing = [_describe(b) for b in buttons if _bad(b)]
        assert not missing, "buttons with no bubble text: %s" % missing
        uncovered = [_describe(b) for b in buttons if not bubbles.is_covered(b)]
        assert not uncovered, "buttons the filter does not cover: %s" % uncovered
        # negative control: a button outside every registered root is not covered
        stray = QtWidgets.QPushButton("Stray")
        assert not bubbles.is_covered(stray)
        # a planted bare button under the panel is caught by the same walk
        planted = QtWidgets.QPushButton("Planted", p)
        try:
            assert [b for b in bubbles.all_buttons(p) if _bad(b)] == [planted]
        finally:
            planted.deleteLater()
    finally:
        _dispose(p)


def _real_counts():
    """(tools at a 16k window, tools at a large one), counted from the policy's own
    tables rather than through the functions the bubble calls."""
    from synapse.mcp._tool_registry import TOOL_JSON
    from synapse.panel import tool_bridge, worker_policy as wp
    names = set(TOOL_JSON) | {group[0] for group in tool_bridge._GROUP_TOOLS}
    allowed = {n for n in names if wp.is_tool_advertised_for_worker(n)}
    return len(allowed & set(wp.COMPACT_WORKER_TOOLS)), len(allowed)


def _false_counts(text):
    """Tool counts a bubble states that are not one of the two real ones."""
    return [n for n in map(int, re.findall(r"(\d+) tools", text)) if n not in _real_counts()]


def test_the_count_check_catches_a_false_count():
    short, full = _real_counts()
    assert 0 < short < full
    assert _false_counts("offered %d tools ... up to %d tools" % (short, full)) == []
    assert _false_counts("offered %d tools" % (short + 1)) == [short + 1]
    assert _false_counts("the 115 tools") == [115]


@qt
def test_every_tool_count_in_a_bubble_is_the_real_one(monkeypatch):
    from synapse.panel import bubbles, tool_bridge
    p = _panel()
    try:
        texts = {_describe(b): bubbles.bubble_text(b) for b in bubbles.all_buttons(p)}
        assert {k: _false_counts(v) for k, v in texts.items() if _false_counts(v)} == {}
        send = bubbles.bubble_text(p._send_btn)
        assert re.findall(r"(\d+) tools", send) == [str(n) for n in _real_counts()]
        assert "16k-token window" in send
        # negative control: a roster that is one tool short makes the text false, and it shows
        roster = tool_bridge.get_anthropic_tools_for_worker()
        monkeypatch.setattr(tool_bridge, "get_anthropic_tools_for_worker", lambda: roster[:-1])
        assert _false_counts(bubbles.bubble_text(p._send_btn))
    finally:
        _dispose(p)


@qt
def test_bubbles_state_the_real_limits(monkeypatch):
    from synapse.panel import bubbles, worker_policy as wp
    for name in (wp._ENV_VAR, wp._PROFILE_ENV_VAR):
        monkeypatch.delenv(name, raising=False)
    p = _panel()
    try:
        by_text = {b.text(): b for b in bubbles.all_buttons(p)}

        def said(text):
            return bubbles.bubble_text(by_text[text])
        assert not wp.is_tool_advertised_for_worker("synapse_scout")
        assert "own model is not given that search" in said("Corpus")
        assert "Does nothing yet" in said("\u2922 open in render view")
        assert "Not available" in said("COMMIT TO /STAGE?")
        assert not wp.is_tool_advertised_for_worker("houdini_hda_package")
        assert "cannot build the HDA" in said("Generate HDA")
        monkeypatch.setenv(wp._ENV_VAR, "unrestricted")
        assert wp.is_tool_advertised_for_worker("houdini_hda_package")
        assert "The model builds the asset file" in said("Generate HDA")
        for b in by_text.values():
            assert "verified" not in bubbles.bubble_text(b).lower(), _describe(b)
            assert "revert" not in bubbles.bubble_text(b).lower(), _describe(b)
    finally:
        _dispose(p)


# ------------------------------------------------------------------- behaviour
class _Shown:
    def __init__(self):
        self.calls = []

    def __call__(self, pos, text, widget=None, *a, **k):
        self.calls.append((text, widget))


def _press(button):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.mousePress(button, Qt.MouseButton.LeftButton)


def _release(button):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    QTest.mouseRelease(button, Qt.MouseButton.LeftButton)


@pytest.fixture
def rig(monkeypatch):
    from PySide6.QtWidgets import QToolTip
    from synapse.panel import bubbles
    monkeypatch.setattr(bubbles, "HOLD_MS", 40)
    shown = _Shown()
    monkeypatch.setattr(QToolTip, "showText", staticmethod(shown))
    _app()
    # Panels closed by earlier tests are destroyed in the next wait. Do that
    # here, or it uses up the time the press is meant to be held for.
    _wait(1)
    root = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(root)
    btn = QtWidgets.QPushButton("Do it")
    btn.setToolTip("Does the thing.")
    lay.addWidget(btn)
    clicks = []
    btn.clicked.connect(lambda *_: clicks.append(1))
    bubbles.install(root)
    root.show()
    _app().processEvents()
    yield root, btn, shown, clicks
    root.close()
    root.deleteLater()
    _app().processEvents()


def _wait(ms):
    from PySide6.QtTest import QTest
    QTest.qWait(ms)


@qt
def test_hover_keeps_the_tooltip_and_hold_shows_the_bubble(rig):
    root, btn, shown, clicks = rig
    assert btn.toolTip() == "Does the thing."
    _press(btn)
    assert shown.calls == []
    _wait(150)
    assert shown.calls and shown.calls[0][0] == "Does the thing."
    assert shown.calls[0][1] is btn
    _release(btn)


@qt
def test_release_after_hold_does_not_click(rig):
    root, btn, shown, clicks = rig
    _press(btn)
    _wait(150)
    _release(btn)
    _app().processEvents()
    assert clicks == [] and not btn.isDown()


@qt
def test_short_click_still_clicks_and_shows_no_bubble(rig):
    root, btn, shown, clicks = rig
    _press(btn)
    _release(btn)
    _wait(120)
    assert clicks == [1]
    assert shown.calls == []


@qt
def test_leaving_before_the_hold_stops_the_timer(rig):
    from PySide6.QtCore import QEvent, QTimer
    root, btn, shown, clicks = rig
    _press(btn)
    _app().sendEvent(btn, QEvent(QEvent.Type.Leave))
    _wait(150)
    assert shown.calls == []
    timers = [t for t in btn.findChildren(QTimer) if t.isActive()]
    assert timers == []
    _release(btn)


@qt
def test_timer_is_stopped_after_release_and_callable_is_live(rig):
    from PySide6.QtCore import QTimer
    from synapse.panel import bubbles
    root, btn, shown, clicks = rig
    state = {"n": 0}

    def live():
        state["n"] += 1
        return "now %d" % state["n"]
    bubbles.set_bubble(btn, live)
    _press(btn)
    _release(btn)
    assert [t for t in btn.findChildren(QTimer) if t.isActive()] == []
    _press(btn)
    _wait(150)
    _release(btn)
    assert shown.calls[-1][0].startswith("now ")


@qt
def test_buttons_added_later_are_covered(rig):
    root, btn, shown, clicks = rig
    late = QtWidgets.QPushButton("Late")
    late.setToolTip("Added after install.")
    root.layout().addWidget(late)
    _press(late)
    _wait(150)
    _release(late)
    assert shown.calls and shown.calls[-1][0] == "Added after install."


@qt
def test_holding_a_real_panel_button_shows_its_text_and_does_not_click(monkeypatch):
    from PySide6.QtWidgets import QToolTip
    from synapse.panel import bubbles
    monkeypatch.setattr(bubbles, "HOLD_MS", 40)
    shown = _Shown()
    monkeypatch.setattr(QToolTip, "showText", staticmethod(shown))
    p = _panel()
    try:
        doctor = p._doctor_btn
        clicks = []
        doctor.clicked.connect(lambda *_: clicks.append(1))
        _press(doctor)
        _wait(150)
        _release(doctor)
        assert shown.calls and shown.calls[-1][0] == doctor.toolTip()
        assert clicks == []
    finally:
        _dispose(p)


@qt
def test_button_added_later_in_a_nested_container_is_covered(rig):
    root, btn, shown, clicks = rig
    outer = QtWidgets.QFrame(root)
    inner = QtWidgets.QWidget(outer)
    late = QtWidgets.QPushButton("Deep", inner)
    late.setToolTip("Nested late.")
    root.layout().addWidget(outer)
    late.show()
    _press(late)
    _wait(150)
    _release(late)
    assert shown.calls and shown.calls[-1][0] == "Nested late."


@qt
def test_callable_bubble_shows_on_hover(rig):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtCore import QEvent
    from synapse.panel import bubbles
    root, btn, shown, clicks = rig
    bubbles.set_bubble(btn, lambda: "live hover")
    ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(2, 2), btn.mapToGlobal(QPoint(2, 2)))
    assert _app().notify(btn, ev) is True
    assert shown.calls[-1][0] == "live hover"
    # a plain-tooltip button is left to Qt's default tooltip
    bubbles.set_bubble(btn, "static")
    n = len(shown.calls)
    _app().notify(btn, QHelpEvent(QEvent.Type.ToolTip, QPoint(2, 2), btn.mapToGlobal(QPoint(2, 2))))
    assert all(c[0] != "static" for c in shown.calls[n:])


@qt
def test_swallowed_release_leaves_button_consistent(rig):
    root, btn, shown, clicks = rig
    btn.setCheckable(True)
    _press(btn)
    _wait(150)
    _release(btn)
    _app().processEvents()
    assert clicks == [] and not btn.isDown() and not btn.isChecked()
    # and a normal click afterwards still works
    _press(btn)
    _release(btn)
    assert clicks == [1]


@qt
def test_hold_on_stop_still_clicks(rig):
    root, btn, shown, clicks = rig
    stop = QtWidgets.QPushButton("Stop", root)
    stop.setObjectName("DsStop")
    stop.setToolTip("Stops the task.")
    stops = []
    stop.clicked.connect(lambda *_: stops.append(1))
    root.layout().addWidget(stop)
    stop.show()
    _press(stop)
    _wait(150)
    assert shown.calls and shown.calls[-1][0] == "Stops the task."
    _release(stop)
    assert stops == [1]


@qt
def test_bound_method_bubble_does_not_leak_its_owner():
    import gc
    from synapse.panel import bubbles
    _app()

    class Owner:
        def __init__(self):
            self.btn = QtWidgets.QPushButton("x")
            bubbles.set_bubble(self.btn, self.text)

        def text(self):
            return "owned"

    o = Owner()
    assert bubbles.bubble_text(o.btn) == "owned"
    ref = weakref.ref(o)
    del o
    gc.collect()
    assert ref() is None


@qt
def test_filter_is_removed_when_the_last_root_is_destroyed():
    from synapse.panel import bubbles
    _app()
    root = QtWidgets.QWidget()
    flt = bubbles._Filter()          # fresh: other tests' roots may still be alive
    flt.add_root(root)
    assert flt._installed
    import shiboken6
    shiboken6.delete(root)
    _app().processEvents()
    _app().processEvents()
    del root
    gc.collect()
    _app().processEvents()
    assert not flt._installed
