"""A click on a node link shows the node. Until 5.113 it moved it under the mouse cursor."""
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from synapse.panel import dnd


class Node:
    def __init__(self, path, parent=None):
        self._path, self._parent, self.selected = path, parent, None

    def path(self):
        return self._path

    def parent(self):
        return self._parent

    def setSelected(self, on, clear_all_selected=False):
        self.selected = (on, clear_all_selected)

    def setPosition(self, _):
        raise AssertionError("a click on a link moved the artist's node")


class Editor:
    def __init__(self, on_screen):
        self.on_screen, self.did = on_screen, []

    def type(self):
        return "net"

    def isCurrentTab(self):
        return self.on_screen

    def setPwd(self, node):
        self.did.append(("pwd", node.path()))

    def homeToSelection(self):
        self.did.append("home")


@pytest.fixture
def scene(monkeypatch):
    geo = Node("/obj/geo1")
    box = Node("/obj/geo1/box1", geo)
    hidden, shown = Editor(False), Editor(True)
    hou = SimpleNamespace(node={"/obj/geo1/box1": box}.get,
                          paneTabType=SimpleNamespace(NetworkEditor="net"),
                          ui=SimpleNamespace(paneTabs=lambda: [hidden, shown]))
    monkeypatch.setitem(sys.modules, "hou", hou)
    return SimpleNamespace(hou=hou, box=box, hidden=hidden, shown=shown)


def test_link_goes_to_the_node_and_leaves_it_where_it_is(scene):
    assert dnd.show_node("/obj/geo1/box1") is True
    assert scene.shown.did == [("pwd", "/obj/geo1"), "home"]
    assert scene.hidden.did == []
    assert scene.box.selected == (True, True)


def test_a_node_that_is_gone_is_not_shown(scene):
    assert dnd.show_node("/obj/geo1/gone") is False
    assert scene.shown.did == []


def test_no_network_editor_open_changes_no_selection(scene):
    scene.hou.ui.paneTabs = lambda: []
    assert dnd.show_node("/obj/geo1/box1") is False
    assert scene.box.selected is None
