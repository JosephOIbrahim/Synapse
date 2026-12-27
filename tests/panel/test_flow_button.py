"""The Flow button: direction, its menu, what a click may move, what it says."""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from synapse.core import layout_direction  # noqa: E402
from synapse.panel import flow_button as fb  # noqa: E402
from synapse.panel.designsystem import tokens as t  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
OWNED = ["/stage/own1", "/stage/own2"]


def _hou(selected=(), network="/stage"):
    tab = SimpleNamespace(type=lambda: "ne", isCurrentTab=lambda: True,
                          pwd=lambda: SimpleNamespace(path=lambda: network))
    return SimpleNamespace(
        isUIAvailable=lambda: True, ui=SimpleNamespace(paneTabs=lambda: [tab]),
        paneTabType=SimpleNamespace(NetworkEditor="ne"),
        selectedNodes=lambda: [SimpleNamespace(path=lambda p=p: p) for p in selected])


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """rig.make(...) builds a fresh button, as a new Houdini session would."""
    monkeypatch.setenv(layout_direction.PATH_ENV, str(tmp_path / "direction.json"))
    out = SimpleNamespace(calls=[], said=[], owned=list(OWNED), fail=None, buttons=[], wires=[], smooth=[])

    def apply(hou, network, paths, direction, *, compact=False, smooth=True):
        if out.fail:
            raise out.fail
        out.calls.append((network, list(paths), direction, compact))
        out.smooth.append(smooth)
        return {"status": "updated"}

    def set_wires(hou, network, smooth):
        if out.fail:
            raise out.fail
        out.wires.append((network, smooth))
        return {"status": "updated", "network": network}
    monkeypatch.setattr(fb.network_flow, "set_wires", set_wires)
    monkeypatch.setattr(fb.network_flow, "apply_flow", apply)
    monkeypatch.setattr(fb.network_flow, "owned_nodes", lambda hou, network: list(out.owned))

    def make(width=200, **hou):
        button = fb.FlowButton()
        button.resize(width, 32)
        out.buttons.append(button)
        button.flow = fb.FlowController(button, out.said.append, hou_mod=_hou(**hou))
        return button
    out.make = make
    yield out
    for button in out.buttons:
        button.close()
        button.deleteLater()
    _APP.processEvents()


def _pick(button, start):
    menu = button.flow.build_menu()
    [action] = [a for a in menu.actions() if a.text().startswith(start)]
    action.trigger()
    menu.deleteLater()


def _checked(button):
    menu = button.flow.build_menu()
    texts = [a.text() for a in menu.actions() if a.isChecked()]
    menu.deleteLater()
    return texts


@pytest.mark.parametrize("network", ["/stage", "/obj", "/obj/geo1", "/mat"])
def test_the_first_click_is_vertical_in_every_network_and_stays_vertical(rig, network):
    button = rig.make(network=network)
    for _ in range(3):
        button.click()
    assert [(c[0], c[2], c[3]) for c in rig.calls] == [(network, "vertical", False)] * 3


def test_horizontal_is_chosen_applied_and_remembered_across_a_restart(rig):
    _pick(rig.make(), "Horizontal")
    assert rig.calls == [("/stage", OWNED, "horizontal", False)]
    later = rig.make(network="/obj/geo1")
    assert _checked(later) == ["Horizontal, left to right", "Smooth wires"]
    later.click()
    assert rig.calls[-1][2] == "horizontal" and "left to right" in later.toolTip()


def test_going_back_to_vertical(rig):
    button = rig.make()
    _pick(button, "Horizontal")
    _pick(button, "Vertical")
    button.click()
    assert [c[2] for c in rig.calls] == ["horizontal", "vertical", "vertical"]
    assert _checked(button) == ["Vertical, top to bottom", "Smooth wires"] and "top to bottom" in button.toolTip()


def test_compact_is_once_and_keeps_the_direction(rig):
    button = rig.make()
    _pick(button, "Horizontal")
    _pick(button, "Compact")
    button.click()
    assert [c[2:] for c in rig.calls] == [("horizontal", False), ("horizontal", True), ("horizontal", False)]
    assert layout_direction.current_direction() == "horizontal"


def test_a_choice_the_disk_refuses_is_said_and_moves_nothing(rig, monkeypatch):
    monkeypatch.setattr(fb, "set_direction", lambda direction: False)
    button = rig.make()
    _pick(button, "Horizontal")
    assert rig.calls == [] and "could not save" in rig.said[0] and "top to bottom" in rig.said[0]


def test_flow_draws_smooth_wires_until_told_not_to_and_remembers(rig):
    button = rig.make(network="/obj/geo1")
    button.click()
    _pick(button, "Smooth wires")                       # it was on, so this turns it off
    later = rig.make()
    assert _checked(later) == ["Vertical, top to bottom"]
    later.click()
    _pick(later, "Smooth wires")
    later.click()
    assert rig.smooth == [True, False, True]
    assert rig.wires == [("/obj/geo1", False), ("/stage", True)] and rig.said == []


def test_the_wire_choice_needs_no_nodes_and_keeps_the_direction(rig):
    rig.owned = []
    button = rig.make()
    _pick(button, "Horizontal")
    rig.said.clear()
    _pick(button, "Smooth wires")
    assert rig.wires == [("/stage", False)] and rig.said == [] and rig.calls == []
    assert layout_direction.current_direction() == "horizontal"


def test_a_wire_choice_that_fails_is_said(rig, monkeypatch):
    button = rig.make()
    rig.fail = RuntimeError("this network is locked")
    assert button.flow.wires(True) is None and "were not changed: this network is locked." in rig.said[0]
    rig.fail = None
    monkeypatch.setattr(fb, "set_smooth_wires", lambda smooth: False)
    assert button.flow.wires(False) is None and "could not save" in rig.said[1] and rig.wires == []


def test_a_selection_in_this_network_is_what_moves(rig):
    rig.make(selected=["/stage/a", "/stage/sub/b", "/obj/x"]).click()
    assert rig.calls[0][1] == ["/stage/a"]


def test_no_selection_here_means_only_synapse_nodes(rig):
    rig.make(selected=["/obj/x"]).click()
    assert rig.calls[0][1] == OWNED


def test_nothing_to_move_is_said_and_a_choice_still_counts(rig):
    rig.owned = []
    button = rig.make()
    button.click()
    assert rig.said == [fb.NO_TARGET_MESSAGE] and rig.calls == []
    _pick(button, "Horizontal")
    assert rig.said[1] == "From now on Flow lays out left to right. " + fb.NO_TARGET_MESSAGE
    assert layout_direction.current_direction() == "horizontal"


def test_a_failure_is_said_not_raised(rig):
    rig.fail = RuntimeError("this network is locked")
    button = rig.make()
    button.click()
    assert len(rig.said) == 1 and "this network is locked" in rig.said[0]
    assert button.text() == fb.LABEL


@pytest.mark.parametrize("ask", ["caret", "right", "key"])
def test_the_menu_opens_from_the_button_without_a_layout(rig, ask):
    button = rig.make()
    opened = []
    button.menu_requested.connect(lambda: opened.append(1))
    button.menu_requested.disconnect(button.flow.open_menu)
    button.show()
    fm = button.fontMetrics()
    word = t.SPACE_SM                       # the word starts here (inset_footer.set_as_word)
    caret = QtCore.QPoint(word + fm.horizontalAdvance(button.text()) - 2, 16)
    if ask == "caret":
        QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton, pos=caret)
    elif ask == "key":
        QTest.keyClick(button, QtCore.Qt.Key.Key_Down)
    else:
        from PySide6.QtGui import QContextMenuEvent
        _APP.sendEvent(button, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, caret))
    assert opened == [1] and rig.calls == []
    QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton,
                     pos=QtCore.QPoint(word + 4, 16))
    assert opened == [1] and len(rig.calls) == 1


def test_the_label_names_the_layout_then_returns_and_never_outgrows_the_button(rig):
    button = rig.make(width=300)
    button.click()
    assert button.text() == "Flow · Vertical ▾" and button.flow._timer.isActive()
    button.flow._timer.timeout.emit()
    assert button.text() == "Flow ▾"
    small = rig.make(width=60)
    small.click()
    assert small.text() == "Flow ▾"


def test_remember_made_feeds_the_record_and_never_raises(monkeypatch):
    noted = []
    monkeypatch.setattr(fb.network_flow, "note_made", lambda hou, paths: noted.append(list(paths)))
    hou = SimpleNamespace(node=None)
    fb.remember_made({"made": ["/stage/a"]}, hou)
    fb.remember_made({"made": []}, hou)
    fb.remember_made(None, hou)
    assert noted == [["/stage/a"]]

    def boom(hou, paths):
        raise RuntimeError("deleted")
    monkeypatch.setattr(fb.network_flow, "note_made", boom)
    fb.remember_made({"made": ["/stage/a"]}, hou)


def test_a_finished_turn_records_what_it_made(monkeypatch):
    from synapse.panel.synapse_panel import SynapsePanel
    seen = []
    monkeypatch.setattr(fb, "remember_made", seen.append)
    check = {"made": ["/stage/a"]}
    SynapsePanel._show_turn_end_receipt(SimpleNamespace(
        _worker=SimpleNamespace(last_turn_check=check)))
    assert seen == [check]


def test_the_panel_carries_flow_among_the_scene_verbs(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNAPSE_SIGHT_SETTINGS", str(tmp_path / "sight.json"))
    monkeypatch.delenv("SYNAPSE_SIGHT", raising=False)
    monkeypatch.delenv("SYNAPSE_RETINA_WORKER_PYTHON", raising=False)
    from synapse.panel.synapse_panel import SynapsePanel
    panel = SynapsePanel()
    try:
        assert [b.text() for b in panel._inset_footer.controls] == ["Build", "Networks", "Flow ▾", "Identify", "Sight off", "Render"]
        assert panel._flow_btn.accessibleName()
    finally:
        for timer in panel.findChildren(QtCore.QTimer):
            timer.stop()
        panel.close()
        panel.deleteLater()
        _APP.processEvents()
