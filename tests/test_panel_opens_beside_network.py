"""The shelf button never opens the panel on top of the Network Editor.

Red on v5.105.0: ``open_panel`` created the panel as a tab in the Network
Editor's own pane and made it current, which hid the network.
"""
import importlib.util
from pathlib import Path
import sys
import types

SHELF = Path(__file__).resolve().parents[1] / "houdini/scripts/python/synapse_shelf.py"


class Interface:
    def __init__(self, name): self._name = name
    def name(self): return self._name


class Tab:
    def __init__(self, kind, pane, interface=None):
        self.kind, self._pane, self.interface = kind, pane, interface
        self.current = False
    def type(self): return self.kind
    def pane(self): return self._pane
    def activeInterface(self): return self.interface
    def setIsCurrentTab(self):
        for tab in self._pane.tab_list:
            tab.current = False
        self.current = True
    def close(self): self._pane.tab_list.remove(self)


class Pane:
    def __init__(self, desktop, can_split=True):
        self.desktop, self.can_split = desktop, can_split
        self.tab_list, self.fraction = [], None
        desktop.pane_list.append(self)
    def tabs(self): return tuple(self.tab_list)
    def createTab(self, kind, python_panel_interface=None):
        tab = Tab(kind, self, Interface(python_panel_interface) if python_panel_interface else None)
        self.tab_list.append(tab)
        tab.setIsCurrentTab()
        return tab
    def splitHorizontally(self):
        if not self.can_split:
            raise RuntimeError("cannot split")
        new = Pane(self.desktop)
        current = next(tab for tab in self.tab_list if tab.current)
        new.tab_list.append(Tab(current.kind, new))      # Houdini's copy of the current tab
        new.tab_list[0].current = True
        return new
    def setSplitFraction(self, fraction): self.fraction = fraction


class Desktop:
    def __init__(self): self.pane_list, self.floated = [], []
    def panes(self): return tuple(self.pane_list)
    def paneTabs(self): return tuple(tab for pane in self.pane_list for tab in pane.tab_list)
    def paneTabOfType(self, kind): return next((t for t in self.paneTabs() if t.kind == kind), None)
    def createFloatingPaneTab(self, kind, size=None, python_panel_interface=None):
        self.floated.append(kind)


def _open(can_split=True):
    desktop = Desktop()
    network_pane = Pane(desktop, can_split=can_split)
    editor = Tab("NetworkEditor", network_pane)
    tree = Tab("TreeView", network_pane)
    network_pane.tab_list += [editor, tree]
    editor.current = True
    host = types.ModuleType("hou")
    host.paneTabType = types.SimpleNamespace(PythonPanel="PythonPanel", NetworkEditor="NetworkEditor")
    host.severityType = types.SimpleNamespace(Message=0, Warning=1, Error=2)
    host.findFile = lambda path: "C:/fixture/" + path
    host.pypanel = types.SimpleNamespace(interfacesInFile=lambda path: [Interface("synapse_panel")],
                                         installFile=lambda path: None, interfaces=lambda: {})
    host.ui = types.SimpleNamespace(curDesktop=lambda: desktop)
    resident = sys.modules.get("hou")
    sys.modules["hou"] = host
    try:
        spec = importlib.util.spec_from_file_location("synapse_shelf_beside_under_test", SHELF)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.modules["hou"] = resident
    module.open_panel()
    return module, desktop, network_pane, editor, tree


def test_panel_opens_in_its_own_split_and_the_network_stays_in_front():
    shelf, desktop, network_pane, editor, tree = _open()
    assert network_pane.tab_list == [editor, tree]        # nothing added to, or taken from, its pane
    assert editor.current is True                         # the network is still the tab in front
    assert len(desktop.pane_list) == 2
    new_pane = desktop.pane_list[1]
    assert [tab.kind for tab in new_pane.tab_list] == ["PythonPanel"]   # Houdini's copy is closed
    panel = new_pane.tab_list[0]
    assert panel.activeInterface().name() == "synapse_panel" and panel.current is True
    assert network_pane.fraction == shelf._PANEL_SPLIT_FRACTION
    assert desktop.floated == []


def test_second_click_surfaces_the_same_panel_and_splits_nothing():
    shelf, desktop, network_pane, editor, tree = _open()
    sys_hou = shelf.hou
    shelf.open_panel()
    assert shelf.hou is sys_hou and len(desktop.pane_list) == 2
    assert editor.current is True


def test_a_pane_that_cannot_split_still_gets_a_docked_panel_behind_the_network():
    shelf, desktop, network_pane, editor, tree = _open(can_split=False)
    assert len(desktop.pane_list) == 1
    assert [tab.kind for tab in network_pane.tab_list] == ["NetworkEditor", "TreeView", "PythonPanel"]
    assert editor.current is True          # never on top of the network
    assert desktop.floated == []


def test_a_split_whose_panel_fails_leaves_no_stray_copy(monkeypatch):
    real = Pane.createTab

    def refuse_in_new_pane(self, kind, python_panel_interface=None):
        if self is not self.desktop.pane_list[0]:
            raise RuntimeError("no panel here")
        return real(self, kind, python_panel_interface)
    monkeypatch.setattr(Pane, "createTab", refuse_in_new_pane)
    shelf, desktop, network_pane, editor, tree = _open()
    stray = desktop.pane_list[1]
    assert stray.tab_list == []                           # Houdini's copy is closed
    assert editor.current is True                         # the network stays in front
    panels = [tab for tab in desktop.paneTabs() if tab.kind == "PythonPanel"]
    assert len(panels) == 1 and panels[0].pane() is network_pane


def test_a_copy_that_will_not_close_never_makes_a_second_panel(monkeypatch):
    monkeypatch.setattr(Tab, "close", lambda self: (_ for _ in ()).throw(RuntimeError("busy")))
    shelf, desktop, network_pane, editor, tree = _open()
    panels = [tab for tab in desktop.paneTabs() if tab.kind == "PythonPanel"]
    assert len(panels) == 1 and panels[0].pane() is desktop.pane_list[1]
    assert network_pane.tab_list == [editor, tree] and editor.current is True


def test_houdinis_copy_is_closed_on_a_later_event_loop_turn(monkeypatch):
    """Closing the copied Network Editor in the same call that built the panel
    crashed Houdini 22.0.400 twice (Qt fatal OpenGL context); one event-loop
    turn later it did not. The close must be deferred, never immediate."""
    queued = []
    monkeypatch.setitem(sys.modules, "hdefereval",
                        types.SimpleNamespace(executeDeferred=queued.append))
    shelf, desktop, network_pane, editor, tree = _open()
    new_pane = desktop.pane_list[1]
    assert [tab.kind for tab in new_pane.tab_list] == ["NetworkEditor", "PythonPanel"]  # not yet
    assert network_pane.fraction is None
    assert len(queued) == 1
    queued.pop()()
    assert [tab.kind for tab in new_pane.tab_list] == ["PythonPanel"]
    assert new_pane.tab_list[0].current is True
    assert network_pane.fraction == shelf._PANEL_SPLIT_FRACTION
