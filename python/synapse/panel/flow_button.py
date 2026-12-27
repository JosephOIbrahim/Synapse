"""Flow: the footer button that lays a network out, and its direction menu.

A click arranges in the remembered direction (``synapse.core.layout_direction``:
vertical unless the artist chose horizontal). The ▾ on the button, a right-click,
or the Menu / Down key opens the menu: Vertical and Horizontal set and apply the
remembered direction, Compact is a one-time tighter layout that remembers nothing.
Smooth wires, on unless the artist turns it off, is remembered too: each use of Flow
sets the network to Houdini's rounded wire style, the one Shift+S switches.

Targets: the selected nodes of the network on screen; with none selected there,
only the nodes SYNAPSE made (``network_flow.owned_nodes``). The layout itself is
``synapse.server.network_flow.apply_flow``.
"""
from __future__ import annotations

import logging
from functools import partial

from synapse.core.layout_direction import (
    DIRECTIONS, current_direction, set_direction, set_smooth_wires, smooth_wires)
from synapse.panel.designsystem import components as c, submenus, tokens as t
from synapse.server import deep_hands, network_flow

QtCore, QtGui, QtWidgets = c.QtCore, c.QtGui, c.QtWidgets
logger = logging.getLogger(__name__)

CARET = "▾"
LABEL = "Flow " + CARET
FLASH_MS = 1500
DEFAULT_NETWORK = "/stage"
WAYS = {"vertical": "top to bottom", "horizontal": "left to right"}

NO_TARGET_MESSAGE = ("Flow has nothing to arrange here. Select nodes in this network first. With "
                     "nothing selected, Flow moves only nodes SYNAPSE made since Houdini started.")


def tip_text(direction):
    return ("Lay out the selected nodes %s. With nothing selected, only nodes SYNAPSE made "
            "since Houdini started are moved. One undo step. "
            "%s on the button changes the direction and the wires." % (WAYS[direction], CARET))


def resolve_targets(selected_paths, network_path, owned_paths):
    """Selected direct children of the network, else the owned nodes."""
    network = network_path.rstrip("/")
    direct = [p for p in selected_paths if p.rpartition("/")[0] == network]
    return direct or list(owned_paths)


def current_network_path(hou_mod):
    """The network a network editor shows, else /stage."""
    if hou_mod.isUIAvailable():
        tabs = [tab for tab in hou_mod.ui.paneTabs()
                if tab.type() == hou_mod.paneTabType.NetworkEditor]
        for tab in [tab for tab in tabs if tab.isCurrentTab()] or tabs:
            return tab.pwd().path()
    return DEFAULT_NETWORK


def _errors(hou_mod):
    """What a layout can raise: ours, and hou's own errors."""
    from synapse.core.errors import SynapseError
    extra = getattr(hou_mod, "Error", None)
    return ((SynapseError, RuntimeError, ValueError, AttributeError)
            + ((extra,) if isinstance(extra, type) else ()))


def _houdini():
    try:
        import hou
    except ImportError:
        return None
    return hou


def remember_made(check, hou_mod=None):
    """Record the nodes a finished turn made (``last_turn_check``). Never raises."""
    hou_mod = hou_mod or _houdini()
    made = check.get("made") if isinstance(check, dict) else None
    if not made or hou_mod is None:
        return
    try:
        network_flow.note_made(hou_mod, made)
    except _errors(hou_mod) as exc:
        logger.debug("Flow: made nodes not recorded: %s", exc)


class FlowButton(c.Button):
    """The footer button plus a way to ask for its menu from the ▾."""

    menu_requested = QtCore.Signal()
    entered = QtCore.Signal()

    def __init__(self, parent=None, scale=t.FONT_SCALE_DEFAULT):
        super().__init__(LABEL, variant="ghost", parent=parent)
        self._scale = scale

    def _on_caret(self, x):
        fm = self.fontMetrics()
        pad = t.scaled(t.SPACE_SM, self._scale)        # where the word starts (inset_footer.set_as_word)
        return x >= pad + fm.horizontalAdvance(self.text()) - fm.horizontalAdvance(CARET) - t.SPACE_SM

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._on_caret(event.position().x()):
            self.menu_requested.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):      # right-click and the keyboard's Menu key
        self.menu_requested.emit()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key.Key_Down:
            self.menu_requested.emit()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event):
        self.entered.emit()                 # another panel may have changed the direction
        super().enterEvent(event)


class FlowController(QtCore.QObject):
    """Wires the button to the layout. ``say`` posts one line in the chat."""

    def __init__(self, button, say, hou_mod=None, scale=t.FONT_SCALE_DEFAULT):
        super().__init__(button)
        self._button, self._say, self._hou, self._scale = button, say, hou_mod, scale
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(partial(button.setText, LABEL))
        button.clicked.connect(self.click)
        button.menu_requested.connect(self.open_menu)
        button.entered.connect(self.refresh_tip)
        self.refresh_tip()

    def refresh_tip(self):
        self._button.setToolTip(tip_text(current_direction()))

    # -- menu ----------------------------------------------------------
    def build_menu(self):
        menu = c.ModelMenu(self._button, title="Flow", scale=self._scale)
        group = QtGui.QActionGroup(menu)
        now = current_direction()
        for direction in DIRECTIONS:
            action = menu.addAction("%s, %s" % (direction.title(), WAYS[direction]))
            action.setCheckable(True)
            action.setChecked(direction == now)
            action.setToolTip("Lay out this way now and from now on, in every network, "
                              "until you choose the other.")
            action.triggered.connect(partial(self.choose, direction))
            group.addAction(action)
        menu.addSeparator()
        compact = menu.addAction("Compact, this time only")
        compact.setToolTip("The same direction with less space between nodes. Nothing is remembered.")
        compact.triggered.connect(self.compact)
        menu.addSeparator()
        wires = menu.addAction("Smooth wires")
        wires.setCheckable(True)
        wires.setChecked(smooth_wires())
        wires.setToolTip("Draw every wire in this network as a smooth curve, now and each time Flow "
                         "runs. Turned off, this network goes straight and Flow leaves wires alone. "
                         "Shift+S in the network editor is the same setting.")
        wires.triggered.connect(self.wires)
        submenus.prepare_menu(menu, self._scale)
        return menu

    def open_menu(self):
        menu = self.build_menu()
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self._button.mapToGlobal(QtCore.QPoint(0, self._button.height())))

    # -- what each choice does ------------------------------------------
    def click(self, _checked=False):
        return self._arrange(current_direction())

    def choose(self, direction, _checked=False):
        if not set_direction(direction):
            self._say("Flow could not save that choice, so it still lays out %s. Nothing was moved."
                      % WAYS[current_direction()])
            return None
        self.refresh_tip()
        return self._arrange(direction, "From now on Flow lays out %s. " % WAYS[direction])

    def compact(self, _checked=False):
        return self._arrange(current_direction(), compact=True)

    def wires(self, smooth):
        """Smooth or straight wires in the network on screen, and what Flow does from now on."""
        if not set_smooth_wires(smooth):
            self._say("Flow could not save that choice, so the wires were left as they are.")
            return None
        hou = self._hou or _houdini()
        saved = ("From now on Flow draws smooth wires. " if smooth
                 else "From now on Flow leaves wires as they are. ")
        if hou is None:
            self._say(saved + "Changing them here needs Houdini.")
            return None
        try:
            return network_flow.set_wires(hou, current_network_path(hou), smooth)
        except _errors(hou) as exc:
            self._say("%sThe wires here were not changed: %s." % (saved, str(exc).rstrip(".")))
            return None

    def _arrange(self, direction, saved="", compact=False):
        hou = self._hou or _houdini()
        if hou is None:
            self._say(saved + "Flow needs Houdini to move nodes.")
            return None
        try:
            network = current_network_path(hou)
            selected = [n.path() for n in hou.selectedNodes()]
            targets = resolve_targets(selected, network, network_flow.owned_nodes(hou, network))
            # With nothing selected here, say what below was left as it is.
            below = "" if resolve_targets(selected, network, ()) else deep_hands.below_line(hou, network)
            if not targets:
                self._say(saved + NO_TARGET_MESSAGE + (" " + below if below else ""))
                return None
            result = network_flow.apply_flow(hou, network, targets, direction, compact=compact,
                                             smooth=smooth_wires())
        except _errors(hou) as exc:
            self._say("%sFlow stopped: %s. If anything changed, it is one step in Houdini's Undo history."
                      % (saved, str(exc).rstrip(".")))
            return None
        self._flash("Compact" if compact else direction.title())
        if below:
            self._say(below)
        return result

    def _flash(self, word):
        """Name the layout for a moment, only where the button has room for it:
        a longer label would make the footer row wrap."""
        room = self._button.width() - 2 * t.scaled(t.SPACE_SM, self._scale) - 2
        for text in ("Flow · %s %s" % (word, CARET), "%s %s" % (word, CARET)):
            if self._button.fontMetrics().horizontalAdvance(text) <= room:
                self._button.setText(text)
                self._timer.start(FLASH_MS)
                return
