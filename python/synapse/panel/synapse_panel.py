"""SYNAPSE panel — the redesigned, unified surface.

One panel, three zones (Converse / Act / Trust) framed by a Context ribbon and a
Connection footer, built on the vendored design system and *reusing the proven
runtime* (ClaudeWorker streaming + ToolExecutor + ChatDisplay + GateWidget)
rather than rewriting it. Closes the consent-gate gap the shipped legacy panel
had: GateWidget is wired in, so HumanGate proposals surface as actionable cards.

Entry point: ``createInterface()`` (Houdini Python Panel convention). The
``.pypanel`` at houdini/python_panels/ is a thin loader for this class.
"""

import functools
import logging
import threading
import time
import traceback
import weakref
from functools import partial

try:
    from PySide6 import QtWidgets, QtCore, QtGui
    from PySide6.QtCore import Qt, QTimer, Signal
    from PySide6.QtGui import QShortcut, QKeySequence
except ImportError:  # pragma: no cover - Houdini ships PySide6
    from PySide2 import QtWidgets, QtCore, QtGui
    from PySide2.QtCore import Qt, QTimer, Signal
    from PySide2.QtWidgets import QShortcut
    from PySide2.QtGui import QKeySequence

from synapse.panel.designsystem import tokens as t
from synapse.panel.designsystem import qss
from synapse.panel.designsystem import components as c
from synapse.panel.designsystem import motion
from synapse.panel.designsystem import fontload
from synapse.panel.designsystem import rhythm
from synapse.panel.gate_stamp import phantom_gate_status
from synapse.panel.box_offers import BoxOffers
from synapse.panel.inset_footer import FooterViewport, set_as_word, word_width

# L5-2: layout manifests + compositor — the region sequence is data-driven.
# Pure-stdlib modules, but guarded like the rest of the runtime imports so the
# panel always instantiates; _build_ui falls back to the v5.42.0 wiring.
try:
    from synapse.panel.manifests import ManifestError, get_manifest, DEFAULT_PROFILE
    from synapse.panel.compositor import compose
except Exception:  # pragma: no cover
    ManifestError = get_manifest = compose = None
    DEFAULT_PROFILE = "expert"

# This module had no logger. Its guarded runtime paths therefore had nowhere to
# leave a trail even if they wanted one — which is how `_wire_gate` ended up
# swallowing a consent-relay wiring failure in silence.
logger = logging.getLogger(__name__)

# Host ownership survives the shipped loader's recreation of panel modules.
# It retains running workers and reserves admission before reentrant UI setup.
from synapse.host.panel_workers import active_workers as _ACTIVE_PANEL_WORKERS


def _session_permission_views():
    """UI observers survive ordinary panel reloads without owning permission."""
    import os
    import sys
    import types
    import weakref
    name = "_synapse_panel_session_permission_views_v1"
    state = sys.modules.get(name)
    if (not isinstance(state, types.ModuleType)
            or getattr(state, "owner_pid", None) != os.getpid()
            or not isinstance(getattr(state, "views", None), weakref.WeakSet)):
        state = types.ModuleType(name)
        state.owner_pid = os.getpid()
        state.views = weakref.WeakSet()
        sys.modules[name] = state
    return state.views


_SESSION_PERMISSION_VIEWS = _session_permission_views()


def _refresh_session_permission_views():
    """Keep open panels in sync without retaining a destroyed Qt widget."""
    for panel in tuple(_SESSION_PERMISSION_VIEWS):
        try:
            panel._refresh_session_permission()
        except Exception:
            # A stale or unavailable view cannot interrupt approval/revocation.
            _SESSION_PERMISSION_VIEWS.discard(panel)


def _revoke_model_connections(connections, *_):
    for connection in tuple(connections):
        connection.revoke()


def _remove_hip_callback(callback, *_):
    """PUX-01b: drop the panel's hipFile callback when the widget dies, so a
    later scene event never reaches a deleted panel."""
    try:
        import hou
        hou.hipFile.removeEventCallback(callback)
    except Exception as exc:  # noqa: BLE001 -- already removed, or no host
        logger.debug("hipFile callback not removed: %s", exc)


def _box_deleted(panel_ref, *_):
    """Qt is deleting the widget that holds the prompt box. While that happens the call stack still
    shows who asked for it, so it is kept for the log. A panel that closes never gets the signal."""
    panel = panel_ref()
    if panel is None:
        return
    by = "thread %s\n%s" % (threading.current_thread().name, "".join(traceback.format_stack(limit=12)[:-1]))
    try:
        panel._box_lost.emit(by)
    except RuntimeError:
        pass                                    # the panel is going too


def _still_there(widget):
    """False for a widget that Qt deleted while Python kept its name."""
    try:
        widget.objectName()
    except RuntimeError:
        return False
    return True


def _release_panel_worker(worker):
    if _ACTIVE_PANEL_WORKERS.release(worker):
        worker.deleteLater()


# Proven runtime + widgets — composed, not rewritten. All optional so the panel
# always instantiates (graceful degradation is a runtime contract).
try:
    from synapse.panel.chat_display import ChatDisplay
except Exception:  # pragma: no cover
    ChatDisplay = None
try:
    from synapse.panel.gate_widget import GateWidget
except Exception:  # pragma: no cover
    GateWidget = None
try:
    from synapse.panel.claude_worker import ClaudeWorker
except Exception:  # pragma: no cover
    ClaudeWorker = None
try:
    from synapse.panel.tool_executor import ToolExecutor
except Exception:  # pragma: no cover
    ToolExecutor = None
try:
    from synapse.panel.tool_bridge import get_anthropic_tools, get_anthropic_tools_for_worker
except Exception:  # pragma: no cover
    get_anthropic_tools = None
    get_anthropic_tools_for_worker = None
# FRZ attribution: times the main-thread result-path slots. Measurement only — it
# imposes no bound and changes no control flow. Degrades to a zero-cost no-op
# context manager so an import failure can never break the panel's result path.
try:
    from synapse.panel.result_telemetry import timed_phase as _timed_phase
except Exception:  # pragma: no cover
    from contextlib import nullcontext as _nullctx

    def _timed_phase(*_a, **_k):
        return _nullctx()
try:
    # H3b — off-UI-thread single-tool dispatch for the cancel/halt controls.
    from synapse.panel.direct_tool import (
        DirectToolCall, extract_node_path, is_cooking, is_cookish_tool, own_networks, task_paths,
    )
except Exception:  # pragma: no cover
    DirectToolCall = None
    extract_node_path = None
    is_cookish_tool = is_cooking = own_networks = task_paths = None
try:
    from synapse.panel.health_infographic import HealthInfographic
    from synapse.panel import agent_health
except Exception:  # pragma: no cover
    HealthInfographic = None
    agent_health = None
try:
    from synapse.panel.face_work import FaceWork
except Exception:  # pragma: no cover
    FaceWork = None
try:
    from synapse.panel.face_review import FaceReview
except Exception:  # pragma: no cover
    FaceReview = None

_VERSION = "9.1.0"  # v9 re-layout: 2 tabs (Review folded into Work), bundled type; 9.1: honest Stop + freeze-chain heartbeat (v5.12.0)

# Context-aware quick actions (prompt macros). Network-agnostic defaults; the
# context ribbon refines them per network type at runtime.
# The state sentence's vocabulary (bc-wave BC-2). Every string the rail's one
# sentence can show: the STATUS phrases (tokens.py) plus the two turn phrases.
# _build_rail floors the sentence at the widest of these in its own font, so
# it never elides - the wordmark's rule, no px literal.
_DONE_PHRASE = "Result ready"
_STOPPING_PHRASE = "Stopping\u2026"


def _state_phrases():
    return [row[2] for row in t.STATUS.values()] + [_DONE_PHRASE, _STOPPING_PHRASE]


def _houdini_build_label():
    """'Houdini 22.0.400' from the running host, else plain 'Houdini' - the
    corpus copy names the build it grounds in, never a hard-coded major."""
    try:
        import hou
        ver = hou.applicationVersionString()
        return "Houdini %s" % ver if ver else "Houdini"
    except Exception:
        return "Houdini"


# The ASK rows (bc-wave BC-1 moved them off the retired verb rail into the
# Commands list; PNL-L3B gave them their sends). Every one states its own
# empty-scene fallback: an artist opening Commands on a scene with nothing
# selected -- the first-click case the probe walks -- must not pick a row
# that can only answer "nothing is selected".
_QUICK_ACTIONS = [
    ("Explain", "Explain the selected nodes and how they connect, or the "
                "whole scene if nothing is selected."),
    ("Fix", "Diagnose problems in the selected nodes, or in the whole scene "
            "if nothing is selected, and propose fixes."),
    ("Optimize", "Suggest performance improvements for the selected network, "
                 "or for the whole scene if nothing is selected."),
]


# -- Identify (BP11-IDSURF) default seams -------------------------------------
# Injectable so tests can drive the real handler against fake Qt leaves and
# assert thread placement (the test_rope_switcher_wires_profile / compose-offmain
# convention). Production wiring launches a daemon and marshals through
# server.main_thread.run_on_main.

#: The action tooltip while a selection exists — no model call, no tokens.
_IDENTIFY_TOOLTIP = ("Show a short bubble beside each selected node from exact "
                     "local sources — no model call, no tokens, nothing written "
                     "to the scene. Click again (or /identify off) to clear.")
#: The reason the button is disabled with nothing selected (never a dead
#: control with no reason).
_IDENTIFY_NO_SELECTION = ("Select one or more nodes in the network editor, then "
                          "Identify explains each on the canvas.")


def _identify_launch_default(fn):
    """Run the Identify worker on a daemon thread (the selection-inspection
    ``_launch`` pattern) so library lookup + composition never block the Qt
    main thread (IDENTIFY_BLUEPRINT rule 5)."""
    import threading
    threading.Thread(target=fn, name="synapse-identify", daemon=True).start()


def _identify_run_on_main_default(fn):
    """Marshal *fn* onto Houdini's main thread. The live facts read and the
    overlay draw are the only Identify steps that touch ``hou`` or Qt."""
    from synapse.server.main_thread import run_on_main
    return run_on_main(fn)


def _spatial_launch_default(fn):
    """Run the Spatial worker on a daemon thread. The tool call waits for
    Houdini's main thread, and waiting for it ON the Qt thread would be the
    deadlock the executor's off-main path exists to avoid."""
    import threading
    threading.Thread(target=fn, name="synapse-spatial", daemon=True).start()


def _identify_network_editor(network_path=None):
    """The network editor Identify draws its bubbles on; None without a UI.

    Prefers an editor on its visible tab that already shows *network_path*
    (the selected nodes' network), then any editor showing it, then the first
    network editor. hython and tests have no UI, and the caller says so."""
    try:
        import hou
    except ImportError:
        return None
    if not hou.isUIAvailable():
        return None
    editors = [tab for tab in hou.ui.paneTabs()
               if tab.type() == hou.paneTabType.NetworkEditor]
    if network_path:
        showing = [tab for tab in editors if tab.pwd().path() == network_path]
        current = [tab for tab in showing if tab.isCurrentTab()]
        if current or showing:
            return (current or showing)[0]
    return editors[0] if editors else None


class _GrowingInput(QtWidgets.QTextEdit):
    """Auto-growing chat input. Enter sends; Shift+Enter newlines."""

    submitted = Signal()
    focus_lost = Signal()      # lets the face controller honor a deferred switch
    slash = Signal()           # "/" on an empty prompt → open the command palette
    height_committed = Signal(int)   # grip drag released → persist (L5-22)

    def __init__(self, parent=None, on_height_change=None):
        super().__init__(parent)
        self._on_height_change = on_height_change
        self._height_fit_pending = False
        self.setObjectName("DsInput")
        self.setProperty("softEditorial", True)
        self.setAcceptRichText(False)
        # PNL-L3A (spec leg L3a, "a control says what happens"): the composer
        # is a control, so it tells what it does ON ITSELF. The '/' telling
        # comes back OFF the Commands tooltip and onto the prompt - a hint the
        # artist only sees after hovering a button they have to find first is
        # not a telling. One name for the palette (CRIT.md 2026-09-15 #16)
        # still holds: the word is 'commands', the same word the footer button
        # and the overflow action use, so the surface is named once.
        # History kept: bc-wave repair (CRUX 2026-09-05) - it has to read
        # WHOLE at 340, where the viewport paints a placeholder in ~182px and
        # the old 'Ask SYNAPSE…    ·    / for commands' advanced 245 and
        # wrapped behind the send margin as 'Ask SYNAPSE…  ·  / for'.
        # This copy measures 168px in every density profile (measured under
        # hython offscreen at 340x760), so it reads whole. Pinned by
        # tests/panel/test_bc_wave.py::test_composer_telling_reads_whole_at_340
        # (the no-wrap predicate is unchanged) and by audit_panel.py's
        # "⌘K folded into input" check, which requires the '/' to ride HERE.
        self.setPlaceholderText("Ask SYNAPSE · / commands")
        # L5-22: no constant first-run height (the v9 132 landed the divider
        # above centre in every tall pane — Joe re-dragged it each session).
        # The height settles exactly once, via settle_height: the artist's
        # persisted drag, or centred from the pane's real size at show.
        # __init__ holds the floor because the pane's height is unknowable
        # here. Grip-drag + auto-grow behaviour unchanged.
        self._floor, self._max_h = 64, 600
        self._user_h = self._floor
        self._height_settled = False     # flips on settle_height / drag
        self._cap = None            # pane-imposed ceiling (CTO B4); never persisted
        self._send_widget = None    # the embedded Send (attach_send)
        self._attach_widget = None
        self.setFixedHeight(self._user_h)
        self.textChanged.connect(self._autosize)
        self.textChanged.connect(self._queue_height_fit)

    chat_hidden = False         # a dock too low for the chat; the prompt says so

    def _queue_height_fit(self):
        """Fit after artist edits; internal cap adjustments never requeue."""
        if getattr(self, "_on_height_change", None) is None or getattr(self, "_height_fit_pending", False):
            return
        self._height_fit_pending = True
        def fit():
            self._height_fit_pending = False
            self._on_height_change()
        QTimer.singleShot(0, self, fit)

    def _autosize(self):
        # The draft grows the box once it reaches the controls under it.
        content = self.draft_height()
        # Preserve at least one readable line above the action band, even
        # when the taller inset footer exhausts a short dock's space.
        floor = self._readable_floor()
        h = max(floor, self._user_h, min(self._max_h, content))
        if self._cap is not None:
            h = max(floor, min(h, self._cap))
        self.setFixedHeight(h)
        owner = self.parentWidget()
        if owner is not None and owner.layout() is not None and owner.layout().indexOf(self) >= 0:
            owner.setMinimumHeight(0)
            owner.layout().invalidate()
            required = owner.layout().totalHeightForWidth(owner.width())
            if required >= 0:
                owner.setMinimumHeight(required)

    def draft_height(self):
        """The height that shows the whole draft above the controls."""
        around, inside = self.contentsMargins(), self.viewportMargins()
        above = max(18, around.top() + around.bottom() + inside.top())
        return int(self.document().size().height()) + above + inside.bottom()

    def eight_lines(self):
        """The height that shows the draft, or eight lines of a longer one."""
        spare = self.document().size().height() - 2 * self.document().documentMargin() - 8 * self.fontMetrics().lineSpacing()
        return self.draft_height() - max(0, int(spare))

    def cursor_shown(self):
        return self.viewport().rect().intersects(self.cursorRect())

    def _readable_floor(self):
        insets = self.contentsMargins()
        return max(self._floor, self.viewportMargins().bottom()
                   + insets.top() + insets.bottom() + self.fontMetrics().height()
                   + round(2 * self.document().documentMargin()))

    def cap_height(self, cap):
        """Pane-imposed ceiling (CTO B4 ruling 2026-09-05). The artist's
        ``_user_h`` is untouched and un-persisted - L6 still holds, the
        divider is never re-centred - but a composer taller than the pane
        it sits in clipped Send below the dock edge (G3 'input not clipped',
        red since 1ce31c99). ``None`` lifts the cap when the pane grows."""
        # Live-found 2026-09-05 (Joe's Houdini, chrome scale 2.25): a cap of
        # 114px left a 21px viewport under a 27px font and clipped the
        # placeholder. The cap's floor is one readable line above the Send
        # margin, whatever the scale - never the bare logical floor.
        if cap is not None:
            cap = max(self._readable_floor(), int(cap))
        if cap != self._cap:
            self._cap = cap
            self._autosize()

    def settle_height(self, h):
        """One-shot first-run height (persisted restore or centred — the
        panel decides which, this widget just clamps). No-op once settled:
        after first run the divider moves only under the artist's hand,
        never on the panel's own (L6)."""
        if self._height_settled:
            return
        self._height_settled = True
        self._user_h = max(self._floor, min(self._max_h, int(h)))
        self._autosize()

    def set_user_height(self, h):
        """Set the artist's preferred input height (driven by the resize grip)."""
        self._height_settled = True      # the artist decided — never re-centre
        previous = self._user_h
        self._user_h = max(self._floor, min(self._max_h, int(h)))
        self._autosize()
        if self._user_h != previous:
            self._queue_height_fit()

    # -- the box's bottom edge: attach, commands, the scene verbs, Send ------
    def attach_send(self, btn, accessory=None, stop=None, commands=None, verbs=None, scale=1.0):
        """Put every control on the box's own bottom edge, outside the scrolling text.
        ``verbs`` is an ``inset_footer.FooterViewport``."""
        self.setTabChangesFocus(True)
        self._send_widget, self._stop_widget = btn, stop
        self._attach_widget, self._commands_widget, self._verbs = accessory, commands, verbs
        self._bar_scale = scale
        self._rules = [QtWidgets.QFrame(self) for _ in range(2)]       # under the text, and between the rows
        for rule in self._rules:
            rule.setObjectName("DsBoxRule")
            rule.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._under_bar = QtWidgets.QWidget()       # so the scroll bar ends where the text does, not on Send
        self._under_bar.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.addScrollBarWidget(self._under_bar, Qt.AlignmentFlag.AlignBottom)
        self.offers = BoxOffers(self, scale)
        for widget in (btn, stop):              # Houdini's style makes a button without keyboard focus
            if widget is not None and widget.focusPolicy() == Qt.FocusPolicy.NoFocus:
                widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        for widget in (btn, accessory, commands, verbs):
            if widget is not None:
                widget.setParent(self)
                widget.show()
        if stop is not None:
            stop.setParent(self)
        for widget in (stop, verbs):
            if widget is not None:
                widget.installEventFilter(self)
        if verbs is not None:
            verbs.grid.changed.connect(self._place_send)
        self.textChanged.connect(self._weigh_send)
        self._weigh_send()
        self._place_send()

    def showEvent(self, event):
        super().showEvent(event)
        if self._send_widget is not None:       # Qt sorts the order anew when a box finds its window
            self.order_tabs()

    def least_width(self):
        """Attach and Send side by side, and one word of the verbs whole."""
        pad = t.scaled(t.SPACE_SM, self._bar_scale)
        left = max(3, self._text_left() - pad)
        row = self._attach_width() + pad + max(w.sizeHint().width() for w in (self._send_widget, self._stop_widget))
        return 2 * left + max(row, self._verbs.least_width())

    def _attach_width(self):
        attach = self._attach_widget
        words = attach.fontMetrics().horizontalAdvance(attach.text()) + t.SPACE_SM if attach.text() else 0
        return attach.iconSize().width() + 2 * t.scaled(t.SPACE_SM, self._bar_scale) + words

    def order_tabs(self):
        """Tab goes from the text to what stands under it, left to right, and Send is last."""
        stops = [self, *self.offers.buttons, self._attach_widget, self._commands_widget,
                 *(self._verbs.controls if self._verbs is not None else ()), self._send_widget,
                 self._stop_widget]
        stops = [stop for stop in stops if stop is not None]
        for first, second in zip(stops, stops[1:]):
            QtWidgets.QWidget.setTabOrder(first, second)

    def _weigh_send(self):
        """Coral marks the next step. With nothing typed Send isn't it."""
        self.draft = self.toPlainText()     # outlives the box itself (_bring_box_back)
        send, ready = self._send_widget, not self.document().isEmpty()
        if send.property("ready") != ready:
            send.setProperty("ready", ready)
            c.repolish(send)
        self._place_offers()

    def _place_send(self):
        send = self._send_widget
        if send is None or getattr(self, "_placing", False):
            return
        self._placing = True            # moving the verbs reports a layout change, which asks for this
        try:
            self._place_bar(send)
        finally:
            self._placing = False

    def _place_bar(self, send):
        s = partial(t.scaled, scale=self._bar_scale)
        attach, commands, verbs, stop = (self._attach_widget, self._commands_widget,
                                         self._verbs, self._stop_widget)
        edge = 3                                        # the box's own border
        pad = s(t.SPACE_SM)                             # a cell's margin around its word
        text = self._text_left()                        # where the typed text starts
        left, wide = max(edge, text - pad), self.width()
        right = wide - left
        working = stop is not None and not stop.isHidden()
        slot = max(w.sizeHint().width() for w in (send, stop) if w is not None)
        cells = []
        if attach is not None:
            count = attach.property("pending_count")
            attach.setText(str(count) if count else "")
            cells.append((attach, self._attach_width()))
        if commands is not None:
            cells.append((commands, word_width(commands, self._bar_scale)))
        used = lambda: left + sum(w for _, w in cells) + pad + slot
        if commands is not None and used() > right:     # "/" and the lightning menu still open them
            cells.pop()
            commands.hide()
        elif commands is not None:
            commands.show()
        has_verbs = verbs is not None and not verbs.isHidden()
        inline = has_verbs and used() + pad + sum(verbs.grid.widths()) <= right
        bar = s(t.BOX_BAR if inline else t.BOX_BAR_SMALL)
        below = 0
        if has_verbs and not inline:
            below = verbs.fitted_height(right - left) + s(t.SPACE_XS) + s(t.SPACE_SM)
        band = edge + below + bar + 1
        # Qt already excludes the styled field's bottom inset, so only the rest is reserved.
        margin = max(0, band - self.contentsMargins().bottom())
        if self.viewportMargins().bottom() != margin:
            self.setViewportMargins(0, 0, 0, margin)
            self._under_bar.setFixedHeight(margin)
            self._autosize()
        top = self.height() - edge - below - bar
        x = left
        for widget, width in cells:
            widget.setGeometry(x, top, width, bar)
            x += width
        over, between = self._rules
        over.setVisible(inline or not has_verbs)
        over.setGeometry(edge, top - 1, wide - 2 * edge, 1)
        if inline:                      # the mark between what fills the box and what acts on the scene
            tall = s(t.SPACE_MD)
            between.setGeometry(x + pad // 2, top + (bar - tall) // 2, 1, tall)
            verbs.arrange(x + pad, top, sum(verbs.grid.widths()), bar, True)
        elif has_verbs:
            between.setGeometry(edge, top + bar, wide - 2 * edge, 1)
            verbs.arrange(left, top + bar + s(t.SPACE_XS), right - left,
                          below - s(t.SPACE_XS) - s(t.SPACE_SM), False)
        between.setVisible(has_verbs)
        high = s(t.FOOTER_LINE_HEIGHT)
        for widget in (send, stop):
            if widget is not None:
                widget.setGeometry(right - slot, top + (bar - high) // 2, slot, high)
        send.setVisible(not working)
        self._place_offers()

    def _text_left(self):
        return round(self.contentsMargins().left() + self.document().documentMargin())

    def _place_offers(self):
        offers = getattr(self, "offers", None)
        if offers is None:
            return
        view, left = self.viewport().geometry(), self._text_left()
        line = self.fontMetrics().height() + round(2 * self.document().documentMargin())
        top = view.top() + line
        working = self._stop_widget is not None and not self._stop_widget.isHidden()
        offers.held = working or not self.document().isEmpty()      # then Stop or Send is the coral one
        offers.place(left, top, self.width() - 2 * left,
                     view.bottom() + 1 - t.scaled(t.SPACE_SM, self._bar_scale))

    def eventFilter(self, watched, event):
        if watched in (getattr(self, "_stop_widget", None), getattr(self, "_verbs", None)) and event.type() in (
                QtCore.QEvent.Type.ShowToParent, QtCore.QEvent.Type.HideToParent,
                QtCore.QEvent.Type.StyleChange, QtCore.QEvent.Type.FontChange):
            self._place_send()
            if watched is self._stop_widget:    # a low dock hides the verbs itself, while it fits the box
                self._queue_height_fit()
        return super().eventFilter(watched, event)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_send()
        self._fit_placeholder()

    _notice = ""                # said once in the empty box, until something is typed
    connected = True            # a model can answer
    _missing = "model"

    def say(self, notice):
        if notice != self._notice:
            self._notice = notice
            self._fit_placeholder()

    #: What an empty box says while the model can't answer, by what is missing. The longest that fits.
    _MISSING = {
        "model": ("To chat, choose a model at the top. Type / for commands.",
                  "Choose a model above, or / for commands", "Choose a model, or type /", "Choose a model above"),
        "key": ("To chat, add a key: click the model's name at the top. Type / for commands.",
                "This model needs a key. Type / for commands.", "Add its key, or type /", "No key yet"),
        "setup": ("This model isn't set up. Click its name at the top. Type / for commands.",
                  "This model isn't set up. Type / for commands.", "Model isn't set up, type /", "Model isn't set up"),
        "local": ("Local only is on. To chat, choose a local model at the top. Type / for commands.",
                  "Local only is on: choose a local model", "Choose a local model, or type /", "Choose a local model"),
    }

    def set_connected(self, connected, missing="model"):
        """``missing``: a key of ``_MISSING``, while the model can't answer."""
        if (connected, missing) != (self.connected, self._missing):
            self.connected, self._missing = connected, missing
            self._fit_placeholder()

    def _fit_placeholder(self):
        """The empty box says what to do in it, in as many words as it has room for."""
        available = max(0, self.viewport().width() - 2 * self.document().documentMargin() - 2)
        metrics = QtGui.QFontMetrics(self.font())
        candidates = ("Ask SYNAPSE, or / for commands", "Ask SYNAPSE · / commands", "Ask SYNAPSE · /", "Ask · /", "/")
        if not self.connected:
            candidates = self._MISSING[self._missing] + candidates
        if self.chat_hidden:
            candidates = ("Chat is hidden: make the panel taller", "Chat is hidden") + candidates
        if self._notice:
            candidates = (self._notice,) + candidates
        self.setPlaceholderText(next((text for text in candidates
                                     if metrics.horizontalAdvance(text) <= available), "/"))

    def _inside(self):
        """The control on the box that has the keyboard, or None."""
        focused = QtWidgets.QApplication.focusWidget()
        return focused if focused is not None and focused is not self and self.isAncestorOf(focused) else None

    def keyPressEvent(self, e):
        inside = self._inside()
        if inside is not None:                  # a key the control left: Enter presses it, nothing is typed
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and isinstance(inside, QtWidgets.QAbstractButton):
                inside.click()
            else:
                e.ignore()
            return
        # "/" on an empty prompt opens the command palette (⌘K folded into the
        # input — no separate bar button). Ctrl+K still works as the shortcut.
        if e.text() == "/" and not self.toPlainText():
            self.slash.emit()
            return
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(e)

    def focusNextPrevChild(self, forward):
        """Tab and Shift+Tab leave the prompt. A tab that is pasted stays a tab."""
        if self._inside() is not None:          # a control on the box, which types nothing
            return self.parentWidget().focusNextPrevChild(forward)
        return super().focusNextPrevChild(forward)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.focus_lost.emit()


class _InputResizeGrip(QtWidgets.QWidget):
    """The box's top edge, over its whole width; dragging up gives the draft more room."""

    def __init__(self, target, parent=None, scale=1.0):
        super().__init__(parent)
        self._target = target
        self._scale = scale
        self.setObjectName("DsGrip")
        c.apply_font_role(self, "body", scale)
        self.setFixedHeight(max(t.SPACE_12, t.scaled(t.SPACE_SM, scale)))
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Resize prompt area")
        self.setAccessibleDescription("Drag up for more writing space, or down for less. When focused, use the Up and Down arrow keys.")
        self.setToolTip("Drag up for more writing space · drag down for less\nKeyboard: focus here, then use Up / Down")
        self._hovered = False
        self._drag_y = None
        self._start_h = 0
        self._start_user_h = 0
        self._drag_moved = False
        self._mark = QtWidgets.QFrame(target)
        self._mark.setObjectName("DsBoxMark")
        self._mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        target.installEventFilter(self)

    def _gy(self, event):
        try:
            return event.globalPosition().y()   # PySide6
        except Exception:
            return event.globalY()               # PySide2

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self._drag_y = self._gy(event)
        # A saved tall preference may currently be capped by the dock. Start
        # at the visible edge so the first pixel of dragging never jumps.
        self._start_h = self._target.height()
        self._start_user_h = self._target._user_h
        self._drag_moved = False
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_y is not None:
            delta = self._drag_y - self._gy(event)   # drag up → taller
            if delta or self._drag_moved:
                self._drag_moved = True
                self._target.set_user_height(self._start_h + delta if delta else self._start_user_h)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._drag_y is None:
            event.ignore()
            return
        if self._target._user_h != self._start_user_h:
            # L5-22: persist the artist's answer on release only — one
            # settings write per drag, never one per mouse-move.
            self._target.height_committed.emit(self._target._user_h)
        self._drag_y = None
        self.update()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = t.scaled(t.SPACE_MD, self._scale)
            if event.key() == Qt.Key.Key_Down:
                step = -step
            previous = self._target._user_h
            self._target.set_user_height(self._target.height() + step)
            if self._target._user_h != previous:
                self._target.height_committed.emit(self._target._user_h)
            event.accept()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def focusInEvent(self, event):
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.update()
        super().focusOutEvent(event)

    def eventFilter(self, watched, event):
        if watched is self._target and event.type() == QtCore.QEvent.Type.Resize:
            self._place_mark()
        return super().eventFilter(watched, event)

    def update(self):
        super().update()
        self._place_mark()

    def _place_mark(self):
        """The short bar lies on the box's own border, so nothing stands loose above it."""
        lit = self._hovered or self.hasFocus() or self._drag_y is not None
        wide = t.scaled(t.SPACE_48 if lit else t.SPACE_32, self._scale)
        self._mark.setGeometry((self._target.width() - wide) // 2, 0, wide, 3)
        if self._mark.property("lit") != lit:
            self._mark.setProperty("lit", lit)
            c.repolish(self._mark)


def _attachment_icon(px=18, color=None):
    """A compact monoline paperclip, matching the preview's general attachment action."""
    pm = QtGui.QPixmap(px * 2, px * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(QtGui.QColor(0, 0, 0, 0))
    painter = QtGui.QPainter(pm)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.scale(px / 24.0, px / 24.0)
    pen = QtGui.QPen(QtGui.QColor(color or t.TEXT_SECONDARY), 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    path = QtGui.QPainterPath(QtCore.QPointF(8, 12))
    path.lineTo(13, 7)
    path.cubicTo(16, 4, 20, 8, 17, 11)
    path.lineTo(10, 18)
    path.cubicTo(6, 22, 0, 16, 4, 12)
    path.lineTo(13, 3)
    painter.drawPath(path)
    painter.end()
    return QtGui.QIcon(pm)


def _image_icon(px=18, color=None):
    """A small photo/image glyph (frame · sun · mountain) for the attach button.

    A *drawn* icon, not an emoji: the bundled Space Mono has no pictographs, so
    a paperclip/📷 codepoint renders as a tofu box (unreadable). This matches the
    panel's QPainter drawing idiom and reads as 'add an image' at 18px."""
    color = color or t.TEXT_SECONDARY
    dpr = 2                                        # supersample → crisp when small
    pm = QtGui.QPixmap(px * dpr, px * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(QtGui.QColor(0, 0, 0, 0))              # transparent
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    col = QtGui.QColor(color)
    m = 1.6
    frame = QtCore.QRectF(m, m, px - 2 * m, px - 2 * m)
    pen = QtGui.QPen(col, 1.4)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(QtGui.QColor(0, 0, 0, 0))
    p.drawRoundedRect(frame, 2.4, 2.4)             # picture frame
    clip = QtGui.QPainterPath()                    # keep sun + mountain inside it
    clip.addRoundedRect(frame, 2.4, 2.4)
    p.setClipPath(clip)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(col)
    sr = px * 0.11                                 # sun
    p.drawEllipse(QtCore.QPointF(frame.left() + frame.width() * 0.33,
                                 frame.top() + frame.height() * 0.30), sr, sr)
    base = frame.bottom()                          # mountain rising from the base
    p.drawPolygon(QtGui.QPolygonF([
        QtCore.QPointF(frame.left(), base),
        QtCore.QPointF(frame.left() + frame.width() * 0.40, frame.center().y()),
        QtCore.QPointF(frame.left() + frame.width() * 0.60, frame.top() + frame.height() * 0.66),
        QtCore.QPointF(frame.right(), base),
    ]))
    p.end()
    return QtGui.QIcon(pm)


def _tools_icon(px=18):
    """Draw a clean lightning bolt without a symbol-font dependency."""
    icon = QtGui.QIcon()
    for mode, color in ((QtGui.QIcon.Normal, t.TEXT_PRIMARY),
                        (QtGui.QIcon.Active, t.TEXT_ACCENT),
                        (QtGui.QIcon.Disabled, t.TEXT_DISABLED)):
        pm = QtGui.QPixmap(px * 2, px * 2)
        pm.setDevicePixelRatio(2)
        pm.fill(QtGui.QColor(0, 0, 0, 0))
        painter = QtGui.QPainter(pm)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(color))
        points = [QtCore.QPointF(px * x, px * y) for x, y in (
            (0.60, 0.05), (0.18, 0.56), (0.45, 0.56),
            (0.33, 0.95), (0.83, 0.39), (0.57, 0.39),
        )]
        painter.drawPolygon(QtGui.QPolygonF(points))
        painter.end()
        icon.addPixmap(pm, mode)
    return icon


def _changes_scene(name, keywords):
    """True when a dispatched tool counts as a scene change for the receipt.

    The name has to carry one of the panel's mutator keywords, and the tool
    registry must not mark it read-only: synapse_assess_render_ready,
    synapse_render_farm_status and synapse_render_processes carry "render"
    and only read. The registry also marks cops_analyze_render read-only,
    but it force-cooks and is refused in standard mode."""
    low = str(name or "").lower()
    if not any(k in low for k in keywords):
        return False
    try:
        from synapse.panel.decision_log import classify_tool
        return classify_tool(str(name)) != "read_only"
    except ImportError:  # the keyword answer stands
        return True


def _location_at_rest(checked, last_task, detail):
    """The location chip between tasks: (text, tooltip detail).

    A location is verified by a connection check, which is fresh for three
    minutes (ConnectionFacts.fresh); every task checks again before it sends,
    so permission never rests on this label. Between tasks the chip shows what
    the last check of the selected model found, and says when it ran, instead
    of falling back to "Unverified" three minutes later (Joe, 2026-12-06).
    Never checked this session reads "Not checked".
    """
    import time as _time
    spec = getattr(checked, "spec", None)
    known = None
    for facts in (checked, last_task):
        if (facts is not None and getattr(facts, "spec", None) == spec
                and getattr(facts, "checked_at", 0) and (
                    known is None or facts.checked_at > known.checked_at)):
            known = facts
    if known is None:
        return "Not checked", detail + "\nNot checked yet. Connect models, or the next task, checks it."
    if known.fresh():
        return known.location, detail
    text = known.location_at(known.checked_at)
    stamp = _time.strftime("%H:%M", _time.localtime(known.checked_at))
    return text, (detail + "\nShown as of the check at %s; every task checks again before it sends." % stamp)


class SynapsePanel(QtWidgets.QWidget):
    """The redesigned SYNAPSE panel."""

    # W2-S5: off-main context marshal-back. gather_context_off_main invokes its
    # on_ready callback on a daemon thread; emitting this signal there hands the
    # dict to _apply_context on the Qt/main thread (queued, AutoConnection), so
    # no hou read and no Qt widget touch ever happens off its owning thread.
    _context_ready = Signal(dict)
    _offers_ready = Signal(object)      # welcome_offer.Facts, from the thread that read them
    _render_check_done = Signal(object)
    _box_lost = Signal(str)             # who deleted the prompt box; queued, since it may come from any thread

    def focusNextPrevChild(self, forward):
        """Tab and Shift+Tab for everything in the panel. Qt hands them up from parent to parent, and
        Houdini's main window at the top answers no, so without this the focus never moves there."""
        from synapse.panel.inset_footer import next_stop
        start = self.focusWidget() or self
        if not (self.isVisible() and start.isVisible() and start.isEnabled()):
            return False                    # hidden or switched off, not a key: Space must not press the next button
        target = next_stop(self, start, forward)
        if target is None:
            return False
        target.setFocus(Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason)
        return True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(t.PANEL_MIN_WIDTH)
        # Load the bundled families BEFORE the stylesheet references them; a
        # missing family raises the build-mismatch flag (logged) and falls back.
        self._font_status = fontload.load_application_fonts()
        self._font_build_mismatch = self._font_status.get("build_mismatch", False)
        # R99 ORDERING: the injector must run BEFORE anything reads the gate.
        # scout selects h{major}_symbol_table.json from EXPECTED_HOUDINI_VERSION,
        # and the injector that sets it lives in SynapseDaemon.start(). The panel
        # constructs first, so without this the gate below reads the H21 table
        # against a running 22.0.368 and reports STALE - which is exactly what
        # the panel footer showed after the fix landed. The fix was correct and
        # wired too late; the panel's own status light diagnosed it.
        # Idempotent by design: it will not overwrite a value already set.
        try:
            from synapse.host.version_injector import inject_houdini_version
            inject_houdini_version()
        except Exception:
            pass  # no host / no scout -> gate reports unknowable, never blocks boot

        # M3-A: one-time check -- the symbol table cannot change mid-session
        self._gate_stale_reason = phantom_gate_status()
        # Track Houdini's default text size: derive the base scale from the live
        # host UI font so SYNAPSE body is AT LEAST the host body on any display/DPI
        # (>= host, never smaller — a 1.25x readability floor). Headless → token default.
        # CHROME vs CONTENT (first principles): chrome — the header, labels,
        # pills, buttons, palette — is recognised, not read, so it is FROZEN at
        # the host UI size and never moves when the artist changes reading size.
        # Content — the dialogue + the prompt — is read and written, so it (and
        # only it) is what the Aa button scales. Both start at the host UI size.
        self._chrome_scale = self._host_font_scale()
        self._font_scale = self._chrome_scale      # content scale (Aa-driven)
        self.setStyleSheet(qss.stylesheet(self._chrome_scale))  # rhythm-exempt: installs the sole designsystem sheet at the root; no local style
        # D3 (READABILITY.md 2026-09-15): the placeholder is the first thing read
        # in an empty panel and was the one text colour no token owned -- Qt's
        # QPalette::PlaceholderText default (the text colour at half alpha)
        # composited to 3.43:1 on FIELD_INSET, under AA, and unreachable from
        # tokens.py. Set at the root so it propagates down the parent chain to
        # every DsInput / DsField, dialogs included. Value: t.TEXT_PLACEHOLDER.
        c.apply_placeholder_palette(self)

        # Session survival (R.2): restore this scene's prior conversation from
        # the process- and reopen-durable store so a reopen continues the SAME
        # session instead of a blank one (the g5 "no chat history" fail).
        # Best-effort; a missing/corrupt store degrades to an empty conversation.
        self._conversation_path = None
        try:
            from synapse.server import session_store as _session_store
            # PUX-01: pin the file this conversation came from. Every later
            # save writes back here, so a scene change can never route this
            # chat into another scene's store.
            self._conversation_path = _session_store.conversation_path()
            self._messages, _sess_scope = _session_store.load_conversation_scoped()
            # 9/30: a stored history can predate the tool-result cap; bound it before the first request.
            from synapse.core.tool_results import cap_history as _cap_history
            self._messages = _cap_history(self._messages)
            # W7-SESSCOPE: work from an earlier Houdini boot is parked, never
            # destroyed - a fresh boot starts clean, /restore-session undoes.
            self._parked_previous = (_sess_scope == "previous_parked")
            if _sess_scope == "unreadable":
                QTimer.singleShot(0, lambda: self._chat.append_system_message(_session_store.CHAT_NOT_READ))
            elif self._parked_previous:
                QTimer.singleShot(0, self._announce_parked)
            elif self._messages:
                # A new tab in the same Houdini session opens with an empty
                # chat view and the stored turns already in the model's
                # context. Without a line saying so, the next answer reads as
                # if the model made the earlier work up (live, 2026-12-05).
                QTimer.singleShot(0, self._announce_reattached)
        except Exception:
            self._messages = []          # Anthropic-format conversation
            self._parked_previous = False
        self._stream_buf = []        # accumulates streamed tokens
        # P2: what the agent actually DID this turn, in order. The result
        # surface has always been able to render credit/flags/paths; before
        # this it had no producer, so five of its eight setters had ZERO
        # product callers (P1 census, 2026-07-27) and it rendered a result it
        # never populated. This is the missing half.
        self._turn_tools = []        # [(name, verb, detail), ...] per turn
        self._worker = None
        from synapse.panel.connections import SessionKeys
        # Panel lifetime only; never settings/history. Turning Local only on
        # drops every entry for a service off this machine.
        self._session_keys = SessionKeys()
        self.destroyed.connect(self._session_keys.clear)
        self._connection_facts = {}
        self._task_connection = None
        self._permission_connections = []
        # The container outlives the QObject without a callback into deleted Qt.
        self.destroyed.connect(partial(_revoke_model_connections, self._permission_connections))
        self._last_tool = None       # C8: name of the in-flight tool, for an honest Stop
        # H3b: the NODE the in-flight tool is working on. The tool-status detail
        # already carried it and was discarded during "running"; a cook-cancel
        # needs a target, and this is the only place the panel ever sees one.
        self._last_tool_node = None
        # tool_name -> its live DirectToolCall. Keyed, not a single slot:
        # server/handlers.py excludes emergency_halt from the C5 mutation
        # lock because "a mutating-classified stop or halt would queue
        # behind the very operation it exists to interrupt -- which is the
        # difference between a kill switch and a decoration." A single slot
        # re-imposes that serialization at the UI layer. Each entry is also
        # Qt-parented to the panel, so this register is bookkeeping, not the
        # thing keeping the thread alive.
        self._direct_calls = {}
        self._tool_executor = ToolExecutor(parent=self) if ToolExecutor else None
        self._pending_context = []  # paths dropped in; prepended to the next send
        # (_font_scale was set above from the host font)

        # tab controller (v9 re-layout) — two tabs, NO auto-switch (the
        # same-pane law). Tabs move only on a user pill click; agent state
        # drives the Work face's internal cook/done sub-state and the rail
        # mark, never the visible tab.
        self._current_face = "direct"
        self._work_substate = "cook"
        self._was_busy = False
        self._provider_id = "claude"   # active chat engine (provider switch)
        self._boot_note = None         # surfaced in chat once the UI exists
        # Per-provider picked model (the model switcher) — each engine remembers
        # its own selection; defaults come from the registry.
        try:
            from synapse.panel.providers import registry as _reg
            self._model_by_provider = dict(_reg.PROVIDER_DEFAULT_MODEL)
        except Exception:
            _reg = None
            self._model_by_provider = {}
        # Persisted picks (<repo>/.synapse/panel_settings.json) — a corrupt or
        # missing file yields defaults, never blocks boot. A stale engine id is
        # SURFACED (never a silent Claude switch).
        try:
            from synapse.panel import settings as _pset
            st = _pset.load_settings()
            pid = st.get("provider_id") or "claude"
            known = set(_reg.PROVIDER_IDS) if _reg is not None else {"claude"}
            if pid in known:
                self._provider_id = pid
            elif pid != "claude":
                self._provider_id = pid
                self._boot_note = (
                    "Saved engine %r is unavailable. Choose Connect models." % pid)
            self._model_by_provider = _pset.merged_model_picks(
                st, self._model_by_provider)
            # L5-4: restore the saved profile tab — _build_ui composes this
            # profile's manifest; the mode bar marks its pill active.
            self._profile_state = _pset.SwitcherState()
            self._layout_profile = self._profile_state.profile
        except Exception:
            pass

        # L5-4: build-once cache for the region builders. A live recompose
        # (profile tab switch) re-sequences these same widgets rather than
        # rebuilding them, so chat history and an in-flight turn survive.
        self._region_cache = {}
        self._recompose_hidden = set()
        self.setAcceptDrops(True)
        self._box_lost.connect(self._bring_box_back, Qt.ConnectionType.QueuedConnection)
        self._build_ui()
        if self._boot_note:
            try:
                self._chat.append_system_message(self._boot_note)
            except Exception:
                pass
        self._wire_gate()
        self._notification_controller = None
        self._notifications_dialog = None
        try:
            from synapse.panel.notifications import NotificationController
            self._notification_controller = NotificationController(self)
            self._notification_controller.changed.connect(self._refresh_events)
            self._refresh_events(self._notification_controller.journal.snapshot())
        except Exception:
            logger.warning("Local Events could not be started", exc_info=True)
            self._updates_tip = "Local updates could not be started in this host."
        self._palette_shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        self._palette_shortcut.activated.connect(self._open_palette)
        # platform-correct ⌘K / Ctrl+K rail hint, derived from the ACTUAL bound
        # key sequence so it can never lie about the binding.
        try:
            self._palette_hint.setText(
                self._palette_shortcut.key().toString(QKeySequence.NativeText) or "Ctrl+K")
        except Exception:
            pass
        # Live context ribbon + connection. W2-S5: the three hou reads run OFF
        # the Qt/main thread via gather_context_off_main; _context_ready marshals
        # the result back to _apply_context here. Cadence (2s) is unchanged.
        self._context_ready.connect(self._apply_context)
        self._offers_ready.connect(self._apply_offers)
        self._ctx_timer = QTimer(self)
        self._ctx_timer.setInterval(2000)
        self._ctx_timer.timeout.connect(self._update_context)
        self._ctx_timer.start()
        self._update_context()
        # Recursive-observability surface (RSI Line O): a slower poll that
        # records + persists the advisor's recommendations and runs the
        # meta-recursion analyzer, then paints the infographic.
        self._health_timer = QTimer(self)
        self._health_timer.setInterval(4000)
        self._health_timer.timeout.connect(self._update_health)
        self._health_timer.start()
        self._update_health()
        # Selection-change callback (V0-guarded) → instant context updates; the
        # 2s timer above remains the proven fallback.
        self._register_selection_cb()
        # PUX-01b: the conversation follows File > Open / New / Save As.
        self._register_hip_cb()
        QTimer.singleShot(0, self._ask_about_copied_decisions)      # the scene was open before the panel
        # Freeze-safety forensic trail: keep the telemetry flush running so a
        # sustained-freeze dump is durable even when no server was started.
        # Idempotent; guarded so a packaging gap can never break construction.
        try:
            from synapse.core.logfile import ensure_file_logging
            from synapse.server.telemetry_dump import start_periodic_flush
            ensure_file_logging()
            start_periodic_flush()
        except ImportError:
            pass
        # R.2 — the 1s main-thread freeze beat is now owned by a PROCESS-
        # LIFETIME source (server/runtime_beat.py), NOT this widget. Its
        # parentless QTimer survives panel close, so closing the panel no longer
        # kills the runtime heartbeat and the Watchdog never false-freezes a
        # healthy runtime the artist merely closed (the g5 lifecycle fail).
        # ensure_beat_started is idempotent: reopen re-marks attachment without
        # arming a second timer. Best-effort — a packaging gap must never break
        # panel construction.
        try:
            from synapse.server.runtime_beat import ensure_beat_started
            ensure_beat_started()
        except Exception:
            pass
        # Press and hold on any button shows what it does (hover does too).
        from synapse.panel import bubbles
        bubbles.install(self)

    # ---------------------------------------------------------------- UI
    def _section(self):
        """An opaque section container. Opaque surfaces are what stop Houdini's
        compositor from ghosting (the old global transparent rule was the bug)."""
        w = QtWidgets.QWidget()
        w.setObjectName("DsSection")
        w.setProperty("rhythm_role", "group")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        return w

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        # band: the regions are chrome bands that own their own hairlines
        # (the #DsHeader rule), so the root stack pays no gap and no inset
        # (RULING-3; the B4 composer cap holds).
        self.setProperty("rhythm_role", "band")

        # Persistent rail (Mile 1) → context ribbon → switcher → the two faces.
        # v9: the ENGINE pill bar left the chrome — the rail author token is the
        # engine+model click target now (its menu machinery is reused). The
        # rail's bottom rule is the #DsHeader HAIR border (no divider widget).
        #
        # L5-2: the sequence is manifest-driven — the profile manifest names
        # the regions in order and the compositor maps each onto the same
        # _build_* calls below. "expert" is the v5.42.0 wiring exactly; an
        # invalid manifest falls back to that wiring hard-coded (the panel
        # always builds).
        #
        # J4 (Joe's five, 2026-09-05): the profile switch left the UI. The
        # persisted pick stays on disk for the day the profiles return with a
        # real difference; the composed panel is expert. __init__'s
        # SwitcherState read stands as is - this line overrides it, and
        # nothing an artist can reach composes any other manifest.
        profile = DEFAULT_PROFILE
        self._layout_profile = DEFAULT_PROFILE
        built = False
        if compose is not None:
            try:
                compose(self, root, get_manifest(profile))
                built = True
                self._regate_stop()
            except ManifestError:
                logger.exception(
                    "layout manifest %r invalid — using the v5.42.0 wiring",
                    profile,
                )
        if not built:
            root.addWidget(self._build_rail())          # identity + state
            root.addWidget(self._build_context_ribbon())   # context + CHAT / TOKEN
            root.addWidget(self._build_faces(), 1)      # dominant — the stacked faces
        self._set_face("direct")                    # rest on the CHAT surface

    # ------------------------------------------------- profile switcher (L5-4)
    # J4 (Joe's five, 2026-09-05): the profile choice has no artist-reachable
    # surface - no tab strip (BC-5 folded it), no overflow submenu (J4 retired
    # it). _select_profile / _mark_profile_pill / _recompose stay as machinery
    # (tests/test_rope_switcher_wires_profile.py drives them) so the profiles
    # can return the day they carry a real difference.
    def _select_profile(self, profile):
        """Select a profile: persist through settings, then recompose LIVE.

        ``SwitcherState`` (Qt-free, tested headless) owns selection → settings
        write → restore; this method owns the Qt half. A failed save still
        switches the session — and says so in chat, never silently. No
        artist-reachable control calls this since J4.
        """
        if profile == getattr(self, "_layout_profile", DEFAULT_PROFILE):
            return
        state = getattr(self, "_profile_state", None)
        if state is not None:
            state.select(profile)
            if not state.persist_ok:
                try:
                    self._chat.append_system_message(
                        "Profile switched to %s for this session — the pick "
                        "could not be saved." % profile)
                except Exception:
                    pass
        self._layout_profile = profile
        self._mark_profile_pill(profile)
        self._recompose(profile)

    def _mark_profile_pill(self, profile):
        """Check the selected profile control, if any. The composed panel
        builds none since J4 (``_profile_pills`` is never set, so this is a
        no-op); the name and the getattr default are kept for the switcher
        test, whose stub defines its own ``_profile_pills``."""
        for pid, act in getattr(self, "_profile_pills", {}).items():
            try:
                act.setChecked(pid == profile)
            except Exception:
                pass

    def _recompose(self, profile):
        """Re-run the compositor for ``profile`` on the LIVE panel.

        Recompose, never reconstruct: the root layout is stripped WITHOUT
        deleting anything — the region widgets stay children of the panel
        (same parent, so no reparent, no hide, no state loss) and the region
        builders are build-once (``_region_cache``), so ``compose()``
        re-sequences the SAME widgets. Chat history, an in-flight worker
        turn, and every face's state ride across untouched. A region the new
        manifest drops is hidden, never destroyed; any compose failure
        restores the previous sequence.
        """
        if compose is None or get_manifest is None:
            return      # import-guard wiring — nothing manifest-driven here
        root = self.layout()
        if root is None:
            return
        try:
            manifest = get_manifest(profile)
        except Exception:
            logger.exception(
                "layout manifest %r unavailable — keeping the current layout",
                profile)
            return
        # Widgets a prior recompose hid get their pre-hide state back FIRST,
        # so the compositor's own visibility attrs win for managed regions
        # (they apply after this show).
        for wdg in getattr(self, "_recompose_hidden", ()):
            try:
                wdg.show()
            except RuntimeError:  # pragma: no cover - C++ side already gone
                pass
        prev = []               # (item, widget, stretch) — the restore point
        while root.count():
            stretch = root.stretch(0)
            item = root.takeAt(0)
            prev.append((item, item.widget(), stretch))
        try:
            compose(self, root, manifest)
        except Exception:
            logger.exception(
                "recompose to %r failed — restoring the previous layout",
                profile)
            while root.count():     # drop whatever the partial pass added
                root.takeAt(0)
            for item, _wdg, _stretch in prev:
                root.addItem(item)
            for i, (_item, _wdg, stretch) in enumerate(prev):
                root.setStretch(i, stretch)
            for wdg in getattr(self, "_recompose_hidden", ()):
                try:
                    wdg.hide()
                except RuntimeError:  # pragma: no cover
                    pass
            return
        # QTextDocument spans are outside the QWidget role walker. Reapply
        # their group gaps after the same cached-widget recomposition.
        chat = getattr(self, "_chat", None)
        if chat is not None and hasattr(chat, "_apply_turn_rhythm"):
            chat._apply_turn_rhythm()
        # Stop is state-gated to working only; the compositor just applied the
        # manifest's visible=True to it. Re-assert the runtime gate inline
        # (the same rule as _regate_stop; written with getattr because this
        # method is also executed against duck-typed panels by the rope and
        # rhythm tests).
        busy = bool(getattr(self, "_was_busy", False))
        stop = getattr(self, "_stop_btn", None)
        if stop is not None:
            stop.setVisible(busy)
        connect = getattr(self, "_connect_btn", None)
        if connect is not None:
            connect.setVisible(True)
            connect.setEnabled(not busy)
        managed = {root.itemAt(i).widget() for i in range(root.count())}
        hidden = set()
        for _item, wdg, _stretch in prev:
            if wdg is not None and wdg not in managed:
                wdg.hide()  # dropped by the new manifest — hidden, not deleted
                hidden.add(wdg)
        self._recompose_hidden = hidden

    def _regate_stop(self):
        """Re-assert the Stop state gate after a compose.

        Stop is state-gated to working only (``_set_busy``). The manifests list
        it as PRESENT and the compositor applies ``visible=True`` to
        every listed widget, which un-hid the disabled Stop at rest after every
        compose - pinned red by tests/test_panel_faces.py::
        test_stop_gated_to_working_state, and the 64px that pushed the header
        row past the docking bound (landing r3, RULING-2B). Presence in a
        profile and runtime state are two different things.
        """
        busy = bool(getattr(self, "_was_busy", False))
        stop = getattr(self, "_stop_btn", None)
        if stop is not None:
            stop.setVisible(busy)
        # Keep the Connect / Doctor pair in place while work is running.
        # Reconnecting is available at rest; Stop has its own working slot.
        connect = getattr(self, "_connect_btn", None)
        if connect is not None:
            connect.setVisible(True)
            connect.setEnabled(not busy)

    def _make_stop(self, w):
        self._stop_btn = QtWidgets.QPushButton("Stop", w)
        # The composer reparents this manifest-owned control below Send.
        # The persistent mark continues to invoke the same cancellation handler.
        self._stop_btn.setObjectName("DsStop")
        self._stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._stop_btn.setFont(fontload.tracked_font(
            "BODY", t.SIZE_UI, scale=self._chrome_scale, weight=500))
        self._stop_btn.setAccessibleName("Stop current task")
        self._stop_btn.setToolTip(
            "Stop this task. An operation already sent to Houdini may still be finishing.")
        self._stop_btn.setMinimumWidth(t.SPACE_48)
        self._stop_btn.clicked.connect(self._on_stop)
        self._stop_btn.setEnabled(False)
        self._stop_btn.setVisible(False)   # state-gated: shown only while working

    def _build_rail(self):
        """The persistent rail (bc-wave BC-2): one truth, two identities.

        Row 1 is IDENTITY - the mark + wordmark (who is speaking) left, the
        model token (who is thinking) right. Joe's Addendum 2, 2026-09-05:
        the active provider/model is the one fact the artist must never
        lose, so the token never elides and never folds into the overflow.
        Row 2 is STATE - one sentence of what the panel is doing (the STATUS
        phrases, given the wordmark's never-elide floor) left; the persistent
        Connect / Doctor pair and overflow right. Stop is constructed here for
        the manifest, then placed beneath Send in the composer.

        Why two rows at rest: at PANEL_PREF_WIDTH the interior is 280 (340 - 2 x
        GUTTER). A never-eliding sentence (~83-90) and a never-eliding
        17-character model id (~112) beside the mark, the wordmark, Connect
        and the overflow need ~330+ on one row; both rows here fit inside 280
        in every density, so nothing on the rail gives way and no child
        carries an Ignored policy any more (F2).

        The chrome that used to ride here - token meter, palette hint,
        connection dot / label, Corpus, Help, the health strip - is read
        through the overflow (_build_overflow_menu). Its data owners are
        still constructed for their writers (_refresh_usage via token_readout,
        the shortcut hint,
        _refresh_corpus_state) and for G3's chrome-floor walk, but they sit
        in no layout and are hidden.
        """
        cached = self._region_cache.get("_build_rail")
        if cached is not None:                     # L5-4: recompose reuse
            return cached
        w = self._section()
        w.setObjectName("DsHeader")          # flat PANEL + 1px HAIR bottom rule
        col = QtWidgets.QVBoxLayout(w)

        # -- row 1 - identity: [mark][SYNAPSE] ... [model token] -------------
        # A `stack` owner (gap 4/6/3, RULING-4a) inside the `shell` rail.
        ident = self._section()
        ident.setProperty("rhythm_role", "stack")
        top = QtWidgets.QGridLayout(ident)
        self._rail_identity_layout = top
        self._rail_identity = ident
        # Boot truth is one string: not connected (headless / bridge down).
        # MarkDot accepts 'disconnected' as a resting state (components._RESTING).
        self._mark = c.MarkDot("disconnected", diameter=t.scaled(14, self._chrome_scale),
                               identity_ring=True)
        self._mark.setAccessibleName("SYNAPSE status and stop")
        # brand word - 14px/TEXT_BRIGHT (comp .word); tracking lives on the
        # QFont (Qt QSS has no letter-spacing), colour in the sheet.
        #
        # The v9 rule was weight 400: "hierarchy comes from the ~4px BRAND
        # tracking and the position, NEVER from weight." Checked against the
        # reference it cites (pentagram.com/work/cohere, read 2026-07-27) and
        # the reference does not support "never":
        #
        #     "Cohere Text has three weights (BOLD, reg, light) plus italics."
        #
        # Bold is one of three shipped weights, and the wordmark itself is
        # "carefully crafted using the Cohere typeface" - a designed lockup, not
        # tracked-out body text. So weight was never off the table; the rule was
        # an interpretation that hardened into a prohibition.
        #
        # Joe's call, 2026-07-27: the mark read thin and needed to sit as a
        # SOLID element at the same size. Weight alone would not do it - at 14px
        # bold with 4px tracking reads HEAVY AND SPARSE, individually bold
        # letters visually apart. Solidity is weight PLUS density:
        #   weight   400 -> 700  (a weight the reference ships)
        #   tracking BRAND 0.286em -> WORDMARK 0.16em  (~2.2px at 14px)
        #   colour   TEXT_PRIMARY -> TEXT_BRIGHT
        # Size held at 14px until Joe's addendum (2026-09-05, the review
        # canvas): "1pt larger and 5px farther to the right of the orange
        # circle" - 15px, and t.WORDMARK_GAP beyond the row's stack gap.
        # Position still carries hierarchy; weight now carries presence.
        word = c.label("SYNAPSE", role="body")
        word.setProperty("role", "title")
        word.setFont(fontload.tracked_font("WORDMARK", 15, scale=self._chrome_scale,
                                           weight=t.WEIGHT_BOLD))
        # The brand never elides (landing r3 repair): a hard minimum is the
        # one floor Qt's engine cannot cross. Chrome is FROZEN on Aa, so the
        # hint is set once here. The same rule now guards the model token
        # and the state sentence below - the three things on the rail that
        # must be read whole.
        word.setMinimumWidth(word.sizeHint().width())
        self._wordmark = word
        # model token - THE engine+model click target (v9): a flat button whose
        # text is _author_token(); click opens the engine menu. Discoverability =
        # pointing-hand + hover underline + tooltip (comp shows no arrow).
        # Addendum 2: Space Mono at DATA tracking (the data voice), at the
        # type floor, never elided (_refresh_engine_selector re-floors it on
        # every model switch), top right in every profile and density.
        self._author_lbl = QtWidgets.QPushButton()
        self._author_lbl.setObjectName("DsAuthor")
        self._author_lbl.setFlat(True)
        self._author_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self._author_lbl.setToolTip("Engine & model - click to switch")
        c.apply_font_role(self._author_lbl, "body", self._chrome_scale)
        self._author_lbl.clicked.connect(self._pressed)
        self._author_lbl.clicked.connect(self._open_author_menu)
        self._author_lbl.clicked.connect(self._dismiss_welcome)
        self._refresh_engine_selector()      # text + never-elide floor
        top.addWidget(self._mark, 0, 0, Qt.AlignmentFlag.AlignVCenter)
        top.setColumnMinimumWidth(1, t.WORDMARK_GAP)
        top.addWidget(word, 0, 2)
        top.setColumnStretch(3, 1)
        top.addWidget(self._author_lbl, 0, 4)
        col.addWidget(ident)

        # -- row 2: [sentence] ... [Connect][Doctor][bolt] --
        row = self._section()
        row.setProperty("rhythm_role", "stack")
        bot = QtWidgets.QGridLayout(row)
        self._rail_status_layout = bot
        self._rail_status_row = row
        # The ONE state sentence (F2). Its text is always a STATUS phrase, or
        # the two turn phrases (_DONE_PHRASE / _STOPPING_PHRASE); its floor is
        # the widest of them measured in its own font - the wordmark's rule
        # applied to the sentence, no px literal. Never Ignored, never elided.
        self._header_status = c.label(t.STATUS["disconnected"][2], role="caption",
                                      scale=self._chrome_scale)
        self._header_status.setProperty("role", "label")
        self._header_status.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                                          QtWidgets.QSizePolicy.Preferred)
        fm = self._header_status.fontMetrics()
        self._header_status.setMinimumWidth(
            max(fm.horizontalAdvance(phrase) for phrase in _state_phrases()))
        overflow = c.Button(variant="ghost")
        tools_icon_px = max(18, t.scaled(18, self._chrome_scale))
        overflow.setIcon(_tools_icon(tools_icon_px))
        overflow.setIconSize(QtCore.QSize(tools_icon_px, tools_icon_px))
        overflow.setAccessibleName("Tools and settings")
        overflow.setToolTip(
            "Tools and settings — commands, saved suggestions, engine, health and help")
        overflow.clicked.connect(self._pressed)
        overflow.clicked.connect(self._show_overflow)
        self._make_stop(w)
        # Force-connect the bridge server (the hwebserver serving /synapse for
        # external MCP clients + the /mcp endpoint the tool executor uses). The
        # panel's chat runs in-process, but tools + external tools need this up,
        # and it does NOT auto-start - this button is the one-click way to force
        # it without dropping into Houdini's Python Shell. Keep Connect visible
        # beside Doctor; disable it while work is in flight (_set_busy).
        self._connect_btn = c.Button("Connect", variant="ghost")
        self._connect_btn.setToolTip(
            "Start the Synapse bridge server (port 9999, or SYNAPSE_PORT when it is set) "
            "so external / MCP tools can reach Houdini. Safe to click again."
        )
        self._connect_btn.clicked.connect(self._pressed)
        self._connect_btn.clicked.connect(self._on_connect)
        self._connect_btn.clicked.connect(self._dismiss_welcome)
        self._doctor_btn = c.Button("Doctor", variant="ghost")
        # PNL-L7 (ruling R2-B1): no tone="doctor" here any more. Doctor is an
        # action, so it rests in the shipped action family with Connect and the
        # rest of the row rather than carrying its own yellow.
        self._doctor_btn.setAccessibleName("Check SYNAPSE")
        self._doctor_btn.setToolTip("Run synapse_doctor locally · no model request or scene changes")
        self._doctor_btn.clicked.connect(self._pressed)
        self._doctor_btn.clicked.connect(self._open_doctor)
        self._doctor_btn.clicked.connect(self._dismiss_welcome)
        # Identify left the rail on 10/2 (Joe): it sits in the footer's last
        # row beside Spatial and Render (_build_input), so this row carries the
        # sentence and the two remedies, in the cells _fit_panel_chrome uses.
        # What SYNAPSE remembers for this scene. Hidden while that is nothing.
        self._decisions_btn = c.Button("", variant="ghost")
        self._decisions_btn.clicked.connect(self._pressed)
        self._decisions_btn.clicked.connect(self._list_decisions)
        self._decisions_btn.hide()
        bot.addWidget(self._header_status, 0, 0)
        bot.setColumnStretch(1, 1)
        bot.addWidget(self._decisions_btn, 0, 1, Qt.AlignmentFlag.AlignRight)
        bot.addWidget(self._connect_btn, 0, 3)
        for between in (2, 4):
            bot.setColumnMinimumWidth(between, t.scaled(t.SPACE_12, self._chrome_scale))
        bot.addWidget(self._doctor_btn, 0, 5)
        bot.addWidget(overflow, 0, 6)
        col.addWidget(row)

        # -- hidden owners: constructed, written to, read by the overflow;
        #    in NO layout, never shown. ----------------------------------
        # token meter - TOKENS ONLY, never $ (metering-deferred D4). It stays
        # EMPTY until a provider reports real usage (J2: every registered
        # provider now does, through usage_sink) - never estimated;
        # token_readout.refresh_surfaces is the one display rule.
        self._meter_lbl = c.label("", role="caption", parent=w)
        self._meter_lbl.setObjectName("DsMeter")
        self._meter_lbl.setFont(fontload.tracked_font(
            "DATA", t.SIZE_SMALL, scale=self._chrome_scale, mono=True))
        self._session_tokens = 0
        # palette affordance - the palette is already bound (QShortcut); its
        # text is set from the ACTUAL bound QKeySequence after the shortcut is
        # created (platform-correct, never lies about the key) and the
        # overflow's 'Palette' action reads it.
        self._palette_hint = c.label("", role="caption", parent=w)
        self._palette_hint.setObjectName("DsKHint")
        self._palette_hint.setFont(fontload.tracked_font(
            "DATA", t.SIZE_SMALL, scale=self._chrome_scale, mono=True))
        # connection dot / label - the connection truth now reads through the
        # state sentence (_render_state); these mirror it for the overflow.
        self._foot_dot = c.StatusDot("disconnected", parent=w)
        self._foot_label = c.label(t.STATUS["disconnected"][2], role="caption",
                                   scale=self._chrome_scale, parent=w)
        self._foot_label.setProperty("role", "caption")
        # Houdini-help convention: the doc is a control, not a path to go
        # find. Reached as the overflow's 'Help'.
        self._help_btn = c.Button("?", variant="ghost", parent=w)
        self._help_btn.setAccessibleName("Open documentation")
        self._help_btn.setToolTip("Open the help page (docs/help/index.html)")
        self._help_btn.clicked.connect(self._on_help)
        # Activate the documentation corpus so Solaris assembly grounds in the
        # running build's real docs (verified node types / parm names) instead
        # of phantom APIs. Reached as the overflow's 'Ground the corpus'.
        self._corpus_btn = c.Button("Corpus", variant="primary", parent=w)
        self._corpus_btn.setToolTip(
            "Load the documentation corpus that synapse_scout searches, for MCP "
            "clients outside the panel. Under the standard panel rules the panel's "
            "own model is not given that search. Safe to click again."
        )
        self._corpus_btn.clicked.connect(self._on_corpus)
        for owner in (self._meter_lbl, self._palette_hint, self._foot_dot,
                      self._foot_label, self._help_btn, self._corpus_btn):
            owner.setVisible(False)

        # shell: the rail is an edge container - GUTTER inset, SPACE_SM air.
        w.setProperty("rhythm_role", "shell")
        # J5 (Joe, 2026-09-05): the rail meets the pane's top edge, so it takes
        # the shell role's top-edge air (rhythm._EDGE_TOP, scaled
        # by density) - the value lives in the role table, not here.
        w.setProperty("rhythm_edge", "top")
        # One type applier per widget (RULING-4c): the header controls are
        # verbs and take the LABEL tracked font (mono) - the same applier as
        # _verb and the CHAT / TOKEN pills - so the chrome siblings match
        # byte-for-byte; no rhythm_role="label" on top of it.
        for control in (self._doctor_btn, self._connect_btn, self._decisions_btn, self._corpus_btn, self._help_btn, overflow):
            control.setObjectName("DsVerb")
            # PNL-L4 (ruling R2-A1): quiet by FORM. This read as words in a
            # typewriter face; mono is for data the eye aligns character by
            # character, and a verb is not that. Sans at the label rung.
            c.apply_font_role(control, "label", self._chrome_scale)
        # Match the host's chrome scale so the bolt and its click target
        # stay readable alongside Houdini's enlarged text.
        overflow.setProperty("edge", "right")       # flush with the model name and the hairline
        overflow.setFixedWidth(t.scaled(t.SPACE_32, self._chrome_scale))
        self._overflow_btn = overflow
        for control in self._header_controls():     # Houdini's style makes a button without keyboard focus
            if control.focusPolicy() == Qt.FocusPolicy.NoFocus:
                control.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._regate_stop()
        self._region_cache["_build_rail"] = w
        return w

    def _header_controls(self):
        """The header's buttons as they stand, top line first."""
        return [control for control in (getattr(self, name, None) for name in (
            "_author_lbl", "_decisions_btn", "_connect_btn", "_doctor_btn", "_overflow_btn")) if control is not None]

    def _order_header_tabs(self):
        """Tab reads the header as it stands. Qt sorts the order anew when a box finds its window."""
        stops = self._header_controls()
        for first, second in zip(stops, stops[1:]):
            QtWidgets.QWidget.setTabOrder(first, second)

    def _on_connect(self):
        """Force-start the Synapse bridge server — the hwebserver that serves the
        /synapse WS for external MCP clients and the /mcp endpoint the panel's
        tool executor talks to. Idempotent (a no-op if already running), runs the
        native server in the background (non-blocking), and reports the outcome in
        the chat. Degrades gracefully outside Houdini (no hwebserver)."""
        try:
            from synapse.server.hwebserver_adapter import start_hwebserver, get_health
        except Exception as exc:
            self._announce_bridge("Bridge unavailable — it needs to run inside "
                                  "Houdini (%s)." % exc)
            return
        try:
            # The same port the clients look for: $SYNAPSE_PORT, else 9999.
            from synapse.server.bridge_endpoint import _default_port
            port = _default_port()  # never raises; a bad value is 9999
        except ImportError:
            port = 9999
        try:
            start_hwebserver(port=port)
            health = get_health()
            if health.get("running"):
                self._announce_bridge("Bridge running on :%s — external / MCP tools "
                                      "can now reach Houdini." % health.get("port", port))
            else:
                self._announce_bridge("Bridge did not report running — check the "
                                      "Houdini console for details.")
        except Exception as exc:
            self._announce_bridge("Couldn't start the bridge: %s" % exc)
        self._refresh_bridge_state()

    def _ensure_bridge(self):
        """Start the bridge after a model is chosen, unless it already runs.

        Quiet when the bridge is up (only the Connect tooltip is refreshed); when
        it is not, the same start as the Connect button, with its chat line.
        Never raises: _on_connect reports every failure in the chat."""
        try:
            from synapse.server.hwebserver_adapter import is_running
        except ImportError:
            is_running = None  # outside Houdini: _on_connect reports why
        if is_running is not None and is_running():
            self._refresh_bridge_state()
            return
        self._on_connect()

    def _announce_bridge(self, msg):
        """Surface a bridge status line in the chat; never raise."""
        try:
            self._chat.append_system_message(msg)
        except Exception:
            pass

    def _refresh_bridge_state(self):
        """Keep the Connect action recognizable; report bridge state in its tooltip."""
        running = False
        try:
            from synapse.server.hwebserver_adapter import is_running
            running = bool(is_running())
        except Exception:
            running = False
        btn = getattr(self, "_connect_btn", None)
        if btn is not None:
            btn.setText("Connect")
            try:
                if running:
                    from synapse.server.hwebserver_adapter import get_health
                    port = get_health()["port"]
                else:
                    from synapse.server.bridge_endpoint import _default_port
                    port = _default_port()
            except Exception:  # noqa: BLE001 -- a tooltip; name no port rather than a wrong one
                port = None
            where = " on port %s" % port if port else ""
            btn.setToolTip(
                "Synapse bridge is running%s. Click to re-confirm." % where
                if running else
                "Start the Synapse bridge server" + where + " so external / MCP "
                "tools can reach Houdini. Safe to click anytime — idempotent."
            )

    def _on_corpus(self):
        """Activate the H21 documentation corpus so Solaris assembly grounds in
        real docs (verified node types / parm names), not phantom APIs. Builds
        the canonical repo rag/ corpus if absent and points scout at it (the same
        sequence the MCP server runs at init). Idempotent; reports in chat;
        degrades gracefully headless."""
        try:
            from synapse.cognitive.tools import scout_ingest
        except Exception as exc:
            self._announce_bridge("Corpus unavailable — %s." % exc)
            return
        try:
            info = scout_ingest.activate()
            hits = []
            try:
                from synapse.cognitive.tools.scout import synapse_scout
                hits = synapse_scout("karmarendersettings xpu engine", k=3).get("hits", [])
            except Exception:
                pass   # the probe is a confidence check, not a gate
            n = info.get("entries", -1)
            cnt = "%d entries" % n if isinstance(n, int) and n >= 0 else "cached"
            if hits:
                self._announce_bridge(
                    "Corpus active (%s, probe hit %d docs incl. %s) — Solaris "
                    "builds will ground in real %s docs."
                    % (cnt, len(hits), hits[0].get("source", "?"),
                       _houdini_build_label()))
            else:
                self._announce_bridge(
                    "Corpus loaded (%s) but a known probe returned no hits — the "
                    "rag/ tree may be incomplete." % cnt)
        except Exception as exc:
            self._announce_bridge("Couldn't load the corpus: %s" % exc)
        self._refresh_corpus_state()

    def _refresh_corpus_state(self):
        """Reflect live corpus state on the Corpus button — 'Corpus ✓' once the
        store's entries.jsonl is built. Best effort."""
        loaded = False
        try:
            from synapse.cognitive.tools import scout as _scout
            root = _scout.RAG_ROOT                  # a pathlib.Path
            if root is not None:
                fp = root / "corpus" / "entries.jsonl"
                loaded = fp.is_file() and fp.stat().st_size > 0
        except Exception:
            loaded = False
        btn = getattr(self, "_corpus_btn", None)
        if btn is not None:
            btn.setText("Corpus ✓" if loaded else "Corpus")

    def _refresh_engine_selector(self):
        """Refresh the friendly model label and exact connection facts.

        A model switch, task start or completion updates both. Key availability
        is read locally; liveness metadata and tooltips stay truthful while the
        selector keeps its own blue-green identity. No network probe is made.
        """
        lbl = getattr(self, "_author_lbl", None)
        if lbl is not None:
            try:
                lbl.setText(self._author_display_label())
                # Addendum 2: the token never elides. Re-floor on every model
                # switch (the text changed; chrome type is frozen on Aa).
                lbl.setMinimumWidth(lbl.sizeHint().width())
            except Exception:
                pass
        connection = None
        try:
            connection = self._prepare_connection()
            self._engine_keyed = bool(connection.provider.resolve_key())
            # Local only withholds the key: the chip says why, not "No key".
            self._engine_withheld = getattr(connection, "key_withheld", None)
            task = getattr(self, "_task_connection", None)
            shown = task or connection
            self._refresh_session_permission(shown)
            detail = shown.facts.description
            shown_location = shown.facts.location
            if task:
                detail = "Current task\n" + detail + "\n\nNext task: " + connection.spec.identity
            else:
                shown_location, detail = _location_at_rest(
                    connection.facts, getattr(self, "_last_task_facts", None), detail)
            self._model_connection_detail = detail
            if lbl is not None:
                lbl.setToolTip(detail)
            self._model_location = shown_location
            face = getattr(self, "_token_face", None)
            if face is not None and hasattr(face, "set_connection"):
                face.set_connection(getattr(self, "_last_task_facts", None) or shown.facts)
            connection.release()
        except Exception:
            connection = None
            self._engine_keyed = False
            self._engine_withheld = None
            permission_button = getattr(self, "_session_permission_btn", None)
            if permission_button is not None:
                permission_button.hide()
            task = getattr(self, "_task_connection", None)
            if task is not None:
                self._model_connection_detail = "Current task\n" + task.facts.description + "\nNext selection is unavailable."
            else:
                self._model_connection_detail = "Selected: %s/%s\nLocation unverified. Open Connect models to check it." % (
                    getattr(self, "_provider_id", "unknown"), self._active_model())
            self._model_location = task.facts.location if task else "Unverified"
            if lbl is not None:
                lbl.setToolTip(self._model_connection_detail)
        details_dialog = getattr(self, "_connection_details_dialog", None)
        if details_dialog is not None and details_dialog.isVisible():
            details_dialog.set_details(self._model_connection_detail)
        box = getattr(self, "_input", None)
        if box is not None:
            box.set_connected(self._engine_keyed, self._what_is_missing(connection))
        self._render_token_state()      # getattr-guarded: no-op before the rail
        self._fit_panel_chrome()

    def _what_is_missing(self, connection):
        """Why the chosen model can't answer, for the line in the box. ``connection`` is None when it
        couldn't be prepared."""
        if not self._active_model():
            return "model"
        if self._engine_withheld:
            return "local"
        provider = getattr(connection, "provider", None)
        ready = getattr(provider, "_configured", None)          # a custom service without an address
        if provider is None or callable(ready) and not ready():
            return "setup"
        return "key"

    def _build_context_ribbon(self):
        cached = self._region_cache.get("_build_context_ribbon")
        if cached is not None:                     # L5-4: recompose reuse
            return cached
        w = self._section()
        w.setProperty("rhythm_role", "shell")   # edge container: GUTTER inset
        lay = QtWidgets.QHBoxLayout(w)
        # The shell role owns the ribbon's spacing. The context label is UI
        # label text (TYPE_ROLES['label'], sans, BP4) - not a section eyebrow,
        # so it carries no rhythm_role="label" (RULING-4c/4d).
        # BC-4: boot text is '' - absence, not 'no scene context'. The rail
        # sentence is the one idle telling; _apply_context fills this when a
        # context arrives (F14).
        self._ctx_label = c.label("", role="label", scale=self._chrome_scale)
        self._ctx_label.setObjectName("DsContextLabel")
        self._ctx_label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        lay.addWidget(self._ctx_label, 1)
        # The conversation is the only home. Keep the mapping for callers
        # that refresh optional token surfaces, without a redundant switcher.
        self._face_pills = {}
        self._region_cache["_build_context_ribbon"] = w
        return w

    def _build_converse(self):
        if ChatDisplay is not None:
            self._chat = ChatDisplay()
            self._chat.document().documentLayout().documentSizeChanged.connect(self._follow_reply)
        else:  # graceful fallback
            self._chat = QtWidgets.QTextBrowser()
        if hasattr(self._chat, "node_clicked"):
            self._chat.node_clicked.connect(self._on_node_clicked)
        if hasattr(self._chat, "keep_clicked"):
            self._chat.keep_clicked.connect(self._on_keep_clicked)
        if hasattr(self._chat, "textChanged"):
            self._chat.textChanged.connect(self._sync_offers)
        # Apply the host-matched scale BEFORE the greeting renders, so even the
        # first line is at Houdini's body size.
        try:
            self._chat.font_scale = self._font_scale
        except Exception:
            pass
        try:
            # CRIT.md 2026-09-15 #15 (P6 · empty state): "Ready" is booked -
            # it is STATUS connected (tokens.py:614) - and at boot it sat one
            # row under the rail's "Not connected" (tokens.py:619, :1005),
            # two claims in opposite directions. The face asks the question;
            # the rail owns the state.
            self._chat.show_invitation()
        except Exception:
            pass
        # The chat is the dominant surface via stretch (it expands to fill), so
        # its MINIMUM is kept low — a high min here was what summed past the pane
        # height and clipped the input/Send row at short pane sizes. v9: lower
        # still (the 132px comp composer + khint reclaim the floor's budget).
        self._chat.setMinimumHeight(24)
        self._converse_stack = QtWidgets.QStackedWidget()
        self._converse_stack.addWidget(self._chat)              # page 0: chat
        self._converse_stack.addWidget(self._build_hda_form())  # page 1: Build HDA
        self._recipe_picker = None                              # page 2, on first use
        # Vertical IGNORED: the stack lives off its stretch factor, not its
        # pages' size hints — otherwise the chat/HDA-form hints manufacture a
        # layout deficit that compresses the 132px composer even in tall panes.
        self._converse_stack.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Ignored
        )
        self._converse_stack.setMinimumHeight(24)
        return self._converse_stack

    # Internal state pages; only the conversation is an artist-facing home.
    _FACE_INDEX = {"direct": 0, "work": 1}

    def _show_token_face(self):
        """Legacy navigation returns to the conversation without a probe."""
        self._set_face("direct")

    def _build_token_face(self):
        """The TOKEN face — the economist read-out (R167).

        v9.1 removed the DIRECT · WORK tab row because actionable state should
        AUTO-SURFACE rather than wait for a click. That rationale does not reach
        this face: WORK surfaces itself because it is actionable, and token
        economics is DIAGNOSTIC — the thing an artist goes looking for. Which is
        exactly what a tab is for.

        Nothing critical lives only here. Rate-limited, stale probe and model
        swap belong on the rail; this face only explains them.

        Never raises: if the face cannot be built the stack gets a placeholder
        and every other surface is unaffected.
        """
        try:
            from synapse.panel.face_token import FaceToken
            self._token_face = FaceToken(scale=self._chrome_scale)
            return self._token_face
        except Exception:
            self._token_face = None
            return self._section()

    def _build_faces(self):
        """The two faces in one stack. Direct (CHAT) is the artist's surface; Work
        is the working glance AND the payoff (its done sub-state folds in the old
        Review). Only an actionable consent gate auto-surfaces Work (v9.1 · Option
        A); quiet agent state never does."""
        cached = self._region_cache.get("_build_faces")
        if cached is not None:                     # L5-4: recompose reuse
            return cached
        self._faces = QtWidgets.QStackedWidget()
        self._faces.addWidget(self._build_direct_face())   # 0 · idle / converse
        self._faces.addWidget(self._build_work_face())     # 1 · glance → done payoff
        # The retired diagnostic is neither constructed nor polled. Usage
        # accounting and completion refreshes remain independent of this view.
        self._token_face = None
        self._faces.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding
        )
        # Low floor so the faces stack (Direct = chat + act + input) never forces
        # the panel taller than a short pane and clips the Send row. The chat's
        # stretch keeps it dominant at normal heights.
        self._faces.setMinimumHeight(1)     # _make_room takes over below that
        self._region_cache["_build_faces"] = self._faces
        return self._faces

    def _build_direct_face(self):
        """Direct — converse + input. The artist's surface (direction B,
        bc-wave: composer-first). The face is a shell (GUTTER inset via the
        role, never an imperative margin) whose own gap is the beat between
        the transcript and the composer. The verb rail and the hairline that
        divided it from the composer left with it (F1 / F16): EXPLAIN / FIX /
        OPTIMIZE are slash-palette rows and BUILD HDA is an overflow action."""
        page = self._section()
        page.setProperty("rhythm_role", "shell")
        # Match the header's outer inset below the footer, at every density.
        page.setProperty("rhythm_edge", "bottom")
        col = QtWidgets.QVBoxLayout(page)
        col.addWidget(self._build_converse(), 1)   # chat | Build-HDA inner stack
        # bc-wave BC-6a: the consent slot - a `card` collection (16/24/12,
        # whitespace between cards) between the transcript and the composer.
        # It holds the turn receipt (change count and history guidance after a quiet
        # turn that changed the scene, F11) and, once the gate lends its
        # cards here (set_card_host, BC-6b), the consent cards themselves.
        # Hidden while empty (_sync_consent_slot).
        self._consent_slot = self._section()
        self._consent_slot.setProperty("rhythm_role", "card")
        slot = QtWidgets.QVBoxLayout(self._consent_slot)
        self._turn_receipt = self._build_turn_receipt()
        slot.addWidget(self._turn_receipt)
        self._consent_slot.hide()
        col.addWidget(self._consent_slot)
        from synapse.panel.recall_card import RecallCard
        self._recall_card = RecallCard()
        self._recall_card.hide()
        col.addWidget(self._recall_card)
        from synapse.panel.lookdev_suggestion import LookdevSuggestionCard
        previous = getattr(self, "_lookdev_suggestion", None)
        if previous is not None:
            previous.shutdown()
        self._lookdev_suggestion = LookdevSuggestionCard()
        self._lookdev_suggestion.draft_ready.connect(self._prepare_lookdev_prompt)
        col.addWidget(self._lookdev_suggestion)
        self._composer = self._build_input()
        self._composer.destroyed.connect(partial(_box_deleted, weakref.ref(self)))
        col.addWidget(self._composer)
        return page

    def _build_turn_receipt(self):
        """Show the result and a manual Undo note for confirmed changes."""
        w = self._section()
        w.setObjectName("DsTurnReceipt")
        w.setProperty("rhythm_role", "receipt")
        # Words left on two lines, the manual Undo note at the right: the row is
        # no taller than its type, so the transcript keeps the height.
        row = QtWidgets.QGridLayout(w)
        row.setColumnStretch(0, 1)
        self._receipt_badge = c.Badge("", parent=w)   # kept for its readers; never shown
        self._receipt_badge.hide()
        # What the turn did, then what that was checked against
        # (capability_view.turn_row): never "verified".
        self._receipt_stamp = c.label("", role="body", scale=self._chrome_scale)
        self._receipt_stamp.setObjectName("DsReceiptStamp")
        self._receipt_stamp.setWordWrap(True)
        self._receipt_stamp.hide()
        self._receipt_source = c.label("", role="body", scale=self._chrome_scale)
        self._receipt_source.setObjectName("DsReceiptSource")
        self._receipt_source.setWordWrap(True)
        self._receipt_source.hide()
        # The nodes the turn changed, and what to look at in the reply: links.
        self._receipt_nodes = self._receipt_links("DsReceiptNodes")
        self._receipt_checks = self._receipt_links("DsReceiptChecks")
        row.addWidget(self._receipt_stamp, 0, 0)
        for at, line in enumerate((self._receipt_nodes, self._receipt_checks, self._receipt_source), 1):
            row.addWidget(line, at, 0, 1, 3)
        from synapse.panel.turn_revert import history_note
        self._receipt_history = history_note()
        c.apply_font_role(self._receipt_history, "caption", self._chrome_scale)
        self._receipt_history.setWordWrap(False)
        self._receipt_history.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                                      | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self._receipt_history.linkActivated.connect(self._on_receipt_link)
        self._receipt_undo_words = (self._receipt_history.text(), self._receipt_history.toolTip())
        row.addWidget(self._receipt_history, 0, 2, Qt.AlignmentFlag.AlignTop)
        w.hide()
        return w

    def _receipt_links(self, name):
        label = c.label("", role="body", scale=self._chrome_scale)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                      | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        label.setWordWrap(True)
        label.linkActivated.connect(self._on_receipt_link)
        label.linkHovered.connect(lambda link, to=label: to.setToolTip(
            "Show %s in the network editor" % link[5:] if link.startswith("node:") else ""))
        label.hide()
        return label

    def _on_receipt_link(self, link):
        from synapse.panel import result_block
        if link == result_block.CHECKS:
            self._chat.show_last("Check: ")
        elif link.startswith("node:"):
            self._on_node_clicked(link[5:])
        elif link == result_block.UNDO:
            # Another panel's newer request would be taken instead of this one: then only the note stays.
            from synapse.panel import undo_request
            if undo_request.is_last(self._receipt_request):
                self._send("undo that")         # its reply says so if a newer edit is in the way
            else:
                self._offer_undo()

    def _offer_undo(self, new=False):
        """"Undo that" beside the result while it would work, else the note that it's Houdini's to undo.
        ``new``: the result just shown is the last request's."""
        from synapse.panel import result_block, undo_request
        note = getattr(self, "_receipt_history", None)
        words = getattr(self, "_receipt_undo_words", None)
        if note is None or words is None:
            return
        if new:
            from synapse.core import undo_record
            self._receipt_request = undo_record.latest()
        works = undo_request.would_take(getattr(self, "_receipt_request", None))
        text = result_block.undo_html() if works else words[0]
        if note.text() == text:
            return
        note.setText(text)
        note.setToolTip("Takes back what this request did in the scene. The same as typing \"undo that\"."
                        if works else words[1])
        note.setAccessibleName("Undo that" if works else words[0])
        note.setAccessibleDescription(note.toolTip())
        self._fit_panel_chrome()

    def _set_receipt_links(self, nodes=(), checks=0):
        """The two lines of links under the result. Nothing given takes them away."""
        from synapse.panel import result_block
        changed = False
        for label, words in ((getattr(self, "_receipt_nodes", None), result_block.nodes_html(nodes)),
                             (getattr(self, "_receipt_checks", None), result_block.checks_html(checks))):
            if label is not None and label.text() != words:
                label.setText(words)
                label.setVisible(bool(words))
                changed = True
        if changed:
            self._fit_panel_chrome()

    def _fill_turn_receipt(self, credit, check=None, attempts=(0, 0)):
        """Badge and line for a finished turn; the row shows after
        every turn. With the worker's ``last_turn_check`` the line comes from
        capability_view.turn_row plus a scene read-back here on the UI thread
        (any exception there: the calls-only line). Without one, the line is
        the dispatch log's (no_change_line on a turn with no changes).
        ``attempts`` = (failed, warned) scene-changing calls for that case.

        The badge counts what the line speaks for: with a check, the nodes it
        says were made or changed (capability_view.net_changes), so a create
        and a delete of one box reads no badge, not "2 CHANGES" beside "the
        scene is as it was". Show the history note only for confirmed writes.
        Without a check, the badge is the count of those calls, as before."""
        from synapse.panel import capability_view as cv
        count = len(credit or ())
        record = cv.turn_check(check)
        badge_count = count
        readback = None
        if record is not None:
            # An unconfirmed write invalidates credit for the whole turn.
            self._turn_revert_held = any(
                isinstance(f, dict) and f.get("unconfirmed") is True
                for f in (record.get("failed") or ()))
            if self._turn_revert_held:
                self._turn_undo_after = None
                count = 0
            try:
                import hou
                readback = cv.scene_readback(record, hou)
            except Exception as exc:  # noqa: BLE001 -- calls-only row
                logger.debug("turn read-back skipped: %s", exc)
            # turn_row's extra rows (missing nodes, values not as set, further
            # failures) had their home in the declined node list; the line
            # still counts them.
            warned = (tuple(attempts or ()) + (0, 0))[1]
            text, tone, _extra = cv.turn_row(record, readback, credit=credit,
                                             warned=warned)
            stamp = (text, tone)
            badge_count = cv.net_changes(record)
        elif count:
            stamp = None
        else:
            failed, warned = (tuple(attempts or ()) + (0, 0))[:2]
            stamp = cv.no_change_line(failed, warned)
        label = getattr(self, "_receipt_stamp", None)
        if label is not None:
            words = stamp[0] if stamp else (
                "%d change%s" % (badge_count, "" if badge_count == 1 else "s") if count else "")
            head, sep, tail = words.rpartition(" \u00b7 ")
            source = tail if sep and tail in (cv.CHECKED_CALLS, cv.CHECKED_SCENE) else ""
            words = head if source else words
            # What the shot holds says more than how the edits were counted.
            shot = getattr(getattr(self, "_worker", None), "last_shot", "")
            if source and isinstance(shot, str) and shot:
                source = shot
            label.setText(words[:1].upper() + words[1:])
            source_label = getattr(self, "_receipt_source", None)
            if source_label is not None:
                source_label.setText(source)
                source_label.setVisible(bool(source))
            label.setProperty("tone", stamp[1] if stamp else "")
            label.setVisible(bool(words))
            c.repolish(label)
        from synapse.panel import result_block
        links = getattr(self, "_set_receipt_links", None)
        if links is not None:
            links(result_block.nodes(record, readback), result_block.checks(getattr(self, "_messages", None)))
        if count:
            self._show_turn_receipt(badge_count)
            return
        badge = getattr(self, "_receipt_badge", None)
        if badge is not None:
            badge.hide()
        note = getattr(self, "_receipt_history", None)
        if note is not None:
            note.hide()
        receipt = getattr(self, "_turn_receipt", None)
        if receipt is not None:
            receipt.show()
        self._sync_consent_slot()

    def _turn_attempts(self):
        """(failed, warned): scene-changing calls this turn that did not come
        back clean, from the same dispatch log and mutator test as credit."""
        failed = warned = 0
        for name, verb, _detail in (getattr(self, "_turn_tools", None) or []):
            if not _changes_scene(name, self._MUTATORS):
                continue
            if verb == "failed":
                failed += 1
            elif verb == "warn":
                warned += 1
        return failed, warned

    def _sync_consent_slot(self):
        """Show the consent slot iff something in it is live: the turn receipt
        or an undecided consent card (a decided card is hidden - the ledger
        already announced it in the chat; an unrecorded one stays, RULING 18)."""
        slot = getattr(self, "_consent_slot", None)
        if slot is None:
            return
        lay = slot.layout()
        live = False
        for i in range(lay.count()):
            w = lay.itemAt(i).widget()
            if w is None:
                continue
            if hasattr(w, "_proposal_id") and not w.isEnabled():
                w.hide()
            if not w.isHidden():
                live = True
        slot.setVisible(live)
        # The slot takes its height from the chat, so share the pane again.
        QTimer.singleShot(0, self, self._fit_composer_to_pane)

    def _show_turn_receipt(self, count):
        """Show a manual history note. A zero net count gets no badge."""
        badge = getattr(self, "_receipt_badge", None)
        if badge is not None and count:
            badge.setText("%d CHANGE%s" % (count, "" if count == 1 else "S"))
            c.repolish(badge)
        elif badge is not None:
            badge.hide()
        note = getattr(self, "_receipt_history", None)
        if note is not None:
            note.show()
        offer = getattr(self, "_offer_undo", None)
        if offer is not None:
            offer(new=True)
        receipt = getattr(self, "_turn_receipt", None)
        if receipt is not None:
            receipt.show()
        self._sync_consent_slot()

    def _forget_last_result(self):
        """Another conversation is on the screen: nothing of the one before is a result of it."""
        self._hide_turn_receipt()
        card = getattr(self, "_recall_card", None)
        if card is not None:
            card.hide()
        if getattr(self, "_turn_state", None) == "done":
            self._turn_state = "idle"
            self._render_state()

    def _hide_turn_receipt(self):
        # A setup or a click shows the row again: it must not bring the last turn's words.
        for label in (getattr(self, "_receipt_stamp", None), getattr(self, "_receipt_source", None)):
            if label is not None:
                label.clear()
                label.hide()
        links = getattr(self, "_set_receipt_links", None)
        if links is not None:
            links()
        receipt = getattr(self, "_turn_receipt", None)
        if receipt is not None:
            receipt.hide()
        self._sync_consent_slot()

    def _retire_stale_receipt(self, ctx):
        """Hide the turn receipt once Houdini's undo history no longer holds
        the turn. Returns True when it hid one.

        The context read carries undo_labels. Only readable evidence that the
        recorded turn left the stack retires a receipt. A newer edit on top
        does not retire it. This never moves the stack or restores a receipt.

        The labels were read a moment before this runs. A read from before a
        turn, delivered after that turn's receipt went up, would retire the new
        receipt; the read is queued ahead of anything the turn queues, so that
        takes a thread held up for the whole of the turn's own work.
        """
        from synapse.panel import turn_revert
        receipt = getattr(self, "_turn_receipt", None)
        if receipt is None or receipt.isHidden():
            return False
        offer = getattr(self, "_offer_undo", None)
        if offer is not None:
            offer()                     # a newer edit of the artist's may stand in the way by now
        labels = ctx.get("undo_labels") if isinstance(ctx, dict) else None
        after = getattr(self, "_turn_undo_after", None)
        if labels is None or not isinstance(after, tuple):
            return False
        if not turn_revert.turn_gone(getattr(self, "_turn_undo_before", None), after, tuple(labels)):
            return False
        self._hide_turn_receipt()
        return True

    def _build_work_face(self):
        """Work — the walk-away glance AND the payoff, on one surface (v9 fold).

        A sub-``QStackedWidget`` holds two sub-states: ``cook`` (FaceWork — cook
        preview, plan-with-progress, live tool status, the thinking pulse, the
        embedded observability infographic) and ``done`` (FaceReview — verdict,
        credit, quality flags, the graduated gate, accept/commit). The
        panel delegates its working signals to FaceWork (set_thinking /
        set_tool_status / set_health). Cook→done is a content update *within this
        tab*, never a tab switch; the rail mark carries working→done. Review is
        no longer a top-level tab — it folded here."""
        page = self._section()
        col = QtWidgets.QVBoxLayout(page)
        self._work_stack = QtWidgets.QStackedWidget()

        # sub-state 0 · COOKING — FaceWork owns the glance
        if FaceWork is not None:
            self._work_face = FaceWork()
            cook = self._work_face
        else:  # graceful fallback — the surface stays present without FaceWork
            self._work_face = None
            cook = self._section()
            _l = QtWidgets.QVBoxLayout(cook)
            _l.addWidget(c.label("Work face unavailable in this build", role="caption"))
            _l.addStretch(1)
        self._work_stack.addWidget(cook)

        # sub-state 1 · DONE — FaceReview folds in as the synthesis / payoff
        self._work_stack.addWidget(self._build_done_substate())

        self._work_stack.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        col.addWidget(self._work_stack, 1)
        self._work_stack.setCurrentIndex(0)   # cook is the resting Work sub-state
        return page

    def _build_done_substate(self):
        """The Work face's *done* sub-state — the payoff (v9 fold of old Review).
        FaceReview owns the render-hero, verdict, credit/provenance, quality
        flags (incl. BL-007/008), the graduated gate, and accept/commit.
        ``self._gate`` aliases the embedded gate so the consent wiring
        (_wire_gate / _on_gate_raised) is unchanged."""
        if FaceReview is not None:
            self._review_face = FaceReview()
            self._gate = self._review_face.gate
            self._review_face.accepted.connect(self._on_accept)
            self._review_face.reverted.connect(self._on_revert)
            self._review_face.committed.connect(self._on_commit)
            self._review_face.open_render_requested.connect(self._on_open_render)
            return self._review_face
        # graceful fallback — keep the consent gate present without FaceReview
        self._review_face = None
        page = self._section()
        col = QtWidgets.QVBoxLayout(page)
        if GateWidget is not None:
            self._gate = GateWidget(parent=page)
            col.addWidget(self._gate)
        else:
            self._gate = None
        col.addStretch(1)
        return page

    def _set_work_substate(self, state):
        """Swap the Work face between 'cook' and 'done'. A content update WITHIN
        the Work face — never a surface switch (the same-pane law). The rail
        mark, not a tab change, is what signals a ready result."""
        stack = getattr(self, "_work_stack", None)
        if stack is None:
            return
        stack.setCurrentIndex(1 if state == "done" else 0)
        self._work_substate = state

    def _host_font_scale(self):
        """Base font-scale = the host UI font size, EXACTLY. The panel starts at
        Houdini's own default text size on any display/DPI (a larger host font
        starts the content larger, a smaller one smaller) — "default Houdini UI
        font size to start". No readability floor: the Aa control lifts it from
        there, but startup never reads larger than the host. ``QFontInfo``
        resolves the actual pixel size whether set in points or pixels; headless
        (no QApplication) falls back to the token default."""
        try:
            app = QtWidgets.QApplication.instance()
            if app is not None:
                host_px = QtGui.QFontInfo(app.font()).pixelSize()
                if host_px and host_px > 0:
                    return host_px / float(t.SIZE_BODY)
        except Exception:
            pass
        return t.FONT_SCALE_DEFAULT

    def _active_model(self):
        """Model id of the active engine — the picked model for this provider,
        else the registry default (no network)."""
        pid = getattr(self, "_provider_id", "claude")
        picked = getattr(self, "_model_by_provider", {}).get(pid)
        if picked:
            return picked
        try:
            from synapse.panel.providers import registry as reg
            return reg.default_model(pid)
        except Exception:
            try:
                from synapse.panel.claude_worker import _MODEL
                return _MODEL
            except Exception:
                return ""

    def _get_ollama_discovery(self):
        from synapse.panel.model_discovery import OllamaDiscovery
        discovery = getattr(self, "_ollama_discovery", None)
        if discovery is None or discovery.closed:
            discovery = self._ollama_discovery = OllamaDiscovery(self)
        return discovery

    def _provider_model_rows(self, pid):
        """Rows shared by both pickers; enumeration runs separately off-thread.

        Guarantee (v9 hardening): when ``pid`` is the ACTIVE provider, the
        active model is always among the rows — a persisted pick can go stale
        (registry rotation) or be live-only (an Ollama tag while the daemon is
        down), and the selection must stay OBSERVABLE: the artist sees exactly
        what will run, checked, never a silently blank menu. The stale row is
        appended after the registry rows (label falls back to the raw id)."""
        try:
            from synapse.panel.providers import registry as reg
        except Exception:
            return []
        rows = list(reg.models_for(pid))
        if pid == "ollama":
            from synapse.panel.model_discovery import current_endpoint
            discovery = getattr(self, "_ollama_discovery", None)
            names = discovery.names() if discovery is not None else None
            if names is not None:
                rows = [(name, name) for name in names]
            else:
                try:
                    endpoint = current_endpoint()
                except ValueError:
                    endpoint = None
                # Checked facts remain separate from names and belong to one host.
                for spec in getattr(self, "_connection_facts", {}):
                    if (spec.provider == pid and spec.endpoint == endpoint
                            and spec.model not in {mid for mid, _ in rows}):
                        rows.append((spec.model, spec.model))
        if pid == getattr(self, "_provider_id", "claude"):
            cur = self._active_model()
            if cur and cur not in {mid for mid, _ in rows}:
                rows.append((cur, reg.model_label(pid, cur)))
        return rows

    def _model_menu_items(self):
        """``(model_id, label, active)`` rows for the active provider's picker —
        the exact data the model menu renders; exposed for the readability
        audit so the picker is gate-checkable offscreen."""
        pid = getattr(self, "_provider_id", "claude")
        cur = self._active_model()
        return [(mid, lbl, mid == cur)
                for mid, lbl in self._provider_model_rows(pid)]

    def _author_menu_items(self):
        """``(pid, provider_label, [(mid, label, active)])`` — the exact data
        the author-token engine menu renders, exposed so engine selection stays
        gate-checkable offscreen (the ``_model_menu_items`` pattern). Exactly
        ONE ``(pid, mid)`` is active across the whole tree."""
        try:
            from synapse.panel.providers.registry import PROVIDER_IDS, PROVIDER_LABELS
        except Exception:
            return []
        cur_pid = getattr(self, "_provider_id", "claude")
        cur_mid = self._active_model()
        return [
            (pid, PROVIDER_LABELS.get(pid, pid),
             [(mid, lbl, pid == cur_pid and mid == cur_mid)
              for mid, lbl in self._provider_model_rows(pid)])
            for pid in PROVIDER_IDS
        ]

    def _build_model_picker(self):
        """Build the provider-organized picker without opening a nested loop."""
        from synapse.panel.model_picker import ModelPicker
        picker = ModelPicker(self, self._author_menu_items,
                             self._get_ollama_discovery(), self._chrome_scale)
        picker.model_chosen.connect(self._pick_engine_model)
        picker.connect_requested.connect(self._open_connections)
        picker.configure_requested.connect(self._configure_custom)
        return picker

    def _open_author_menu(self):
        """Browse providers without changing a running task's bound model."""
        previous = getattr(self, "_model_picker", None)
        if previous is not None:
            try:
                previous.close()
            except RuntimeError:
                pass  # the last popup was deleted on dismissal
        self._model_picker = self._build_model_picker()
        self._model_picker.popup(getattr(self, "_author_lbl", None) or self)

    def _pick_engine_model(self, pid, mid):
        """Commit one exact choice for the next task; setup owns its result."""
        if pid == "custom" and not self._custom_configured():
            self._configure_custom()
            return
        if pid != getattr(self, "_provider_id", "claude"):
            self._model_by_provider[pid] = mid      # the switch below names no missing model
            self._set_provider(pid)
        if getattr(self, "_provider_id", "claude") == pid:
            self._set_model(mid)

    def _open_model_menu(self):
        """Legacy entry point uses the same provider-organized picker."""
        self._open_author_menu()

    def _set_model(self, model_id):
        """Pick a model for the active engine. Takes effect on the NEXT message;
        the chip + author token update now. Display/telemetry only."""
        pid = getattr(self, "_provider_id", "claude")
        self._model_by_provider[pid] = model_id
        self._refresh_engine_selector()
        self._persist_picks()
        try:
            from synapse.panel.providers.registry import model_label
            self._chat.append_system_message(
                "Next task will use %s." % model_label(pid, model_id))
        except Exception:
            pass

    def _persist_picks(self):
        """Persist the engine + per-provider model picks (custom config rides
        along untouched). Best-effort — never breaks a switch."""
        try:
            from synapse.panel import settings as _pset
            st = _pset.load_settings()
            st["provider_id"] = getattr(self, "_provider_id", "claude")
            st["model_by_provider"] = dict(
                getattr(self, "_model_by_provider", {}) or {})
            _pset.save_settings(st)
        except Exception:
            pass

    def _persist_composer_height(self, h):
        """The artist dragged the composer divider — keep THEIR height for
        the next launch (L5-22). Read-modify-write so sibling keys survive;
        best-effort — a failed save never interrupts the session."""
        try:
            from synapse.panel import settings as _pset
            st = _pset.load_settings()
            st["composer_height"] = int(h)
            _pset.save_settings(st)
        except Exception:
            pass

    def _settle_composer_height(self):
        """Open with room to write, retaining any saved artist height.

        A taller starting field makes its writing space immediately available.
        Subsequent resizes and profile changes retain the artist's choice.
        """
        inp = getattr(self, "_input", None)
        if inp is None or inp._height_settled or not self.isVisible():
            return
        try:
            from synapse.panel import settings as _pset
            saved = _pset.load_settings().get("composer_height")
            if not (isinstance(saved, int) and not isinstance(saved, bool) and saved > 0):
                saved = t.scaled(t.SPACE_48 * 4, self._chrome_scale)
            # Startup layouts can still be transiently small at first show.
            # Retain the preference; _fit_composer_to_pane applies a temporary
            # cap and restores that preference when the dock has room again.
            target = _pset.composer_start_height(saved, 0, inp._floor, inp._max_h)
        except Exception:
            target = max(inp._floor, min(inp._max_h,
                         t.scaled(t.SPACE_48 * 4, self._chrome_scale)))
        inp.settle_height(target)

    def _fit_composer_to_pane(self):
        """CTO B4: after settle, the composer must fit the pane it is in.
        Measures Send's bottom edge in panel coords (the exact G3 probe);
        overflow caps the composer, headroom relaxes the cap. The artist's
        height is preserved for the next tall dock (L6)."""
        inp = getattr(self, "_input", None)
        if inp is None:
            return
        gone = tuple(getattr(self, "_no_room_for", ()))
        if gone:
            self.setUpdatesEnabled(False)       # shown to be measured, not to be seen
        for part in gone:
            part.show()
        self._no_room_for = []
        try:
            if inp._height_settled and inp.parentWidget().isVisibleTo(self):
                self._fit_composer(inp, gone)
        finally:
            if gone:
                self.setUpdatesEnabled(True)

    def _make_room(self, overflow, settle):
        """A dock too low for everything: Send stays whole. What an artist can best do without
        goes first, the chat before any button. The footer's buttons are then in the More menu."""
        composer = self._input.parentWidget()
        grip = composer.findChild(QtWidgets.QWidget, "DsGrip")
        for part in (self._converse_stack, grip,
                     getattr(self, "_inset_footer", None), self._region_cache.get("_build_context_ribbon"),
                     self._mark, self._wordmark, self._author_lbl, self._region_cache.get("_build_rail")):
            if overflow() <= 0:
                return
            if part is self._converse_stack and part.currentWidget() is not self._chat:
                continue                    # a form the artist opened
            if part is not None and not part.isHidden():
                part.hide()
                self._no_room_for.append(part)
                if part is getattr(self, "_inset_footer", None):
                    self._input.cap_height(self._input._readable_floor())
                settle()

    def _box_undragged(self):
        """The box still has the height it opens with; one the artist dragged is a choice."""
        return self._input._user_h == t.scaled(4 * t.SPACE_48, self._chrome_scale)

    def _reply_wants_room(self):
        """The conversation is longer than the chat shows beside a box of its full starting height."""
        chat = getattr(self, "_chat", None)
        if chat is None or chat.welcome_shown() or chat.isHidden() or self._converse_stack.currentWidget() is not chat:
            return False
        return chat.document().size().height() > chat.viewport().height()

    def _follow_reply(self, *_size):
        """The conversation got longer or shorter: see, a moment later, whether the box gives way."""
        timer = getattr(self, "_reply_room", None)
        if timer is None:
            timer = self._reply_room = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(120)
            timer.timeout.connect(self._give_reply_room)
        if not timer.isActive():
            timer.start()

    def _give_reply_room(self):
        """Fit the box again if the conversation needs its room now, or doesn't any more."""
        chat, inp = getattr(self, "_chat", None), getattr(self, "_input", None)
        if chat is None or inp is None or not self.isVisible() or not self._box_undragged():
            return
        over = chat.document().size().height() > chat.viewport().height()
        if (inp._cap is None) != over:
            return                              # it fits at full height, or it gave way already
        bar = chat.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - t.SPACE_SM
        self._fit_composer_to_pane()
        if at_end:
            self._scroll_chat_to_end()

    def _result_alone(self):
        """The slot over the box shows the last result and nothing that waits for an answer."""
        lay = self._consent_slot.layout()
        shown = [w for w in (lay.itemAt(i).widget() for i in range(lay.count())) if w is not None and not w.isHidden()]
        return not self._consent_slot.isHidden() and shown == [self._turn_receipt]

    def _room_for_draft(self, inp, overflow, settle):
        """What is being written comes before what can be read again: up to eight lines of it take the chat's room
        down to about a line, and in a lower dock the last result's. Sent or cleared, both come back."""
        chat = self._converse_stack
        least = t.scaled(t.SPACE_48, self._chrome_scale) // 2
        for last in (False, True):
            if inp.document().isEmpty() or inp.eight_lines() <= inp.height():
                return
            if last:
                if not self._result_alone():
                    return
                self._consent_slot.hide()
                self._result_waits = True
                settle()
            spare = chat.height() - least - max(0, overflow())
            inp.cap_height(min(inp.eight_lines(), inp.height() + max(0, spare)))
            settle()

    def _fit_composer(self, inp, gone):
        lay = self.layout()
        bar, shown = inp.verticalScrollBar(), inp.cursor_shown()
        scrolled = bar.value()                  # measuring at full height scrolls the draft back to its top
        if getattr(self, "_result_waits", False):
            self._result_waits = False
            if not self._turn_receipt.isHidden():
                self._consent_slot.show()
        # Live-found 2026-09-05: the old "relax by the room below the
        # composer" branch could never recover the artist's height, because
        # the transcript stretch absorbs every pixel the pane gains - a cap
        # taken while the pane was transiently small (reload, first show)
        # stuck for the session. Idempotent form: start from the artist's
        # height, lay out, cap only by the measured overflow.
        def _relayout():
            # Nested layouts (faces stack -> direct face -> composer) settle
            # through posted LayoutRequest events; activate() alone measures
            # stale geometry. Flush them so the measurement is the truth.
            if lay is not None:
                lay.activate()
            try:
                QtWidgets.QApplication.sendPostedEvents(
                    None, QtCore.QEvent.Type.LayoutRequest)
            except Exception:
                pass
            if lay is not None:
                lay.activate()
        composer = inp.parentWidget()
        composer.setMinimumHeight(0)
        footer = getattr(self, "_inset_footer", None)
        before = (inp._cap, footer._cap if footer is not None else None, gone)
        if footer is not None:
            footer.cap_height(None)
        if inp._cap is not None:
            inp.cap_height(None)
        _relayout()
        composer_layout = composer.layout()
        # The legend and wrapped shortcuts consume real height below the
        # field. Qt may compress a nested height-for-width owner before its
        # parent sees that height, overlapping siblings. Reserve it explicitly.
        def _reserve():
            required = composer_layout.totalHeightForWidth(composer.width())
            composer.setMinimumHeight(
                required if required >= 0 else composer_layout.sizeHint().height())
            _relayout()
        _reserve()
        # A short pane must still show a reply. The prompt yields first, down to
        # two lines; then the footer scrolls; then the prompt goes to one line.
        # A height the artist dragged is a choice, so then the footer goes first.
        chat = getattr(self, "_converse_stack", None)
        reading = t.scaled(2 * t.SPACE_48, self._chrome_scale)     # about five lines
        def _yield(widget, floor, tries=3):
            for _ in range(tries):  # one cap can reflow the rows around it
                bottom = composer.mapTo(self, QtCore.QPoint(0, composer.height())).y()
                need = max(0, bottom - self.height())
                if chat is not None:
                    need += max(0, reading - chat.height())
                target = max(floor, widget.height() - need)
                if target >= widget.height():
                    return
                widget.cap_height(target)
                _reserve()
        one_line = inp._readable_floor()
        undragged = self._box_undragged()
        if undragged and self._reply_wants_room():
            # Two lines are enough to ask the next thing. Once and all the way, so the box
            # doesn't creep down with every line of the answer; a longer draft grows it again.
            inp.cap_height(max(one_line + inp.fontMetrics().height(), inp.draft_height()))
            _reserve()
        if undragged:
            _yield(inp, one_line + inp.fontMetrics().height())
        if footer is not None:
            _yield(footer, 0, 1)    # the verbs keep one row; the box around them gives the space back
        _yield(inp, inp._readable_floor())
        slot = getattr(self, "_consent_slot", None)
        def _short():       # what Send lacks, or Approve and Reject when a card is waiting
            below = composer.mapTo(self, QtCore.QPoint(0, composer.height())).y() - self.height()
            if slot is None or slot.isHidden():
                return below
            return max(below, slot.minimumSizeHint().height() - slot.height())
        self._room_for_draft(inp, _short, _reserve)
        self._make_room(_short, _reserve)
        if shown:
            inp.ensureCursorVisible()
        else:
            bar.setValue(scrolled)
        inp.chat_hidden = self._converse_stack in self._no_room_for
        inp._fit_placeholder()
        focused = QtWidgets.QApplication.focusWidget()
        if focused is not None and self.isAncestorOf(focused) and not focused.isVisibleTo(self):
            inp.setFocus()              # Space must not press a button that is out of sight
        # Nested layouts converge over event-loop turns, not in one call: a
        # pass that moved the cap schedules one more, until the cap is stable
        # (bounded - never a loop that outlives the resize).
        after = (inp._cap, footer._cap if footer is not None else None, tuple(self._no_room_for))
        if after != before and getattr(self, "_fit_rounds", 0) < 8:
            self._fit_rounds = getattr(self, "_fit_rounds", 0) + 1
            QTimer.singleShot(0, self._fit_composer_to_pane)
        else:
            self._fit_rounds = 0

    def _fit_receipt(self, available):
        """Move the Undo note under the result when large text leaves no room beside it."""
        note = getattr(self, "_receipt_history", None)
        if note is None:
            return
        row = 4 if 2 * note.sizeHint().width() > available else 0
        # The names stand beside the count while all three fit on one line.
        names, stamp = self._receipt_nodes, self._receipt_stamp
        gap = t.scaled(t.SPACE_12, self._chrome_scale)
        beside = row == 0 and gap * 3 + sum(
            w.sizeHint().width() for w in (note, names)) + stamp.fontMetrics().horizontalAdvance(stamp.text()) <= available
        grid = self._turn_receipt.layout()
        if grid.getItemPosition(grid.indexOf(note))[0] != row:
            grid.removeWidget(note)
            grid.addWidget(note, row, 0 if row else 2, 1, 3 if row else 1, Qt.AlignmentFlag.AlignTop)
        if (grid.getItemPosition(grid.indexOf(names))[0] == 0) != beside:
            grid.removeWidget(names)
            grid.addWidget(names, 0 if beside else 1, 1 if beside else 0, 1, 1 if beside else 3)
        # Beside its names the count is as wide as its words; alone it wraps in the free width.
        grid.setColumnStretch(0, 0 if beside else 1)
        grid.setColumnStretch(1, 1 if beside else 0)
        names.setIndent(gap if beside else 0)
        stamp.setMinimumWidth(stamp.fontMetrics().horizontalAdvance(stamp.text()) + 2 if beside else 0)

    def _fit_panel_chrome(self):
        """Reflow enlarged host chrome inside a narrow dock, without scaling it.

        Full model identity remains the picker value and accessible name.
        Only its display can elide; secondary actions remain in Tools.
        """
        if not hasattr(self, "_overflow_btn"):
            return
        inset = rhythm.edge_inset(self.width(), self._chrome_scale)
        if self.property("rhythm_inset") != inset:
            rhythm.fit_edges(self, inset)
            qss.fit_header_line(self._region_cache["_build_rail"], inset)
        available = max(t.SPACE_48, self.width() - 2 * inset)
        self._fit_receipt(available)
        label = self._author_lbl
        full = self._author_display_label()
        task = getattr(self, "_task_connection", None)
        identity = (task.spec.provider + "/" + task.spec.model if task else
                    getattr(self, "_provider_id", "claude") + "/" + (self._active_model() or ""))
        label.setAccessibleName("Generation model: " + identity)
        where = getattr(self, "_model_location", "")
        label.setAccessibleDescription(where)
        # Where it runs follows the name while both fit; the tooltip always has it.
        place = ", " + where[:1].lower() + where[1:] if where and self._active_model() else ""
        fixed = (self._mark.sizeHint().width() + t.WORDMARK_GAP + self._wordmark.sizeHint().width()
                 + 4 * max(0, self._rail_identity_layout.spacing()))
        label.setText(full + place)
        if place and fixed + label.sizeHint().width() <= available:
            full += place
        label.setText(full)
        natural = label.sizeHint().width()
        gap = max(0, self._rail_identity_layout.spacing())
        identity_width = self._mark.sizeHint().width() + t.WORDMARK_GAP + self._wordmark.sizeHint().width() + natural + 4 * gap
        compact = identity_width > available
        label.setText(label.fontMetrics().elidedText(full, Qt.TextElideMode.ElideMiddle,
                                                  max(t.SPACE_48, available - 2 * t.SPACE_XS)))
        label.setMinimumWidth(min(available, label.sizeHint().width()))
        top = self._rail_identity_layout
        wanted = 1 if compact else 0
        if top.getItemPosition(top.indexOf(label))[0] != wanted:
            top.removeWidget(label)
            if compact:
                top.addWidget(label, 1, 0, 1, 5, Qt.AlignmentFlag.AlignRight)
            else:
                top.addWidget(label, 0, 4)
        controls_width = sum(w.sizeHint().width() for w in
                             (self._header_status, self._connect_btn, self._doctor_btn, self._overflow_btn))
        controls_width += 2 * t.scaled(t.SPACE_12, self._chrome_scale) + 5 * gap
        status_compact = controls_width > available
        bot = self._rail_status_layout
        state_row = 1 if status_compact else 0
        if getattr(self, "_status_compact", None) != status_compact:
            self._status_compact = status_compact
            for widget in (self._header_status, self._connect_btn, self._doctor_btn, self._overflow_btn):
                bot.removeWidget(widget)
            bot.addWidget(self._header_status, 0, 0, 1, 7 if status_compact else 1)
            # Alone at the left, Connect also uses the empty cells beside it.
            bot.addWidget(self._connect_btn, state_row, 0 if status_compact else 3, 1, 5 if status_compact else 1,
                          Qt.AlignmentFlag.AlignLeft if status_compact else Qt.AlignmentFlag(0))
            bot.addWidget(self._doctor_btn, state_row, 5)
            bot.addWidget(self._overflow_btn, state_row, 6)
        self._doctor_btn.setVisible(not status_compact)
        # It is the first to go when the row is short. Commands lists them too.
        self._decisions_btn.setVisible(bool(self._decisions_btn.text()) and not status_compact and
                                       controls_width + self._decisions_btn.sizeHint().width() + gap <= available)
        self._compact_chrome = compact
        if hasattr(self, "_inset_footer"):
            # Enlarged text can need more than the token's 280.
            least = max(t.PANEL_MIN_WIDTH, self._input.least_width()
                        + 2 * rhythm.edge_inset(0, self._chrome_scale))
            if self.minimumWidth() != least:
                self.setMinimumWidth(least)

    def _count_decisions(self):
        """Read again how many decisions stand. After a turn, a typed decision or a change of scene, never on a timer."""
        button = getattr(self, "_decisions_btn", None)
        if button is None:
            return
        from synapse.panel import decision_action
        try:
            found = decision_action.count()
        except Exception as exc:  # noqa: BLE001 -- never costs a finished turn or a scene change anything
            logger.warning("the decisions were not counted", exc_info=True)
            found = "%s: %s" % (type(exc).__name__, exc)
        if isinstance(found, str):
            words, tip = "Decisions not available", "The saved decisions could not be read: " + found
        else:
            words = "" if not found else "1 decision" if found == 1 else "%d decisions" % found
            tip = "Kept with this scene and its project. Click to list them."
        button.setText(words)
        button.setToolTip(tip)
        button.setAccessibleName(words)
        button.setAccessibleDescription(tip)
        self._fit_panel_chrome()

    def _list_decisions(self):
        from synapse.panel import decision_action
        if getattr(self, "_worker", None) is not None:      # not in the middle of a reply
            self._chat.append_system_message(self._busy_message())
            return
        decision_action.listed(self, "what have we decided so far?")

    def _refresh_sight(self):
        """The Sight button shows the saved switch, however it was changed."""
        switch = getattr(self, "_sight_switch", None)
        if switch is not None:
            switch.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        self._refresh_sight()
        self._order_header_tabs()
        self._fit_panel_chrome()
        self._settle_composer_height()
        self._fit_composer_to_pane()

    def paintEvent(self, e):
        """Paint the pane one flat shade, edge to edge.

        The sheet's #DsRoot rule says the same, but inside Houdini the root has
        shown the host's slightly lighter grey instead, so every inset (the
        header's, for one) read as a band. The root owns its own ground.
        """
        QtGui.QPainter(self).fillRect(e.rect(), QtGui.QColor(t.PANEL))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_panel_chrome()
        self._settle_composer_height()
        self._fit_composer_to_pane()

    def _author_display_label(self):
        """Friendly reading label; exact task identity remains in accessible text."""
        from synapse.panel.providers.registry import model_label
        task = getattr(self, "_task_connection", None)
        model = task.spec.model if task else self._active_model()
        provider = task.spec.provider if task else getattr(self, "_provider_id", "claude")
        return model_label(provider, model) if model else "Choose a model"

    def _author_token(self):
        """The model token: ``<provider>/<model short id>`` - who is thinking.
        Joe's ruling 2026-09-05 (RULING_DIRECTION_BC.md Addendum 2 + 3.2):
        ``ollama/deepseek-v4-flash``, ``claude/fable-5.1``, ``gemini/3.5-flash``.
        Complete requested identity and location evidence live in the tooltip;
        provider name alone is not evidence of locality or cost.
        Lowercase mono data; the curated display label lives in the picker.
        DISPLAY ONLY - it is never authored to USD."""
        task = getattr(self, "_task_connection", None)
        m = task.spec.model if task else self._active_model()
        if not m:
            return ""
        pid = (task.spec.provider if task else getattr(self, "_provider_id", "claude") or "claude").strip().lower()
        ident = str(m).strip()
        ident = ident.split("/")[-1]            # nvidia/nemotron-... -> nemotron-...
        ident = ident.split(":")[0]             # glm-5.2:cloud -> glm-5.2
        if ident.lower().startswith("claude-"):
            ident = ident[len("claude-"):]      # claude-fable-5-1 -> fable-5.1
            parts = ident.split("-")
            if len(parts) >= 3 and parts[-1].isdigit() and parts[-2].isdigit():
                ident = "-".join(parts[:-2]) + "-" + parts[-2] + "." + parts[-1]
        ident = ident.lower()
        return f"{pid}/{ident}"

    def _set_provider(self, provider_id):
        """Switch the active chat engine. Takes effect on the NEXT message; the
        rail author token updates immediately. Display/telemetry only — never
        touches USD/customData."""
        self._provider_id = provider_id
        # _refresh_engine_selector repaints the pills + chip AND the rail author.
        self._refresh_engine_selector()
        self._persist_picks()
        try:
            from synapse.panel.providers.registry import PROVIDER_LABELS
            self._chat.append_system_message(
                "Switched engine to %s.%s" % (
                    PROVIDER_LABELS.get(provider_id, provider_id),
                    " Choose a model in Connect models."
                    if provider_id == "ollama" and not self._active_model() else ""))
        except Exception:
            pass
        # An unconfigured Custom pick opens the Configure dialog straight away
        # — there is nothing to chat with until a base URL + model exist.
        if provider_id == "custom" and not self._custom_configured():
            self._configure_custom()

    def _custom_configured(self):
        """True when the Custom engine has both a base URL and a model id
        persisted (the provider's own unconfigured test, panel-side)."""
        try:
            from synapse.panel import settings as _pset
            cfg = _pset.load_settings().get("custom") or {}
            return bool(cfg.get("base_url") and cfg.get("model"))
        except Exception:
            return False

    def _configure_custom(self):
        """Use the guided setup for custom endpoints as well."""
        self._open_connections(provider_id="custom")

    def _make_provider(self):
        """Panel requests fail closed; legacy registry fallback cannot send them."""
        from synapse.panel.providers.registry import build_provider, PROVIDER_IDS
        pid = getattr(self, "_provider_id", "claude")
        if pid not in PROVIDER_IDS:
            raise ValueError("This engine is unavailable. Choose Connect models.")
        prov = build_provider(pid, model=self._active_model())
        if prov is None or prov.id != pid:
            raise ValueError("This engine could not be loaded. Choose Connect models.")
        return prov

    def _prepare_connection(self):
        from synapse.panel import connections as cn
        provider = self._make_provider()
        # Local only and a service off this machine: no key is read (key_for).
        secret = cn.key_for(provider, getattr(self, "_session_keys", {}))
        spec = cn.provider_spec(provider)
        return cn.bind_provider(provider, key=secret,
                                facts=getattr(self, "_connection_facts", {}).get(spec))

    def _open_connections(self, *, provider_id=None):
        from synapse.panel.connection_dialog import ConnectionDialog
        from synapse.panel import settings as pset, connections as cn
        settings = pset.load_settings()
        dialog = ConnectionDialog(self, provider_id=provider_id or self._provider_id,
                                  models=self._model_by_provider,
                                  custom=settings.get("custom"),
                                  session_keys=getattr(self, "_session_keys", {}),
                                  discovery=self._get_ollama_discovery())
        accepted = dialog.exec() if hasattr(dialog, "exec") else dialog.exec_()
        if not accepted or not dialog.selection:
            dialog.deleteLater()
            return
        spec, facts, key, address = dialog.selection
        dialog.selection = None
        settings = pset.load_settings()  # Rules/preferences may have changed in the dialog.
        if spec.provider == "custom":
            cfg = dict(settings.get("custom") or {})
            if address != cfg.get("base_url"):
                # A legacy environment credential belongs to its saved service.
                # Never restore the previous service's key after reopening.
                cfg.pop("key_env", None)
            cfg.update(base_url=address, model=spec.model)
            settings["custom"] = cfg
            pset.save_settings(settings)
        # A key read from outside SYNAPSE is not kept as typed (key_to_keep).
        cn.store_session_key(self._session_keys, (spec.provider, spec.endpoint), key)
        self._connection_facts[spec] = facts
        self._provider_id = spec.provider
        self._model_by_provider[spec.provider] = spec.model
        self._persist_picks()
        self._refresh_engine_selector()
        self._chat.append_system_message("Ready for the next task: %s · %s." % (spec.model, facts.location))
        # Use this model is the one connect a first session needs: it also starts
        # the bridge, so the separate Connect click is only a re-check.
        self._ensure_bridge()
        controller = getattr(self, "_notification_controller", None)
        if controller is not None:
            controller.journal.note("connection", "Model checked", "%s · %s. Endpoint metadata was checked; generation has not been tested." % (spec.identity, facts.location),
                                    source="model", dedupe_key="model-check")
            controller.refresh()
        dialog.deleteLater()
        # Ask once, here, instead of at the first send. Engine switches and the
        # restored pick at startup keep the send-time prompt: no modal opens
        # without the artist's own Use this model click.
        self._offer_connect_permission()

    def _offer_connect_permission(self):
        """Connect-time consent: one prompt for a cloud connection, reusing the
        session permission the send-time prompt grants. Never a saved Project
        permission, never for a checked local model, never under Local only."""
        from synapse import model_access as access
        try:
            connection = self._prepare_connection()
        except Exception as exc:  # noqa: BLE001 -- the send path reports it to the artist
            logger.debug("connect permission skipped: connection unavailable (%s)", type(exc).__name__)
            return
        try:
            # Pin the rules the artist is shown: a rules change while the
            # question is open must not let Allow authorize the new rules.
            scope = access.capture_scope()
            key = connection.provider.resolve_key()
            if not access.connect_consent_needed(connection.spec, key=key, facts=connection.facts):
                policy = access.load_policy()
                if policy.error:
                    # Unreadable rules read as Local only, but the switch is
                    # disabled then: name the real problem, not the switch.
                    self._chat.append_system_message(policy.error)
                elif policy.mode == "local_only" and connection.facts.location != "Local":
                    self._chat.append_system_message(
                        "Local only is on, so this model will not receive project content. "
                        "Turn Local only off in More to use it.")
                return
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle("Allow this model for this session?")
            box.setTextFormat(Qt.PlainText)
            box.setText(connection.facts.description)
            box.setInformativeText(
                "Your prompts, conversation, scene context, recalled memory, tool results and images supplied by "
                "tools can be sent to this service, including while tools run.\n\n"
                "Saved memory stays on this computer. Recalled contents may be sent.\n\n"
                "Allow now and SYNAPSE will not ask again for this exact connection until Houdini exits, "
                "the project rules change, or you revoke it in More. Choose Ask each task to be asked before "
                "every task instead.\n\n"
                "Background requests need separate Project rules. "
                "External MCP clients manage their own model connections.")
            session = box.addButton("Allow for this session", QtWidgets.QMessageBox.AcceptRole)
            later = box.addButton("Ask each task", QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(later)
            box.setEscapeButton(later)
            box.exec() if hasattr(box, "exec") else box.exec_()
            clicked = box.clickedButton()
            box.deleteLater()
            if clicked is not session:
                return
            grant = access.issue_session_grant(connection.spec, key=key,
                facts=connection.facts, approved=True, scope=scope)
            grant.release()  # The session permission stays; this connect task sends nothing.
            _refresh_session_permission_views()
            self._chat.append_system_message(
                "Allowed for this session: %s. Revoke it any time in More." % connection.spec.identity)
        except access.ModelAccessDenied as exc:
            self._chat.append_system_message(str(exc))
        finally:
            connection.release()

    def _local_only_state(self):
        """(checked, enabled, tooltip) for the Local only switch, read from the rules file."""
        from synapse import model_access as access
        try:
            policy = access.load_policy()
        except access.ModelAccessDenied as exc:
            return True, False, str(exc)
        if policy.error:
            return True, False, policy.error
        return (policy.mode == "local_only", True,
                "Send project content only to models checked as running on this computer. "
                "Saved in the selected Project rules. A SYNAPSE request rule, not a firewall.")

    def _set_local_only(self, enabled):
        from synapse import model_access as access
        try:
            saved = access.set_local_only(bool(enabled))
        except (access.ModelAccessDenied, ValueError) as exc:
            self._chat.append_system_message(str(exc))
            return
        _refresh_session_permission_views()
        self._refresh_engine_selector()
        if enabled:
            self._chat.append_system_message(
                "Local only is on. SYNAPSE sends project content only to models checked as running "
                "on this computer. Session model permissions ended.")
            notice = access.forgotten_keys_notice(getattr(saved, "keys_forgotten", 0))
            if notice:
                self._chat.append_system_message(notice)
        else:
            self._chat.append_system_message(
                "Local only is off. Session model permissions ended. SYNAPSE asks before sending project content "
                "to another service, unless Project rules already allow that model.")

    def _allow_connection(self, connection):
        from synapse import model_access as access
        provider = connection.provider
        scope = getattr(provider, "_model_scope", None) or access.capture_scope()
        provider._model_scope = scope
        provider._connection_facts = connection.facts
        key = provider.resolve_key()
        try:
            permission = access.require_access(connection.spec, key=key, facts=connection.facts, scope=scope)
        except access.ModelAccessDenied:
            policy = access.load_policy()
            if policy.error or policy.mode == "local_only" or not scope.active:
                raise
            permission = None
        if permission:
            provider._model_grant = access.issue_task_grant(connection.spec, key=key,
                facts=connection.facts, approved=True, scope=scope)
            return True
        session_grant = access.session_task_grant(connection.spec, key=key,
            facts=connection.facts, scope=scope)
        if session_grant is not None:
            provider._model_grant = session_grant
            return True
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Allow this model connection?")
        box.setTextFormat(Qt.PlainText)
        box.setText(connection.facts.description)
        box.setInformativeText(
            "Your prompts, conversation, scene context, recalled memory, tool results and images supplied by "
            "tools can be sent to this service, including while tools run.\n\n"
            "Saved memory stays on this computer. Recalled contents may be sent.\n\n"
            "Allow one task, or allow follow-up panel tasks with this exact connection and selected project "
            "rules until Houdini exits. Session permission stays in memory. Revoke it any time in More.\n\n"
            "Changing project rules requires fresh permission. Background requests need separate Project rules. "
            "External MCP clients manage their own model connections.")
        allow = box.addButton("Allow this task", QtWidgets.QMessageBox.AcceptRole)
        session = box.addButton("Allow for this session", QtWidgets.QMessageBox.AcceptRole)
        cancel = box.addButton("Keep editing", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec() if hasattr(box, "exec") else box.exec_()
        clicked = box.clickedButton()
        box.deleteLater()
        if clicked is not allow and clicked is not session:
            scope.active = False
            return False
        if clicked is session:
            provider._model_grant = access.issue_session_grant(connection.spec, key=key,
                facts=connection.facts, approved=True, scope=scope)
            _refresh_session_permission_views()
        else:
            provider._model_grant = access.issue_task_grant(connection.spec, key=key,
                facts=connection.facts, approved=True, scope=scope)
        return True

    def _refresh_session_permission(self, connection=None):
        """Display permission for the shown recipient; never approve from a read."""
        button = getattr(self, "_session_permission_btn", None)
        if button is None:
            return
        temporary = None
        try:
            from synapse import model_access as access
            if connection is None:
                connection = getattr(self, "_task_connection", None)
            if connection is None:
                temporary = connection = self._prepare_connection()
            # A running task can retain an older class generation after another
            # panel opens. Normalize only this display identity, never its grant.
            shown_spec = access.ConnectionSpec(connection.spec.provider,
                connection.spec.model, connection.spec.endpoint)
            allowed = access.has_session_approval(shown_spec,
                key=connection.provider.resolve_key())
            button.setVisible(allowed)
            if allowed:
                button.setToolTip(
                    connection.facts.description + "\n\nAllowed for this Houdini session under the selected project rules. "
                    "Click to revoke all session model permissions in every open SYNAPSE panel. "
                    "Requests already sent may finish. Saved Project rules are separate.")
        except Exception:
            button.hide()
        finally:
            if temporary is not None:
                temporary.release()

    def _revoke_session_approvals(self):
        from synapse import model_access as access
        access.revoke_session_approvals()
        _refresh_session_permission_views()
        self._chat.append_system_message(
            "Session model permissions revoked for all SYNAPSE panels. "
            "The next request needs permission unless saved Project rules allow it. "
            "Requests already sent may finish.")

    def _check_local_at_send(self, connection):
        """Check a service on this machine before the task, when its last check
        is not fresh, so the route line, the permission step and the location
        chip start from evidence instead of "Unverified" (Joe, 2026-12-06).

        The same bounded metadata check Connect models runs: the model list,
        then the model's details (/props for llama.cpp, /api/show for Ollama).
        No prompt, no project content. Loopback only: a remote service is
        checked only when the artist asks (Connect models), and its permission
        step is unchanged. A cloud model reached through Ollama is remote too.
        A failed check changes nothing, except that a server that is not
        running stops the send with a ValueError that says so (and how to
        start it).

        It runs on the panel's thread, so it is held to the services that give
        Local evidence, each request has a short limit, and a failed check is
        not repeated for CHECK_TTL_S: a local server that gives no usable
        answer costs one pause of a few seconds, not one per send.
        """
        import time as _time
        from synapse.panel import connections as cn
        facts = connection.facts
        spec = connection.spec
        if (facts.fresh() or spec.provider not in (*cn._LLAMA_PROPS_PROVIDERS, "ollama")
                or not cn.is_loopback(spec.endpoint) or facts.location == "Cloud relay"):
            return connection
        failed = getattr(self, "_local_check_failed", None)
        if failed is None:
            failed = self._local_check_failed = {}
        last = failed.get(spec)
        if last is not None and 0 <= _time.time() - last <= cn.CHECK_TTL_S:
            return connection
        try:
            checked = cn.check_connection(spec, connection.provider.resolve_key())
        except Exception as exc:  # noqa: BLE001 -- the task goes ahead unchecked, as before
            logger.debug("local check at send failed: %s", exc)
            failed[spec] = _time.time()
            return connection
        if not checked.ok and getattr(checked, "unreachable", False):
            # The server is not running: stop here with the reason instead of
            # an Allow prompt or a Local only refusal for a stale check. Not
            # remembered, so the Send after the artist starts it checks again.
            from synapse.model_access import server_down_message
            raise ValueError(server_down_message(spec.endpoint, spec.provider))
        if not (checked.ok and checked.facts is not None):
            failed[spec] = _time.time()
        if checked.ok and checked.facts is not None and checked.facts.spec == connection.spec:
            failed.pop(spec, None)
            self._connection_facts[connection.spec] = checked.facts
            connection.facts = checked.facts
        return connection

    def _route_connection(self, connection, text):
        from synapse.panel.model_routing import choose_route
        from synapse.panel import settings as pset, connections as cn
        from synapse.panel.providers.registry import build_provider
        settings = pset.load_settings()
        decision = choose_route(connection.facts, tuple(self._connection_facts.values()),
            mode=settings.get("routing_mode", "chosen_model"),
            need=settings.get("task_need", "conversation"),
            # BP9-WORKER: route on the roster the worker will actually send.
            tools=(get_anthropic_tools_for_worker()
                   if get_anthropic_tools_for_worker else None),
            messages=self._messages + [{"role": "user", "content": text}])
        if not decision.ok:
            raise ValueError(decision.reason)
        if decision.facts.spec != connection.spec:
            target = decision.facts
            provider = build_provider(target.spec.provider, model=target.spec.model)
            if cn.provider_spec(provider) != target.spec:
                raise ValueError("The local service changed. Check the model again before using it.")
            key = cn.key_for(provider, self._session_keys)
            replacement = cn.bind_provider(provider, key=key, facts=target)
            if replacement.spec != target.spec:
                replacement.release()
                raise ValueError("The local service changed while connecting. Check the model again before using it.")
            connection.release()
            connection = replacement
        connection.provider._automatic_requirements = decision.requirements if decision.automatic else None
        connection.provider._route_reason = decision.reason
        return connection

    # A tool is credited as a change when its name carries one of these.
    # "trail" and "assemble" joined on 10/2: synapse_spatial_trail writes a
    # node and matched none, so a turn that drew the path showed no receipt and
    # no REVERT (the D6 GUI test); synapse_solaris_assemble_chain had the same
    # gap. tests/panel/test_turn_receipt_credit.py pins every builder the
    # worker may call against this list. It is still a name heuristic: other
    # changing tools go uncredited, and crediting from the undo stack instead
    # of from names is the fix that is not made here.
    # "add_explode" joined on 11/27 with synapse_add_explode_control, which
    # writes a node and matched none. It is that narrow on purpose: a bare
    # "add" would also credit tools that write memory, not the scene.
    # "light_by_role" joined on 12/05 with synapse_light_by_role, which builds
    # lights, boxes and a sticky and matched none. "place_": the camera and the light
    # that SYNAPSE places.
    _MUTATORS = ("create", "set_", "assign", "build", "wire", "connect",
                 "render", "author", "delete", "apply", "configure",
                 "trail", "assemble", "add_explode", "light_by_role", "place_")

    def _turn_evidence(self):
        """(credit, flags, paths) from what the turn actually did.

        P2. The result surface could always RENDER these; nothing produced them.
        The P1 census measured it: set_credit / set_flags / set_paths /
        set_render / show_result had ZERO product callers, so the panel drew a
        result it never populated — and `set_credit`'s one caller passed a
        ROUTED row, which its DECISION filter drops. A credit it could never
        earn.

        Law 3: this reports what HAPPENED. A failed tool becomes a `fail` flag,
        not a missing row, and an empty turn returns empty rather than inventing
        a decision.
        """
        tools = list(getattr(self, "_turn_tools", []) or [])
        if not tools:
            return [], [], []

        credit, flags, paths = [], [], []
        seen = set()
        for name, verb, detail in tools:
            # A warn row (ran, reported misses) is a HOT_SOFT flag, never a credit.
            status = verb if verb in ("ok", "warn") else "fail"
            flags.append((status, name if not detail else "%s — %s" % (name, str(detail)[:70])))

            # DECISION rows: only for tools that CHANGED something, and only
            # when they succeeded. A mutation that failed is a flag, not a credit.
            low = name.lower()
            if status == "ok" and _changes_scene(name, self._MUTATORS):
                credit.append(("DECISION", name, str(detail or "")[:90]))

            # Node paths the turn touched, in order, de-duplicated.
            for tok in str(detail or "").split():
                if tok.startswith("/") and len(tok) > 1 and tok not in seen:
                    seen.add(tok)
                    paths.append(tok)

        return credit, flags, paths[:12]

    def _populate_review(self):
        """On 'done', fill the Work done sub-state with what we can: a taut
        verdict from the last reply, the SIGNED authorship line, and provenance
        from the routing_log (best-effort). All display-only.

        P2: also credits what the turn DID — the five setters that had no
        product caller until now.
        """
        from synapse.panel.recall_card import latest_recall_result, this_turn
        self._display_recall_result(latest_recall_result(this_turn(getattr(self, "_messages", ()))))
        rf = getattr(self, "_review_face", None)
        if rf is None:
            return
        text = "".join(getattr(self, "_stream_buf", []) or []).strip()
        if text:
            verdict = text.split("\n", 1)[0].strip()
            if len(verdict) > 140:
                verdict = verdict[:137] + "…"
            rf.set_verdict(verdict)
        rf.set_signed(self._author_token())

        # P2 — the missing half. Best-effort and never fatal: a panel that
        # cannot draw its credit must still show the verdict.
        try:
            credit, flags, paths = self._turn_evidence()
            if credit:
                rf.set_credit(credit)
            if flags:
                rf.set_flags(flags)
            if paths:
                rf.set_paths(paths)
        except Exception:
            pass

        rf.refresh_provenance()

    def _on_render_receipt(self, event):
        """The RETINA T0 receipt, computed off the Qt thread by the worker
        (``render_receipt`` signal → here on the main thread). ``event`` is the
        perception-event envelope, or ``None`` for a render with no perception
        wired. Surface it in the Review face — this is the real render receipt
        that replaces the retired hardwired BL-007 flag."""
        # An answer still on its way belongs to the render before this one.
        self._render_check_latest, self._render_receipt_event = None, event
        rf = getattr(self, "_review_face", None)
        if rf is None:
            return
        try:
            rf.set_receipt(event)
        except Exception:
            pass

    def _on_render_check_due(self, check):
        """A render finished and the firefly check is set up: run it off the Qt
        thread. The answer comes back through ``_render_check_done``. A render it
        cannot read says why in the chat."""
        if check.get("line"):
            self._chat.append_system_message(check["line"])
            keep = getattr(self, "_keep_panel_line", None)
            if keep is not None:
                keep(check["line"])
            return
        from synapse.panel.render_check import RenderChecker
        checker = getattr(self, "_render_checker", None)
        if checker is None:
            self._render_check_done.connect(self._on_render_check_done)
            checker = self._render_checker = RenderChecker(self._render_check_done.emit)
        self._render_check_latest = check
        checker.submit(check)

    def _on_render_check_done(self, record):
        """Say the answer in the chat and add it to the receipt as one more check
        row, unless a newer render's receipt is up by now. The badge stays the
        receipt's own verdict."""
        from synapse.panel.render_check import with_answer
        latest = getattr(self, "_render_check_latest", None) or {}
        if any(record.get(k) != latest.get(k) for k in ("product", "render")):
            return
        keep = getattr(self, "_keep_panel_line", None)
        for line in (record["text"] + ".", *record.get("sight", ())):   # then against the last render like it
            self._chat.append_system_message(line)
            if keep is not None:
                keep(line)
        rf = getattr(self, "_review_face", None)
        if rf is not None:
            rf.set_receipt(with_answer(self._render_receipt_event, record))

    def _on_integrity(self, summary):
        """The session IntegrityBlock roll-up (fidelity/verified/violations),
        emitted by the worker after each tracked result. Paint it in the Work
        face's telemetry cluster — the "what changed" window that closes the
        core guarantee's visibility gap (audit A.2.2). Best-effort; the empty
        state is honest SLATE, never a fabricated green."""
        wf = getattr(self, "_work_face", None)
        if wf is None:
            return
        try:
            wf.set_integrity(summary)
        except Exception:
            pass

    def _on_accept(self):
        try:
            self._chat.append_system_message("Accepted — keeping the result.")
        except Exception:
            pass
        self._set_face("direct")            # v9.1 · hand back to the conversation

    def _on_revert(self, operation=""):
        """Reject stale receipt, review and operation-card signals. Never send a turn."""
        from synapse.core.manual_history import GUIDANCE
        message = "REVERT refused. Nothing was changed. " + GUIDANCE
        if getattr(self, "_turn_revert_held", False) is True:
            message = "Edit unconfirmed. Inspect the scene and Houdini's Undo history. " + GUIDANCE
        try:
            self._chat.append_system_message(message)
        except Exception as exc:  # a stale widget must still stop here
            logger.debug("Manual Undo guidance not shown: %s", exc)
        return False

    def _on_commit(self):
        # PUX-03: no commit path exists yet. This raises no gate and writes
        # nothing (the panel never writes /stage itself), so the chat line says
        # exactly that instead of claiming a consent gate it never raises.
        try:
            self._chat.append_system_message(
                "Commit to /stage is not available from the panel yet — "
                "nothing was written to /stage.")
        except Exception:
            pass
        # The artist is already in Work's done sub-state (they clicked Commit).
        # Keep it forward — never spawn or switch tabs.
        self._set_work_substate("done")

    def _on_open_render(self):
        # D1 (panel finishing harness) — render-view surface is an OPEN ITEM.
        # Surfacing Houdini's existing Render View needs the hou.ui pane chain
        # (hou.ui.curDesktop().paneTabOfType(hou.paneTabType.IPRViewer)
        # .setIsCurrentTab()). hou.ui is absent from the headless H21.0.671
        # symbol table (unconfirmable) and the live bridge was unavailable, so
        # per phantom-API discipline this stays a clean, feature-detected no-op
        # rather than guess the hou.ui chain. Same-pane law holds trivially: it
        # never switches a face and never spawns a pane.
        try:
            import hou  # noqa: F401 — headless → ImportError → silent no-op
        except Exception:
            return
        # Confirmed-API render-view surface intentionally NOT written (D1 halt).
        return

    def _build_hda_form(self):
        """Native-designsystem describe→build flow (the build runs through the
        agent's houdini_hda_package tool, so it reuses the proven runtime)."""
        page = self._section()
        lay = QtWidgets.QVBoxLayout(page)
        lay.addWidget(c.label("Describe the HDA you want", role="title"))
        self._hda_prompt = QtWidgets.QTextEdit()
        self._hda_prompt.setObjectName("DsInput")
        self._hda_prompt.setAcceptRichText(False)
        self._hda_prompt.setPlaceholderText(
            "e.g. a scatter tool with density control · a 3-point light rig · "
            "a Karma draft/preview/production setup"
        )
        self._hda_prompt.setMinimumHeight(110)
        lay.addWidget(self._hda_prompt)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(c.label("Context", role="caption"))
        self._hda_ctx = QtWidgets.QComboBox()
        self._hda_ctx.addItems(["SOP", "LOP", "DOP", "COP", "TOP"])
        row.addWidget(self._hda_ctx)
        self._hda_help = QtWidgets.QCheckBox("Include help text")
        self._hda_help.setObjectName("DsHdaOption")   # the SWEEP_B option rule (target floor)
        self._hda_help.setToolTip("Also asks the model for help text.")
        self._hda_help.setChecked(True)
        row.addWidget(self._hda_help)
        row.addStretch(1)
        lay.addLayout(row)
        gen = c.Button("Generate HDA", variant="primary")
        gen.clicked.connect(self._on_build_hda)
        from synapse.panel import bubbles as _bubbles
        _bubbles.set_bubble(gen, self._hda_bubble_text)
        lay.addWidget(gen)
        # Back to the conversation — Build HDA is an inner view of Direct, and
        # without an explicit way out it reads as a dead-end (artist feedback).
        back = c.Button("Main menu", variant="secondary")
        back.setToolTip("Back to the conversation")
        back.clicked.connect(lambda: self._set_direct_view("chat"))
        lay.addWidget(back)
        lay.addStretch(1)
        return page

    def _set_direct_view(self, view):
        """Toggle Direct's inner surface: the chat (0), the Build-HDA form (1) or
        the setup list (2, made by _open_recipes).
        Build HDA is no longer a top-level face — it lives inside Direct (⌘K too)."""
        if hasattr(self, "_converse_stack"):
            self._converse_stack.setCurrentIndex({"hda": 1, "recipes": 2}.get(view, 0))
            if getattr(self, "_no_room_for", None):
                self._fit_composer_to_pane()
        self._set_face("direct")   # the HDA form lives on the Direct surface

    # ------------------------------------------------------- tab controller
    def _set_face(self, face, manual=True):
        """Bring an internal face forward. Callers: compatibility navigation, the idle
        default, and the consent AUTO-SURFACE (a raised gate → Work, then
        accept → back; v9.1). Quiet agent state (busy / tool status) never
        calls this — it drives the Work sub-state + rail mark. ``manual`` is
        accepted for call-site compatibility and otherwise unused."""
        # An old integration restoring TOKEN must land on a usable composer.
        # Panel settings have no persisted face key; this also covers legacy
        # callers that retained their choice outside those settings.
        if face == "token":
            face = "direct"
        if not hasattr(self, "_faces") or face not in self._FACE_INDEX:
            return
        self._faces.setCurrentIndex(self._FACE_INDEX[face])
        self._current_face = face
        for f, pill in getattr(self, "_face_pills", {}).items():
            pill.setProperty("active", f == face)
            c.repolish(pill)

    def _on_build_hda(self):
        prompt = self._hda_prompt.toPlainText().strip()
        if not prompt:
            return
        ctx = self._hda_ctx.currentText()
        helptxt = " Include help text." if self._hda_help.isChecked() else ""
        if self._send(
            "Build a %s HDA: %s. Use the houdini_hda_package tool, then show me "
            "the node path and the promoted parameters.%s" % (ctx, prompt, helptxt), to_model=True
        ):
            self._hda_prompt.clear()
            self._set_direct_view("chat")

    def _set_thinking(self, on):
        """Delegate the thinking pulse to the Work face (Mile 4)."""
        if not on:
            getattr(self, "_end_waiting", lambda: None)()     # first words, finished, failed: every way a turn ends
        wf = getattr(self, "_work_face", None)
        if wf is not None:
            wf.set_thinking(on)

    def _update_health(self):
        """Timer-driven: poll the bridge, persist recommendations + run the
        meta-recursion analyzer, paint the infographic. Best-effort — a missing
        bridge or shared/ just yields the 'awaiting telemetry' empty state."""
        wf = getattr(self, "_work_face", None)
        if wf is None or agent_health is None:
            return
        try:
            data = agent_health.poll_agent_health()
        except Exception:
            data = None
        wf.set_health(data)

    def _verb(self, text, on_click, tone=None):
        """A type-set action — mono, no pill chrome (Mile 3). Styled by the
        canonical QPushButton#DsVerb QSS rule (Mile 7 finalized it); ``tone`` ∈
        {None, 'ok', 'hot', 'accent'} selects the semantic color via property."""
        btn = QtWidgets.QPushButton(text)
        btn.setObjectName("DsVerb")
        # One type applier per widget (RULING-4c): no rhythm_role="label" here.
        # L5-17: verbs carry the tab pills' tracking (same LABEL role, mono)
        # so they read as chrome siblings of CHAT/TOKEN, not body text.
        # PNL-L4 (ruling R2-A1): verbs are words (Commands, Render, Doctor), so
        # they follow CHAT/TOKEN onto sans at the label rung. Still one applier
        # per widget, still the same LABEL tracking - only the face changes.
        c.apply_font_role(btn, "label", self._chrome_scale)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFlat(True)
        if tone:
            btn.setProperty("tone", tone)
        btn.clicked.connect(on_click)
        return btn

    def _build_input(self):
        w = self._section()
        # bc-wave BC-4: the composer is a flush `stack` - grip / input row /
        # legend at 4/6/3 - one beat on the grid, no hand-added spacer.
        w.setProperty("rhythm_role", "stack")
        col = QtWidgets.QVBoxLayout(w)
        self._input = _GrowingInput(on_height_change=self._fit_composer_to_pane)
        self._input.setAccessibleName("Message to SYNAPSE")
        self._input.setAccessibleDescription("Ask SYNAPSE. Type / on an empty message to browse commands. Enter sends; Shift+Enter adds a newline.")
        # Aa scales document text; the inherited root sheet owns the chrome.
        self._set_prompt_font(self._input, self._font_scale)
        self._input.submitted.connect(self._on_submit)
        self._input.textChanged.connect(self._dismiss_welcome_on_draft)
        self._input.textChanged.connect(self._hint_answered)
        self._input.slash.connect(self._open_palette)   # "/" → command palette
        # L5-22: a released grip-drag is the artist's answer — remember it
        self._input.height_committed.connect(self._persist_composer_height)
        col.addWidget(_InputResizeGrip(self._input, scale=self._chrome_scale))
        # Actions sit inside one full-width field. Text reserves the complete
        # Send/Stop band; none of these controls scrolls with the draft.
        attach = c.Button("", variant="ghost")
        set_as_word(attach, self._chrome_scale)
        icon_px = t.scaled(t.GLYPH_SM, self._chrome_scale)
        attach.setIcon(_attachment_icon(icon_px))
        attach.setIconSize(QtCore.QSize(icon_px, icon_px))
        attach.setToolTip("Attach image / file as context")
        attach.setAccessibleName("Attach image or file")
        attach.clicked.connect(self._on_attach)
        self._attach_btn = attach
        # v9 comp: SEND rides bottom-right INSIDE the composer (the attr name
        # `_send_btn` is load-bearing — the clip audit finds it by name).
        self._send_btn = QtWidgets.QPushButton("Send")
        self._send_btn.setObjectName("DsSend")
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setFont(fontload.tracked_font(
            "BODY", t.SIZE_UI, scale=self._chrome_scale, weight=500))
        self._send_btn.clicked.connect(self._on_submit)
        from synapse.panel import bubbles as _bubbles
        _bubbles.set_bubble(self._send_btn, self._send_bubble_text)
        col.addWidget(self._input)
        self._commands_btn = c.Button("Commands", variant="ghost")
        # PNL-L3A: the '/' telling moved back to the placeholder (the
        # control that answers it), so the tooltip names the key only -
        # the composer still tells '/' exactly once (BC-4).
        self._commands_btn.setToolTip("Browse commands · Ctrl+K")
        self._commands_btn.clicked.connect(self._open_palette)
        set_as_word(self._commands_btn, self._chrome_scale)
        # CRIT.md 2026-09-15 (USE · copy as design): the footer says what the
        # artist gets, in the host's vocabulary. "Recipes" is not Houdini's
        # word for a saved network, and "Events" named the subsystem while its
        # own tooltip already said updates.
        self._recipes_btn = c.Button("Networks", variant="ghost")
        self._recipes_btn.setAccessibleName("Saved networks")
        self._recipes_btn.setToolTip("Saved networks · save, tag and reuse local Solaris networks")
        self._recipes_btn.clicked.connect(self._open_saved_recipes)
        # The scene verbs act with no conversation turn, one word each. Joe, 2026-12-06: Spatial
        # left the row ("seems unnecessary"); /spatial and the model's own
        # trail tool still run it (_on_spatial, _run_spatial).
        #
        # Identify (BP11-IDSURF) moved here from the rail: a zero-token bubble
        # under each selected node from exact local sources. Disabled with a
        # reason when nothing is selected (_refresh_identify_enabled, driven by
        # the selection callback).
        self._identify_btn = c.Button("Identify", variant="ghost")
        self._identify_btn.setAccessibleName("Identify selected nodes")
        self._identify_btn.clicked.connect(self._on_identify)
        # Flow lays out the selection, or SYNAPSE's own nodes, in the remembered
        # direction; its menu switches the direction (panel/flow_button.py).
        from synapse.panel.flow_button import FlowButton, FlowController
        self._flow_btn = FlowButton(scale=self._chrome_scale)
        self._flow_btn.setAccessibleName("Flow: lay out nodes")
        self._flow_btn.setAccessibleDescription("Press Down for the direction menu.")
        self._flow = FlowController(
            self._flow_btn, lambda text: self._chat.append_system_message(text),
            scale=self._chrome_scale)
        # Sight switches the viewport look on and off (panel/sight_button.py).
        from synapse.panel.sight_button import SightButton, SightController
        self._sight_btn = SightButton(scale=self._chrome_scale)
        self._sight_switch = SightController(
            self._sight_btn, lambda text: self._chat.append_system_message(text),
            launch=lambda work: (getattr(self, "_spatial_launch", None) or _spatial_launch_default)(work),
            on_main=lambda fn: (getattr(self, "_spatial_run_on_main", None) or _identify_run_on_main_default)(fn))
        # Render (Joe, 9/30) opens the same render workspace as Commands ->
        # Open the render workspace.
        self._render_btn = c.Button("Render", variant="ghost")
        self._render_btn.setToolTip("Prepare a saved scene, render with TOPs and return to recent jobs")
        self._render_btn.clicked.connect(self._open_render_workspace)
        # Build opens the list of Solaris setups SYNAPSE builds itself.
        from synapse.scene_recipes.surface import enabled as _recipes_on
        self._build_btn = None
        if _recipes_on():
            self._build_btn = c.Button("Build", variant="ghost")
            self._build_btn.setAccessibleName("Build a Solaris setup")
            self._build_btn.setToolTip("Pick a light rig, camera, Karma settings, material or SOP "
                                       "import. SYNAPSE builds it and checks it. No model request.")
            self._build_btn.clicked.connect(self._open_recipes)
        # The order follows the work: start from a setup or a kept network, tidy it, read it,
        # watch it, render it.
        self._inset_footer = FooterViewport(
            [button for button in (self._build_btn, self._recipes_btn, self._flow_btn, self._identify_btn,
                                   self._sight_btn, self._render_btn) if button is not None],
            scale=self._chrome_scale)
        self._input.attach_send(self._send_btn, attach, self._stop_btn, self._commands_btn,
                                self._inset_footer, self._chrome_scale)
        self._input.offers.chosen.connect(self._send)
        self._refresh_identify_enabled()
        for button in (attach, self._commands_btn, self._send_btn, *self._inset_footer.controls):
            button.clicked.connect(self._dismiss_welcome)
            if button is not self._send_btn:
                button.clicked.connect(self._pressed)
        self._stop_btn.clicked.connect(self._pressed)
        # CRIT.md 2026-09-15 #18 (P8 · dead weight): the "Session · Revoke"
        # ghost is deleted. It was built hidden and duplicated the overflow's
        # "Revoke session model permissions" (:2702), which owns the action.
        # The view stays registered: _refresh_session_permission() already
        # guards on the absent button (getattr -> None) and no-ops, so the
        # cross-view refresh keeps working the day another surface wants it.
        _SESSION_PERMISSION_VIEWS.add(self)
        # Expire display evidence without probing or sending any network traffic.
        self._location_timer = QTimer(self)
        self._location_timer.setInterval(30000)
        self._location_timer.timeout.connect(self._refresh_engine_selector)
        self._location_timer.start()
        QTimer.singleShot(0, self._refresh_engine_selector)
        return w

    def _bring_box_back(self, by):
        """A guard, not a repair. Once, in a real Houdini window, the prompt box was deleted with Send, Stop
        and the footer, and what deleted it isn't known. The panel makes it again, with the draft."""
        old = self._input
        if _still_there(old):
            return
        logger.warning("The prompt box was deleted, so the panel makes it again with its text. "
                       "This was running when it went: %s", by)
        self._location_timer.stop()             # _build_input starts its own
        self._location_timer.deleteLater()
        self._no_room_for = [part for part in getattr(self, "_no_room_for", ()) if _still_there(part)]
        page = self._consent_slot.parentWidget()
        self._make_stop(page)
        self._composer = self._build_input()
        self._composer.destroyed.connect(partial(_box_deleted, weakref.ref(self)))
        page.layout().addWidget(self._composer)
        self._recompose(self._layout_profile)   # the spacing of the other parts, and Stop's own rule
        inp = self._input
        if old._height_settled:
            inp.settle_height(old._user_h)
        inp.offers.set_offers(old.offers._offers, old.offers._scene)
        inp.order_tabs()
        inp.setPlainText(old.draft)
        inp.moveCursor(QtGui.QTextCursor.MoveOperation.End)
        busy = bool(self._was_busy)
        self._send_btn.setEnabled(not busy)
        self._stop_btn.setEnabled(busy and not getattr(self, "_stopping", False))
        self._composer.setVisible(self._recipe_picker is None
                                  or self._converse_stack.currentWidget() is not self._recipe_picker)
        self._sync_offers()
        self._refresh_engine_selector()         # what the empty box says, and the header
        self._render_state()                    # the header's ring presses the new Stop
        self._fit_composer_to_pane()
        if self.isActiveWindow() and QtWidgets.QApplication.focusWidget() is None:
            inp.setFocus()

    def _sync_offers(self):
        """The box offers its first steps while the conversation is empty."""
        offers = getattr(getattr(self, "_input", None), "offers", None)
        empty = self._chat.document().isEmpty()
        if offers is not None and offers.on != empty:
            offers.on = empty
            self._input._place_offers()

    def _pressed(self, *_args):
        """A button came between a question and its answer, so a later yes is not for it."""
        from synapse.panel import prompt_drive
        prompt_drive.went_on(self)

    def _dismiss_welcome(self, *_args):
        dismiss = getattr(self._chat, "dismiss_invitation", None)
        if dismiss is not None:
            dismiss()

    def _dismiss_welcome_on_draft(self):
        if self._input.toPlainText():
            self._dismiss_welcome()

    def _open_doctor(self):
        from synapse.panel.doctor_dialog import DoctorDialog
        dialog = getattr(self, "_doctor_dialog", None)
        if dialog is None:
            dialog = DoctorDialog(self)
            self._doctor_dialog = dialog
        already_visible = dialog.isVisible()
        dialog.show()
        dialog.raise_()
        if not already_visible:
            dialog.run_check()

    def _open_connection_details(self):
        from synapse.panel.connection_details import ConnectionDetailsDialog
        dialog = getattr(self, "_connection_details_dialog", None)
        if dialog is None:
            dialog = ConnectionDetailsDialog(self)
            self._connection_details_dialog = dialog
        dialog.set_details(getattr(self, "_model_connection_detail", "Connection details are not available yet."))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_attach(self):
        """Add context, or review the pending context before the next send."""
        if not self._pending_context:
            self._choose_attachments()
            return
        from synapse.panel.designsystem import submenus
        menu = c.ModelMenu(self, title="Attachments for next message", scale=self._chrome_scale)
        menu.addAction("Add files…", self._choose_attachments)
        menu.addSeparator()
        for path in self._pending_context:
            name = path.replace("\\", "/").rsplit("/", 1)[-1] or path
            action = menu.addAction("Remove " + name.replace("&", "&&"), partial(self._remove_attachment, path))
            action.setToolTip(path)
        submenus.prepare_menu(menu, self._chrome_scale)
        self._attachment_menu = menu
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self._attach_btn.mapToGlobal(QtCore.QPoint(0, self._attach_btn.height())))

    def _remove_attachment(self, path):
        if path in self._pending_context:
            self._pending_context.remove(path)
        self._sync_attachment_button()
        self._input.setFocus()

    def _sync_attachment_button(self):
        count = len(self._pending_context)
        button = self._attach_btn
        button.setProperty("pending_count", count)
        button.setText("Attach (%s)" % count if count else "Attach")
        button.setAccessibleName("Review %s attachments for next message" % count if count else "Attach image or file")
        button.setToolTip("Review or remove context for the next message:\n" + "\n".join(self._pending_context)
                          if count else "Attach image / file as context")
        self._input._place_send()

    def _choose_attachments(self):
        """Image-attach button — adds picked files to the next request's context
        (same path as a file drag-drop)."""
        try:
            paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
                self, "Attach images / files", "",
                "Images (*.png *.jpg *.jpeg *.exr *.tif *.tiff);;All files (*)"
            )
        except Exception:
            paths = []
        added = []
        for p in paths or []:
            if p and p not in self._pending_context:
                self._pending_context.append(p)
                added.append(p)
        if added:
            self._sync_attachment_button()
            try:
                self._chat.append_system_message("Attached: %s" % ", ".join(added))
            except Exception:
                pass
            self._input.setFocus()

    # ------------------------------------------------------------ behavior
    def _wire_gate(self):
        """GateWidget self-registers HumanGate callbacks; wiring it into the
        tree is what closes the consent gap (the legacy shipped panel never
        instantiated it). Mile 2 also taps its proposal relay so a raised gate
        brings the Review face forward — reversibility surfaces when it matters.
        """
        gate = getattr(self, "_gate", None)
        if gate is not None:
            try:
                # bc-wave BC-6b (direction C): consent cards land in the CHAT
                # consent slot - where the talking happens - and the slot
                # re-syncs on every card landing / decision. The Work-face
                # GateWidget keeps its fold header + integrity row.
                slot = getattr(self, "_consent_slot", None)
                if slot is not None:
                    gate.set_card_host(slot.layout(), self._sync_consent_slot)
            except Exception:
                logger.warning("consent slot host failed to wire", exc_info=True)
            try:
                # Legacy signals still receive a refusal. No decision is filed.
                gate.revert_requested.connect(self._on_gate_revert)
            except Exception:
                logger.warning("gate revert relay failed to wire", exc_info=True)
            try:
                gate._proposal_received.connect(self._on_gate_raised)
            except Exception:
                # Guarded, but never silent. If this relay fails to wire, a
                # raised consent gate stops bringing the Review face forward --
                # the artist is asked to approve something they are not shown.
                # The panel still starts (that is why the guard exists), but the
                # failure leaves a trail instead of vanishing (Law 3).
                #
                # WARNING, not debug, and the level is load-bearing: the panel's
                # own bootstrap calls ensure_file_logging(), which sets the
                # `synapse` logger to INFO. A debug record on this path is
                # therefore DISCARDED in every live session -- it would satisfy
                # a test that lowers the level and inform nobody in the field.
                # A degraded consent surface is not debug information anyway.
                logger.warning("gate proposal relay failed to wire", exc_info=True)

    def _on_gate_revert(self, proposal_id=""):
        """A stale card cannot request an Undo or settle a review."""
        self._on_revert()
        return False

    def _on_gate_raised(self, proposal):
        """An actionable gate proposal arrived → consent surfaces INLINE on the
        CHAT face (bc-wave BC-6b, direction C, Joe's ruling item 2): the card
        is already in the consent slot (GateWidget.set_card_host), so the view
        never moves - the artist decides where they were talking. Noisy INFORM
        is skipped. Work's done payoff is still readied (verdict + provenance)
        for the artist who goes looking; the rail sentence follows STATUS,
        never a gate. Quiet state (busy / tool status / a plain answer) never
        moved the view before and still does not.

        v9.1 (Option A) used to switch to the Work face here; G3 invariant #2
        (audit_panel.py) and tests/test_panel_faces.py::
        test_gate_raised_auto_surfaces_work pin that MECHANISM. The INTENT -
        consent must be seen; quiet state never moves the view - is met by
        the inline card; the one-line intent edit to the audit is a human
        edit (RULING_DIRECTION_BC.md escalation), so this commit is held
        behind it."""
        if isinstance(proposal, dict):
            level = proposal.get("level", "")
        else:
            level = getattr(proposal, "level", "")
        if level and level != "inform":
            self._populate_review()
            self._set_work_substate("done")
            self._sync_consent_slot()

    def _show_overflow(self):
        menu = self._build_overflow_menu()
        menu.exec(QtGui.QCursor.pos()) if hasattr(menu, "exec") else menu.exec_(QtGui.QCursor.pos())

    def _build_overflow_menu(self):
        """The overflow QMenu, built without exec so a test can read it.

        bc-wave (direction B): the chrome that left the composed panel at rest
        lives here - Build HDA (was a verb on the retired rail), the text-size
        pair (the 'Aa' verb duplicated them, F10), the halt controls (H3b).
        J4 (Joe's five): no Profile submenu - the profile switch left the UI;
        'Larger text / Default text' are the Aa font scale, not density."""
        menu = QtWidgets.QMenu(self)
        # A disabled item carries its reason as a tooltip (Local only).
        menu.setToolTipsVisible(True)
        menu.addAction("New conversation", self._new_conversation)
        menu.addAction("Copy conversation", self._copy_conversation)
        if getattr(self, "_status_compact", False):
            menu.addAction("Doctor", self._open_doctor)
        updates = menu.addAction(getattr(self, "_updates_label", "Updates"), self._open_notifications)
        updates.setToolTip(getattr(self, "_updates_tip", ""))
        menu.addAction("Connect models…", self._open_connections)
        menu.addAction("Where the model runs", self._open_connection_details)
        menu.addSeparator()
        footer = getattr(self, "_inset_footer", None)
        if footer is not None and footer.clipped():         # the dock is too low to show them all
            for button in footer.controls:
                act = menu.addAction(button.text().rstrip(":"), button.click)
                act.setEnabled(button.isEnabled())
                act.setToolTip(button.toolTip())
            menu.addSeparator()
        checked, enabled, tip = self._local_only_state()
        local_only = menu.addAction("Local only")
        local_only.setCheckable(True)
        local_only.setChecked(checked)
        local_only.setEnabled(enabled)
        local_only.setToolTip(tip)
        local_only.toggled.connect(self._set_local_only)
        menu.addAction("Revoke session model permissions", self._revoke_session_approvals)
        from synapse.panel import settings as _pset
        organise = menu.addAction(
            "Organise after each build (colours, boxes, notes)")
        organise.setCheckable(True)
        organise.setChecked(_pset.organise_builds())
        organise.setToolTip(
            "When a task made nodes, arrange them in Flow's direction, colour them by "
            "department, box each department with three or more nodes and add a note of how "
            "many it holds. Drawing or changing a box or a note is an undo step. The notes "
            "stay in your scene, and the model can read them when it looks at the scene.")
        organise.toggled.connect(self._set_organise_builds)
        # Build HDA: offered only where the model may use the tool the form asks for.
        from synapse.panel.worker_policy import is_tool_advertised_for_worker
        if is_tool_advertised_for_worker("houdini_hda_package"):
            menu.addAction("Build HDA…", lambda: self._set_direct_view("hda"))
        from synapse.scene_recipes.surface import enabled as _recipes_on
        if _recipes_on():
            menu.addAction("Build a Solaris setup…", self._open_recipes)
        menu.addAction("Saved lookdev suggestion…", self._open_lookdev_suggestion)
        menu.addAction("Selected network…", self._open_selection_inspector)
        from synapse.panel.worldlabs_dialog import open_worldlabs
        menu.addAction("World Labs import…", lambda: open_worldlabs(self))
        # BC-2: the rail's chrome reads here. Commands names the ACTUAL bound
        # key (the hidden owner's text is set from the QShortcut, never a
        # guess); Ground the corpus is checked once the store is built.
        # PNL-L3A (ruling R2-misc, "one registry, one name"): the surface is
        # called Commands everywhere - the footer button, the placeholder and
        # this action. 'Palette' was a third name for the same thing.
        # _palette_hint stays: it is this action's reader (its text comes from
        # the ACTUAL bound QShortcut, never a guess).
        key = getattr(self, "_palette_hint", None)
        key_txt = key.text() if key is not None else ""
        menu.addAction("Commands   %s" % key_txt if key_txt else "Commands",
                       self._open_palette)
        try:
            self._refresh_corpus_state()
        except Exception:
            pass
        corpus_act = menu.addAction("Ground the corpus", self._on_corpus)
        corpus_act.setCheckable(True)
        corpus_btn = getattr(self, "_corpus_btn", None)
        corpus_act.setChecked(bool(corpus_btn is not None
                                   and corpus_btn.text().endswith("\u2713")))
        corpus_act.setToolTip(corpus_btn.toolTip() if corpus_btn is not None else "")
        menu.addSeparator()
        # — engine switch (multi-provider). Display/telemetry only; the worker
        # for the NEXT message is built with the selected provider. —
        try:
            from synapse.panel.providers.registry import PROVIDER_IDS, PROVIDER_LABELS
            cur = getattr(self, "_provider_id", "claude")
            eng = menu.addMenu("Engine")
            for pid in PROVIDER_IDS:
                act = eng.addAction(PROVIDER_LABELS.get(pid, pid))
                act.setCheckable(True)
                act.setChecked(pid == cur)
                act.triggered.connect(lambda _=False, p=pid: self._set_provider(p))
        except Exception:
            pass
        # Health: the four strip cells (connection · memory · project · job)
        # as disabled facts, built from the same producer the strip used
        # (health_strip.build_cells over the last context facts + O(1)
        # in-process reads). Never the doctor, never a main-thread hold.
        try:
            from synapse.panel import health_strip as _hs
            conn, proj = getattr(self, "_health_facts", (_hs.UNMEASURED, _hs.UNMEASURED))
            health = menu.addMenu("Health")
            for cell in _hs.build_cells(_hs.gather_snapshot(connection=conn, project=proj)):
                fact = health.addAction("%s   %s" % (cell.label, cell.value))
                fact.setEnabled(False)
                if cell.reason:
                    fact.setToolTip(cell.reason)
        except Exception:
            pass
        menu.addSeparator()
        menu.addAction("Larger text", self._cycle_font_scale)
        menu.addAction("Default text", lambda: self._set_scale(self._chrome_scale))
        menu.addAction("Help", self._on_help)

        # ── H3b · interruption controls (R29 §2: the halt belongs in the
        # overflow, NOT in the rail competing with Stop). Stop aborts the agent
        # LOOP; these reach the WORK Houdini is already doing. Three different
        # verbs, three different consequences — never collapsed into one button.
        if DirectToolCall is not None:
            menu.addSeparator()
            node = self._node_to_cancel()

            # Cancel cook — state-gated exactly like Stop. An always-enabled
            # cancel with nothing to cancel is the same lie as a consent gate
            # that does not gate (R18).
            cook_act = menu.addAction(
                "Cancel cook  —  %s" % node if node else "Cancel cook")
            cook_act.setEnabled(bool(node))
            cook_act.triggered.connect(lambda *_a: self._on_cancel_cook(node))     # the one it names
            if not node:
                cook_act.setToolTip(
                    "No cooking node in flight. SYNAPSE only offers this when "
                    "it knows which node to cancel.")

            halt_act = menu.addAction("Emergency halt…")
            halt_act.triggered.connect(self._on_emergency_halt)
            halt_act.setToolTip(
                "Cancel PDG cooks under /tasks, /obj, /stage and /out and capture a session report. "
                "Does NOT stop background renders — those are reported back "
                "so you can stop them explicitly.")
        from synapse.panel.designsystem import submenus
        submenus.prepare_menu(menu, self._chrome_scale)
        return menu

    # ── H3b · cook cancel + emergency halt ──────────────────────────────
    # These are DISTINCT from _on_stop, which is unchanged and stays as
    # written: it aborts the agent loop cooperatively and refuses to claim
    # idle. Stop ends the conversation's work; these two reach into Houdini.

    def _run_direct_tool(self, tool_name, arguments, busy_text, done_key=None):
        """Fire one named tool off the UI thread and report what happened.

        Never claims success from the click. The header says what was
        requested; the result message says what the server actually did.
        """
        if DirectToolCall is None:
            self._chat.append_system_message(
                "That control isn't available — the direct-tool transport "
                "didn't load.")
            return
        live = self._direct_calls.get(tool_name)
        if live is not None and live.isRunning():
            # DirectToolCall's contract is "exactly one fires -- a control
            # that can silently do neither is a control the artist cannot
            # trust." Returning here fires NEITHER signal, so this branch
            # has to announce itself. The header cannot do it alone:
            # "Still <verb>..." reads as in progress, which is the R18
            # defect -- an affordance implying a safety action it did not
            # perform. Nothing was dispatched; say so where the artist reads.
            self._set_header("working", "Still %s…" % busy_text)
            self._chat.append_system_message(
                "We didn't send that — %s is still running. Nothing new "
                "was dispatched, so nothing changed." % busy_text)
            return
        self._set_header("working", "%s…" % busy_text)
        call = DirectToolCall(tool_name, arguments, parent=self)
        call.finished_ok.connect(
            lambda res: self._on_direct_tool_done(tool_name, res, done_key))
        call.failed.connect(lambda msg: self._on_direct_tool_failed(tool_name, msg))
        self._direct_calls[tool_name] = call
        call.start()

    def _display_recall_result(self, result):
        """Show what was remembered. Nothing found, only reference articles, or an answer nobody
        can read leave the card off the screen."""
        card = getattr(self, "_recall_card", None)
        if card is None:
            return
        from synapse.panel.recall_card import worth_showing
        if result is None or not worth_showing(result):
            card.hide()
            return
        card.set_result(result)
        card.show()

    def _on_direct_tool_done(self, tool_name, result, done_key=None):
        if tool_name == "synapse_recall":
            self._display_recall_result(result)
        # Law 3 — report the server's own status verbatim rather than assuming
        # the click did anything. `noop`, `unmappable` and `ambiguous` are all
        # honest outcomes and none of them is a success.
        status = None
        note = None
        if isinstance(result, dict):
            status = result.get("status")
            note = result.get("note")
        parts = ["%s → %s" % (tool_name, status or "done")]
        if note:
            parts.append(note)
        try:
            self._chat.append_system_message("  ".join(parts))
        except Exception:
            pass
        self._set_header("done", status or "Done")

    def _on_direct_tool_failed(self, tool_name, msg):
        try:
            self._chat.append_system_message(
                "%s didn't go through: %s" % (tool_name, msg))
        except Exception:
            pass
        self._set_header("done", "Not cancelled")

    def _watch_cook(self, phase, detail):
        """Remember where SYNAPSE may have set TOPs cooking: that can outlast the answer."""
        if phase not in ("running", "done", "warn", "error"):
            return
        if getattr(self, "_cooks", None) is None:
            self._cooks = {}        # node or network -> looks in a row that found it not cooking
            self._cook_timer = QTimer(self)
            self._cook_timer.setInterval(1000)
            self._cook_timer.timeout.connect(self._forget_ended_cooks)
        paths = task_paths(detail)
        if phase != "running" and not any(is_cooking(path) for path in paths):
            paths = own_networks()              # no path given: the tool chose or made the network
        for path in paths:
            self._cooks.pop(path, None)
            self._cooks[path] = 0               # the newest last
        if self._cooks:
            self._cook_timer.start()

    def _forget_ended_cooks(self):
        """A cook that ended is not SYNAPSE's any more: the next one there may be the artist's own."""
        if self._was_busy:
            return                              # its tool may not have started it yet
        for path in list(self._cooks):
            self._cooks[path] = 0 if is_cooking(path) else self._cooks[path] + 1
            if self._cooks[path] > 1:
                del self._cooks[path]
        if not self._cooks:
            self._cook_timer.stop()

    def _node_to_cancel(self):
        """What "Cancel cook" would stop, or None: the last cook SYNAPSE started that Houdini says
        is still going, also after the answer; else the node the request is on."""
        for path in reversed(list(getattr(self, "_cooks", None) or ())):
            if is_cooking(path):
                return path
        return getattr(self, "_last_tool_node", None) if self._was_busy else None

    def _on_cancel_cook(self, node=None):
        node = node or self._node_to_cancel()
        if not node:
            # Refuse rather than guess a target. Cancelling the wrong network
            # is worse than not cancelling.
            try:
                self._chat.append_system_message(
                    "I don't know which node to cancel — no cooking node is "
                    "in flight right now.")
            except Exception:
                pass
            return
        # NOTE the unprefixed name: tops_* tools register WITHOUT the
        # "synapse_" prefix (mcp/_tool_registry.py). Guessing the prefix here
        # would have produced a control that looked wired and 404'd at runtime.
        self._run_direct_tool(
            "tops_cancel_cook", {"node": node},
            "Cancelling the cook on %s" % node)

    def _on_emergency_halt(self):
        self._dive_stop = True                  # a question still being read or sorted ends too
        self._run_direct_tool(
            "synapse_emergency_halt",
            {"reason": "Artist triggered emergency halt from the panel"},
            "Emergency halt")

    def _set_scale(self, scale):
        """The Aa control scales CONTENT only — the dialogue and the prompt.
        Chrome (header, labels, pills, buttons, palette) was built once at the
        host UI size and is deliberately NOT rebuilt here, so the panel never
        jumps or reflows when the artist changes reading size."""
        self._font_scale = scale
        self._apply_content_scale()

    def _apply_content_scale(self):
        """Push the content font-scale to the two surfaces the artist reads and
        writes: the chat document default (dialogue + streamed tokens) and the
        prompt input. Document fonts keep content scaling independent of the
        root chrome stylesheet. Defensive: safe before either is built."""
        sc = self._font_scale
        chat = getattr(self, "_chat", None)
        if chat is not None and hasattr(chat, "font_scale"):
            try:
                chat.font_scale = sc
            except Exception:
                pass
        inp = getattr(self, "_input", None)
        if inp is not None:
            try:
                self._set_prompt_font(inp, sc)
            except Exception:
                pass

    @staticmethod
    def _set_prompt_font(inp, scale):
        font = QtGui.QFont(inp.font())
        font.setPixelSize(max(t.FONT_FLOOR_PX, t.scaled(t.SIZE_UI, scale)))
        fontload.apply_family(font)
        inp.setFont(font)   # the placeholder paints in the widget font
        inp.document().setDefaultFont(font)
        selection = inp.textCursor()
        content = QtGui.QTextCursor(inp.document())
        content.select(QtGui.QTextCursor.Document)
        fmt = QtGui.QTextCharFormat()
        fmt.setFont(font)
        content.mergeCharFormat(fmt)
        inp.setTextCursor(selection)
        inp.setCurrentFont(font)
        if hasattr(inp, "_fit_placeholder"):
            inp._fit_placeholder()

    def _cycle_font_scale(self):
        """Step through the font-scale presets live. The overflow's 'Larger
        text' is its one surface (bc-wave BC-1: the 'Aa' verb was a duplicate
        signal and left with the verb rail; tests/panel/test_font_scale.py
        pins the stepping rule, so the method stays)."""
        self._set_scale(t.next_font_scale(getattr(self, "_font_scale", t.FONT_SCALE_DEFAULT), getattr(self, "_chrome_scale", t.FONT_SCALE_DEFAULT)))

    def _open_palette(self):
        try:
            from synapse.panel.tool_palette import ToolPalette
            pal = getattr(self, "_palette", None)
            if pal is None:
                pal = ToolPalette(self, scale=getattr(self, "_chrome_scale", t.FONT_SCALE_DEFAULT))
                pal.command_selected.connect(self._on_tool_picked)
                pal.cancelled.connect(self._input.setFocus)
                self._palette = pal
            elif not pal.isVisible():
                pal.reset_search()
            # anchor to the input (the ⌘K button is gone — "/" in the input and
            # Ctrl+K are the triggers now)
            self._position_popup(pal, getattr(self, "_input", None))
            pal.show()
            pal.raise_()
            pal.activateWindow()
        except Exception:
            # Palette unavailable — fall back to focusing input.
            self._input.setFocus()

    def _position_popup(self, popup, anchor):
        """Place a Qt.Popup the SideFX way: anchored to the widget that opened
        it, on that widget's screen, fully visible. The palette is tall and the
        input row sits low in the panel, so prefer opening UPWARD from the anchor
        — falling back to downward only when there's no room above."""
        popup.adjustSize()
        sz = popup.size()
        if sz.width() < popup.minimumWidth() or sz.height() < popup.minimumHeight():
            sz = popup.minimumSize()
        # bc-wave repair (CRUX 2026-09-05, 'palette rows cut mid-word'):
        # adjustSize() shrinks the palette to its sizeHint (~256, the
        # QAbstractScrollArea default) - narrower than the dock that opened
        # it, so rows lost 80px for nothing. The popup takes the panel's
        # width (prepare_sweep_b_popup still caps it at the opener on show).
        if sz.width() < self.width():
            sz = QtCore.QSize(self.width(), sz.height())
            popup.resize(sz)
        ref = anchor if anchor is not None else self
        try:
            screen = ref.screen()
        except Exception:
            screen = None
        if screen is None:
            screen = QtWidgets.QApplication.primaryScreen()
        avail = screen.availableGeometry()
        # never let the popup exceed the screen, or the on-screen clamp below
        # would invert (top > bottom) and push a too-tall popup partly off the
        # display. The minimum size is already screen-clamped at construction;
        # this caps the adjustSize() result too.
        if sz.width() > avail.width() or sz.height() > avail.height():
            sz = QtCore.QSize(min(sz.width(), avail.width()),
                              min(sz.height(), avail.height()))
            popup.resize(sz)
        if anchor is not None:
            tl = anchor.mapToGlobal(QtCore.QPoint(0, 0))
            x = tl.x()
            y = tl.y() - sz.height() - 6            # open above the button
            if y < avail.top():
                y = tl.y() + anchor.height() + 6    # no room above → below
            # a dock-wide popup anchored at the input's x would spill past
            # the dock's right edge by the gutter: keep it inside the panel.
            right = self.mapToGlobal(QtCore.QPoint(self.width(), 0)).x()
            x = max(self.mapToGlobal(QtCore.QPoint(0, 0)).x(), min(x, right - sz.width()))
        else:
            cur = QtGui.QCursor.pos()
            x, y = cur.x(), cur.y()
        # clamp fully on-screen — SideFX popups never spill off the display
        x = max(avail.left(), min(x, avail.right() - sz.width()))
        y = max(avail.top(), min(y, avail.bottom() - sz.height()))
        popup.move(int(x), int(y))

    def _on_tool_picked(self, prompt):
        """Dispatch the selected command or prompt through the existing handler.

        A row that isn't a command or one of SYNAPSE's own setups is written
        for the model, which may not render. The reader would take "camera, render settings, lights" for a setup."""
        from synapse.sims.setups import SETUPS
        from synapse.panel.palette_groups import LINES
        from synapse.prompts import groom, modeling
        from synapse.sims import cloth_guide, pyro_guide
        own = ({"make a %s" % row[0].lower() for row in SETUPS.values()} | {row[1] for row in groom.rows() + modeling.rows()}
               | {cloth_guide.ROW[1], pyro_guide.ROW[1]} | set(LINES))
        ours = prompt.startswith("/") or prompt in own
        if not self._send(prompt, to_model=not ours) and not prompt.startswith("/"):
            self._put_back(prompt, to_model=not ours)       # the refusal may say to press Send again

    def _open_lookdev_suggestion(self):
        card = getattr(self, "_lookdev_suggestion", None)
        if card is not None:
            self._set_face("direct")
            self._converse_stack.setCurrentIndex(0)
            card.request()

    def _prepare_lookdev_prompt(self, draft):
        """Prepare text only. Sending remains the artist's separate action."""
        if not isinstance(draft, str) or not draft:
            return
        existing = self._input.toPlainText().rstrip()
        self._input.setPlainText(existing + "\n\n" + draft if existing else draft)
        self._input.setFocus()

    # -- Identify (BP11-IDSURF) ------------------------------------------
    def _identify_selection_paths(self):
        """Selected node paths — a cheap main-thread read. ``[]`` when nothing
        is selected or Houdini is unavailable (headless / tests)."""
        try:
            import hou
        except Exception:
            return []
        try:
            return [n.path() for n in hou.selectedNodes()]
        except Exception:
            return []

    def _refresh_identify_enabled(self):
        """Enable Identify when the selection is non-empty; otherwise disable it
        and say why in the tooltip (never a dead control with no reason)."""
        btn = getattr(self, "_identify_btn", None)
        if btn is None:
            return
        if self._identify_selection_paths():
            btn.setEnabled(True)
            btn.setToolTip(_IDENTIFY_TOOLTIP)
        else:
            btn.setEnabled(False)
            btn.setToolTip(_IDENTIFY_NO_SELECTION)

    def _identify_say(self, text):
        """Post an Identify notice in the chat; a panel without a chat skips it."""
        chat = getattr(self, "_chat", None)
        if chat is None:
            logger.debug("Identify: no chat to show %r", text)
            return
        chat.append_system_message(text)

    def _on_identify(self):
        """Action-row click: toggle bubbles for the current selection."""
        self._run_identify("toggle")

    def _run_identify(self, mode="toggle"):
        """Compose bubbles off the main thread, apply them on it.

        Threading (IDENTIFY_BLUEPRINT rule 5): the live facts read and the write
        both marshal through ``run_on_main`` (short main-thread holds); library
        lookup and text composition run on the worker thread in between. A model
        turn is never involved — this is a panel-answered, zero-token op.
        """
        paths = self._identify_selection_paths()
        if not paths:
            self._identify_say(_IDENTIFY_NO_SELECTION)
            return
        launch = getattr(self, "_identify_launch", None) or _identify_launch_default
        launch(lambda: self._identify_worker(paths, mode))

    def _identify_worker(self, paths, mode):
        """Worker body: read facts on main, build bubbles off main, draw on main.

        The bubbles are an overlay on the network editor (``identify.overlay``),
        so nothing is written to the scene. The one exception is the legacy
        cleanup (``identify.apply``): a selected node that still carries a
        comment block from an older Identify has it removed, in one undo group.
        """
        from synapse.identify import apply as _apply
        from synapse.identify import bubble as _bubble
        from synapse.identify import facts as _facts
        from synapse.identify import library as _library
        from synapse.identify import overlay as _overlay
        run_on_main = (getattr(self, "_identify_run_on_main", None)
                       or _identify_run_on_main_default)
        find_editor = (getattr(self, "_identify_find_editor", None)
                       or _identify_network_editor)
        if mode == "clear":
            return run_on_main(_overlay.clear)
        # Cap BEFORE reading facts: the overlay draws at most CAP bubbles, so
        # reading a full 200-node selection is wasted work (sec. 5). The chip
        # still reports the full selection count as the total.
        total = len(paths)
        capped_paths = paths[:_bubble.CAP]
        # 1) main thread: read live facts once (reuses inspect_selection).
        facts_list = run_on_main(lambda: _facts.read_selection_facts(capped_paths)) or []
        # 2) worker thread: library lookup and the bubble model (no hou, no Qt).
        #    summarize() already turns a failed lookup into the honest unknown,
        #    so nothing here swallows an error.
        prepared = []
        for node_facts in facts_list:
            summary, source = _library.summarize(
                node_facts.get("help_url"), node_facts.get("hda_help"))
            node_facts["summary"], node_facts["summary_source"] = summary, source
            prepared.append((node_facts.get("path"),
                             _bubble.bubble_model(node_facts),
                             _bubble.legacy_what_lines(node_facts)))

        # 3) main thread: remove any old comment block, then draw the overlay.
        def _draw():
            import hou
            entries, legacy = [], []
            for path, model, what_lines in prepared:
                node = hou.node(path) if path else None
                if node is not None:
                    entries.append((node.sessionId(), model))
                    legacy.append((node, what_lines))
            parent = legacy[0][0].parent() if legacy else None
            editor = find_editor(parent.path() if parent is not None else None)
            return _overlay.toggle(entries, total=total, editor=editor,
                                   cleanup=lambda: _apply.clean_legacy(legacy))

        result = run_on_main(_draw)
        reason = result.get("reason") if isinstance(result, dict) else None
        if reason:
            run_on_main(lambda: self._identify_say(reason))
        return result

    # -- Spatial (D6 / R-10, R-11) ----------------------------------------
    def _on_spatial(self):
        """Footer click: read the shot and draw the camera's path."""
        self._run_spatial()

    def _spatial_say(self, text):
        """Post a Spatial notice in the chat; a panel without a chat skips it."""
        chat = getattr(self, "_chat", None)
        if chat is None:
            logger.debug("Spatial: no chat to show %r", text)
            return
        chat.append_system_message(text)

    def _run_spatial(self):
        """Read the camera's move and draw its path, answered by the panel.

        The same tool the model calls (``synapse_spatial_trail``), through the
        panel's own executor, so the change is the bridge's one undo step with
        its integrity record. A model turn is never involved: the answer is the
        sentence the tool composed from measured fields.

        Refuse the write during another task to keep the receipts separate.
        Return True when the read started.

        Threading: the call runs on a daemon thread (the executor marshals the
        handler onto Houdini's main thread by the deferred route, with the
        tool's timeout), and the result comes back to the Qt thread through
        ``run_on_main`` -- the Identify seams, injectable the same way.
        """
        from synapse.panel import spatial_action, turn_revert
        if getattr(self, "_spatial_running", False):
            self._spatial_say(spatial_action.RUNNING)
            return False
        if getattr(self, "_recipe_running", False):
            from synapse.panel import recipe_action
            self._spatial_say(recipe_action.WAIT)
            return False
        worker = getattr(self, "_worker", None)
        if _ACTIVE_PANEL_WORKERS or (worker is not None and hasattr(worker, "isRunning")
                                     and worker.isRunning()):
            self._spatial_say(spatial_action.BUSY)
            return False
        # The one slot all panels share: whose undo step it is goes by the request that holds it.
        self._spatial_admission = _ACTIVE_PANEL_WORKERS.reserve()
        if self._spatial_admission is None:
            self._spatial_say(spatial_action.BUSY)
            return False
        # The snapshot is used only to retire stale receipts.
        self._hide_turn_receipt()
        self._turn_undo_before = turn_revert.snapshot(turn_revert.hou_undos())
        from synapse.core import undo_record
        undo_record.begin("the camera path", self)
        self._turn_undo_after = None
        self._turn_revert_held = False
        # One read at a time. A flag, not a disabled control: the worker thread
        # can clear a flag if the Qt thread never hears back, and it could not
        # re-enable a button from there.
        self._spatial_running = True
        launch = getattr(self, "_spatial_launch", None) or _spatial_launch_default
        from synapse.core import scene_tie
        self._spatial_tie = scene_tie.Tie()
        try:
            launch(scene_tie.follow(self._spatial_worker, self._spatial_tie))
        except BaseException:                   # no thread: nobody else would free the slot
            self._spatial_running = False
            _ACTIVE_PANEL_WORKERS.release_reservation(self._spatial_admission)
            raise
        return True

    def _spatial_worker(self):
        """Worker body, off the Qt thread: run the tool, then hand its result
        to the Qt thread. A call that raises is reported as the tool's error."""
        from synapse.panel import spatial_action
        call = getattr(self, "_spatial_call", None) or spatial_action.call_trail
        from synapse.core import scene_tie
        run_on_main = scene_tie.delivering(getattr(self, "_spatial_run_on_main", None)
                                           or _identify_run_on_main_default)
        try:
            result, error = call()
        except Exception as exc:  # noqa: BLE001 -- reported in the chat, never swallowed
            logger.exception("Spatial: the trail call raised")
            result, error = None, "%s: %s" % (type(exc).__name__, exc)
        try:
            return run_on_main(lambda: self._spatial_done(result, error))
        except Exception:  # noqa: BLE001 -- the Qt thread never got the result
            logger.exception("Spatial: the result could not be shown")
            self._spatial_running = False
            _ACTIVE_PANEL_WORKERS.release_reservation(getattr(self, "_spatial_admission", None))
            return None

    def _spatial_done(self, result, error):
        """Qt thread: show the answer, the receipt, and give the model's history
        the click. An error shows the tool's reason and leaves no receipt."""
        from synapse.panel import spatial_action, turn_revert
        self._spatial_running = False
        _ACTIVE_PANEL_WORKERS.release_reservation(getattr(self, "_spatial_admission", None))
        # Observe the click for stale receipt detection only.
        self._turn_undo_after = turn_revert.snapshot(turn_revert.hou_undos())
        if getattr(getattr(self, "_spatial_tie", None), "cut", False):
            from synapse.panel.history_view import left_said
            self._spatial_say(left_said("the camera path"))
            return False
        if error or not isinstance(result, dict):
            self._hide_turn_receipt()
            self._spatial_say(spatial_action.error_text(error))
            return False
        text = spatial_action.answer_text(result)
        self._chat.append_synapse_message(text, signed=spatial_action.SIGNED)
        if spatial_action.changed_scene(result):
            self._show_turn_receipt(1)
        else:
            self._hide_turn_receipt()
        self._spatial_remember(text)
        return True

    def _run_report(self):
        """Read the scene and write the report (panel/report_action). The
        ``_run_spatial`` pattern without an undo receipt: nothing is changed.
        Returns True when the read started; a refused send keeps its draft."""
        from synapse.panel import report_action
        if getattr(self, "_report_running", False):
            self._chat.append_system_message(report_action.RUNNING)
            return False
        worker = getattr(self, "_worker", None)
        if (_ACTIVE_PANEL_WORKERS or (worker is not None and worker.isRunning())
                or getattr(self, "_spatial_running", False) or getattr(self, "_recipe_running", False)):
            self._chat.append_system_message(report_action.BUSY)
            return False
        self._report_running = True
        self._chat.append_system_message(report_action.READING)
        launch = getattr(self, "_report_launch", None) or _spatial_launch_default
        from synapse.core import scene_tie
        launch(scene_tie.follow(self._report_worker, scene_tie.Tie()))
        return True

    def _report_worker(self):
        """Off the Qt thread: read on Houdini's main thread, write the file here,
        then show the answer on the Qt thread."""
        from synapse.core import scene_tie
        from synapse.panel import report_action
        from synapse.server.main_thread import run_on_main
        text = error = None
        try:
            text = report_action.make(run_on_main)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat, never swallowed
            logger.warning("Scene report: %s", exc)
            error = report_action.error_text(exc)
        try:
            scene_tie.delivering(run_on_main)(lambda: self._report_done(text, error))
        except Exception:  # noqa: BLE001 -- the Qt thread never got the result
            logger.exception("Scene report: the result could not be shown")
            self._report_running = False

    def _report_done(self, text, error):
        from synapse.panel import report_action
        self._report_running = False
        if error:
            self._chat.append_system_message(error)
            return
        self._chat.append_synapse_message(text, signed=report_action.SIGNED)
        self._spatial_remember(text + report_action.HISTORY_NOTE, ask=report_action.HISTORY_ASK)

    def _spatial_remember(self, text, ask=None, line=""):
        """Give the model's history the click as one ask-and-answer pair, so a
        follow-up question can refer to it, and save it as _on_done saves
        a turn. ``ask`` and ``text`` are kept as given for another panel action.
        ``line`` is what the artist was shown under it, which no model is sent.
        Skipped when the history ends on a request with no answer: two user
        messages in a row are not a conversation a provider accepts. The status
        line of a stopped or failed task is one, and the next request follows it
        anyway (claude_worker._publish_terminal_messages)."""
        if ask is None:
            from synapse.panel import spatial_action
            ask, text = spatial_action.HISTORY_ASK, text + spatial_action.HISTORY_NOTE
        messages = getattr(self, "_messages", None)
        if messages is None:
            return
        from synapse.panel.history_view import _is_generated
        if (messages and messages[-1].get("role") != "assistant"
                and not _is_generated(messages[-1].get("content"))):
            logger.debug("the history does not end on an answer; the panel's action was not recorded")
            return
        messages.append({"role": "user", "content": ask})
        messages.append({"role": "assistant", "content": text})
        try:
            from synapse.panel.history_view import keep_line
            from synapse.server import session_store as _session_store
            keep_line(messages, line)
            _session_store.save_conversation_pinned(
                messages, getattr(self, "_conversation_path", None))
        except Exception as exc:  # noqa: BLE001 -- persistence is best-effort, as in _on_done
            logger.debug("conversation not saved: %s", exc)

    # -- the setup list (panel/recipe_picker.py) --------------------------
    def _open_recipes(self):
        """Show the list of setups in the chat's place."""
        if self._recipe_picker is None:
            from synapse.panel.recipe_picker import RecipePicker
            self._recipe_picker = RecipePicker(self._chrome_scale, self.property("density") or "standard")
            self._recipe_picker.build_requested.connect(self._run_recipe)
            self._recipe_picker.closed.connect(lambda: self._set_direct_view("chat"))
            self._converse_stack.addWidget(self._recipe_picker)
            self._converse_stack.currentChanged.connect(self._give_the_list_room)
        self._recipe_picker.refresh()
        # Also frees a list whose last build never reported back to this thread.
        self._recipe_picker.set_building(bool(getattr(self, "_recipe_running", False)))
        self._set_direct_view("recipes")

    def _give_the_list_room(self, _index=None):
        """The list has its own fields and Build button, so it takes the prompt's room."""
        listed = self._converse_stack.currentWidget() is self._recipe_picker
        self._input.parentWidget().setVisible(not listed)
        self._fit_composer_to_pane()

    def _run_recipe(self, recipe_id, given, parent, prompted=False):
        """Build the artist's pick. Same threading and refusals as the Spatial click.
        ``prompted``: it was typed, so the chat answers and the list is not involved."""
        from synapse.panel import recipe_action, turn_revert
        worker = getattr(self, "_worker", None)
        why = (recipe_action.RUNNING if getattr(self, "_recipe_running", False) else
               recipe_action.BUSY if _ACTIVE_PANEL_WORKERS or getattr(self, "_spatial_running", False)
               or (worker is not None and worker.isRunning()) else None)
        # The same single slot a model turn takes, so no other panel starts work meanwhile.
        admission = None if why else _ACTIVE_PANEL_WORKERS.reserve()
        if admission is None:
            why = why or recipe_action.BUSY
            (self._chat.append_system_message if prompted else self._recipe_picker.say)(why)
            return False
        self._hide_turn_receipt()
        self._turn_undo_before = turn_revert.snapshot(turn_revert.hou_undos())
        self._turn_undo_after = None
        self._turn_revert_held = False
        from synapse.core import undo_record
        from synapse.scene_recipes.library import get as recipe
        undo_record.begin(getattr(recipe(recipe_id), "title", None) or "the setup", self)
        self._recipe_running, self._recipe_prompted = True, prompted
        self._recipe_admission = admission
        self._recipe_chat = (getattr(self, "_conversation_path", None), getattr(self, "_messages", None))
        if prompted:
            self._chat.append_system_message("Building.")
        else:
            self._recipe_picker.set_building(True)
        launch = getattr(self, "_recipe_launch", None) or _spatial_launch_default
        from synapse.core import scene_tie
        self._recipe_tie = scene_tie.Tie()
        launch(scene_tie.follow(lambda: self._recipe_worker(recipe_id, given, parent), self._recipe_tie))
        return True

    def _recipe_worker(self, recipe_id, given, parent):
        """Off the Qt thread: run the build, then hand its receipt to the Qt thread."""
        from synapse.panel import look, recipe_action
        call = getattr(self, "_recipe_call", None) or recipe_action.call_recipe
        from synapse.core import scene_tie
        run_on_main = scene_tie.delivering(getattr(self, "_recipe_run_on_main", None) or _identify_run_on_main_default)
        try:
            result, error, picture = look.around(lambda: call(recipe_id, given, parent), look.built, unread=False)
        except Exception as exc:  # noqa: BLE001 -- shown in the chat
            logger.exception("Recipe: the build call raised")
            result, error, picture = None, "%s: %s" % (type(exc).__name__, exc), ""
        try:
            run_on_main(lambda: self._recipe_done(recipe_id, given, parent, result, error, picture))
        except Exception:  # noqa: BLE001 -- the Qt thread never got the result
            logger.exception("Recipe: the receipt could not be shown")
            self._recipe_running = False
            _ACTIVE_PANEL_WORKERS.release_reservation(getattr(self, "_recipe_admission", None))

    def _recipe_done(self, recipe_id, given, parent, result, error, picture=""):
        from synapse.panel import recipe_action, turn_revert
        from synapse.panel.history_view import receipt_block
        from synapse.panel.prompt_drive import _sight_shown
        self._recipe_running = False
        _sight_shown(self)                  # its look can pause Sight
        _ACTIVE_PANEL_WORKERS.release_reservation(getattr(self, "_recipe_admission", None))
        self._turn_undo_after = turn_revert.snapshot(turn_revert.hou_undos())
        prompted = getattr(self, "_recipe_prompted", False)
        if not prompted:
            self._recipe_picker.set_building(False)
        left = getattr(getattr(self, "_recipe_tie", None), "cut", False)
        built = isinstance(result, dict) and (result.get("receipt") or {}).get("outcome") == "built"
        if left and not built:              # stopped on the way, and nothing of it is in this scene
            from synapse.panel.history_view import left_said
            self._chat.append_system_message(left_said(recipe_action.library.RECIPES[recipe_id].title))
            return
        text, outcome, changed = recipe_action.outcome(recipe_id, parent, result, error)
        if outcome == "refused" and not prompted:        # nothing was written: the fields stay, with the reason
            self._set_direct_view("recipes")    # the artist may have gone back to the chat
            self._recipe_picker.say_refusal(result["receipt"])
            return
        self._chat.append_synapse_message("\n\n".join(p for p in (text, picture) if p), signed=recipe_action.SIGNED)
        self._set_direct_view("chat")
        # File > Open swaps both the conversation and its file. Save As moves only the file.
        path, messages = getattr(self, "_recipe_chat", (None, None))
        if left or (getattr(self, "_messages", None) is not messages
                    and getattr(self, "_conversation_path", None) != path):
            self._chat.append_system_message(recipe_action.OTHER_SCENE)
            return
        if changed:
            self._show_turn_receipt(1)
        self._spatial_remember([receipt_block(text, outcome)], ask=recipe_action.asked(recipe_id, given),
                               line=picture)
        if changed:
            from synapse.panel import worked_on
            self._last_edits = []               # a light edited before this is not "it" any more
            worked_on.built(self, recipe_id, recipe_action.library.RECIPES[recipe_id].title, given,
                            (result or {}).get("receipt") or {})
            if recipe_id == "one_light":
                from synapse.panel import exposure_offer
                exposure_offer.light_made(self, ((result or {}).get("receipt") or {}).get("made") or ())

    def _open_selection_inspector(self):
        from .selection_inspector import SelectionInspectorDialog
        dialog = getattr(self, "_selection_inspector", None)
        if dialog is None:
            dialog = SelectionInspectorDialog(self, draft_reader=lambda: self._input.toPlainText())
            dialog.draft_ready.connect(self._prepare_selection_prompt)
            self._selection_inspector = dialog
        dialog.open_inspection()

    def _prepare_selection_prompt(self, draft):
        """Append the inspected context for review; sending stays separate."""
        if not isinstance(draft, str) or not draft:
            return
        existing = self._input.toPlainText().rstrip()
        self._input.setPlainText(existing + "\n\n" + draft if existing else draft)
        self._input.setFocus()

    def _refresh_events(self, snapshot):
        """The count of unread updates stands beside the lightning; its menu opens them."""
        button = getattr(self, "_overflow_btn", None)
        controller = getattr(self, "_notification_controller", None)
        if button is None or controller is None:
            return
        quiet = controller.journal.get_policy()["quiet"]
        unread = sum(1 for entry in snapshot["entries"] if entry["unread"])
        self._updates_label = "Updates (quiet)" if quiet else "Updates (%d)" % unread if unread else "Updates"
        self._updates_tip = "%d unread local updates. History is kept in this Houdini process." % unread
        count = "" if quiet or not unread else str(min(unread, 99))
        if button.text() != count:
            button.setText(count)
            button.setFixedWidth(t.scaled(t.SPACE_32, self._chrome_scale)
                                 + button.fontMetrics().horizontalAdvance(count))
            button.setAccessibleName("More" if not count else "More, %d unread updates" % unread)
            self._fit_panel_chrome()

    def _open_notifications(self):
        controller = getattr(self, "_notification_controller", None)
        if controller is None:
            self._chat.append_system_message("Local updates are unavailable in this host.")
            return
        dialog = getattr(self, "_notifications_dialog", None)
        if dialog is None:
            from synapse.panel.notifications import NotificationsDialog
            dialog = NotificationsDialog(controller, self, open_connections=self._open_connections)
            self._notifications_dialog = dialog
        dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_saved_recipes(self):
        from synapse.host.saved_networks import SavedNetworkService
        from synapse.host.recipe_watch import RecipeWatch
        from synapse.panel.saved_recipes import SavedRecipesDialog
        watch = getattr(self, "_recipe_watch", None)
        if watch is None:
            self._recipe_service = SavedNetworkService()
            import weakref
            reference = weakref.ref(self)
            def notify(result):
                def deliver():
                    panel = reference()
                    if panel is not None:
                        try:
                            panel._chat.append_system_message(result["message"])
                        except RuntimeError:
                            pass  # QObject may have been destroyed after queuing
                QTimer.singleShot(0, deliver)
            watch = RecipeWatch(self._recipe_service, notify)
            self._recipe_watch = watch
            self.destroyed.connect(lambda *_args, owner=watch: owner.close(notify=False))
        dialog = getattr(self, "_saved_recipes_dialog", None)
        if dialog is None:
            dialog = SavedRecipesDialog(self, self._recipe_service, watch,
                                        busy=lambda: bool(_ACTIVE_PANEL_WORKERS))
            self._saved_recipes_dialog = dialog
        else:
            dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_render_workspace(self):
        from synapse.panel.render_workspace import RenderWorkspaceDialog
        dialog = getattr(self, "_render_workspace_dialog", None)
        if dialog is None:
            dialog = RenderWorkspaceDialog(self)
            self._render_workspace_dialog = dialog
        else:
            dialog.refresh()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _send_bubble_text(self):
        """What Send does, with the tool counts read from the rules a request uses."""
        from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
        from synapse.panel.worker_policy import SMALL_WINDOW_TOKENS, fit_roster_to_window
        roster = get_anthropic_tools_for_worker()
        short = fit_roster_to_window(roster, SMALL_WINDOW_TOKENS)
        return ("Enter sends. Shift+Enter adds a line. One task runs at a time. A model with a %dk-token "
                "window is offered %d tools. A model with a larger window is offered up to %d tools."
                % (SMALL_WINDOW_TOKENS // 1024, len(short), len(roster)))

    def _hda_bubble_text(self):
        """Generate HDA, and whether the model may build an asset right now."""
        from synapse.panel.worker_policy import is_tool_advertised_for_worker
        line = "Sends this request to the model. Does nothing while the description is empty."
        if is_tool_advertised_for_worker("houdini_hda_package"):
            return line + " The model builds the asset file."
        return line + (" With the current panel rules the model may not create an asset file, "
                       "so it cannot build the HDA for you.")

    def _on_submit(self):
        text = self._input.toPlainText().strip()
        if not text:
            # Beside the box, not in the chat: pressing twice should not leave two lines there.
            self._input.say(self._EMPTY_HINT)
            self._input.setFocus()
            return
        self._typed_line = text         # a recipe may word the request differently for the model
        try:
            ours = text != getattr(self, "_line_for_model", None)
            sent = self._send(text) if ours else self._send(text, to_model=True)
        finally:
            self._typed_line = None
        if sent:
            self._input.clear()
            waiting, self._keep_in_box = getattr(self, "_keep_in_box", None), None
            if waiting:             # "undo that and make it 0.4": the second half is the artist's to send
                self._input.setPlainText(waiting)

    def _busy_message(self):
        """Why a send was refused while a task runs. The worker registry is
        one per Houdini process, so the running task is this panel's own or
        another SYNAPSE panel's in the same Houdini; say which."""
        worker = getattr(self, "_worker", None)
        if worker is not None and worker in _ACTIVE_PANEL_WORKERS:
            return "Your last request is still running. Wait for it to finish, or press Stop."
        return ("Another SYNAPSE panel in this Houdini is still running a task. "
                "Wait for it to finish before starting another.")

    def _send(self, text, to_model=False):
        """``to_model``: the text is already an instruction for the model, so
        the prompt reader leaves it alone (panel/prompt_drive)."""
        from synapse.panel import exposure_offer, prompt_drive
        exposure_offer.next_line(self)
        if not to_model:
            handled = prompt_drive.early(self, text, _ACTIVE_PANEL_WORKERS)
            if handled is not None:
                return handled
            prompt_drive.went_on_by_command(self, text)
        if (text or "").strip().lower() == "/render":
            self._open_render_workspace()
            return True
        if (text or "").strip().lower() == "/events":
            self._open_notifications()
            return True
        if (text or "").strip().lower() == "/saved-recipes":
            self._open_saved_recipes()
            return True
        if (text or "").strip().lower() == "/lookdev-suggestion":
            self._open_lookdev_suggestion()
            return True
        # BP11-IDSURF: /identify toggles bubbles, /identify off clears them.
        # Panel-answered — a local canvas op that never reaches the model, so it
        # is intercepted here ahead of the busy/worker gate like /render.
        _low = (text or "").strip().lower()
        if _low.startswith("/"):                # "no, the wrong one" after it may be about the command
            from synapse.core import undo_record
            self._command_after = undo_record.latest()
        if _low in ("/identify", "/identify off"):
            self._run_identify("clear" if _low == "/identify off" else "toggle")
            return True
        # D6 / R-10: /spatial is the Spatial control's twin, for a composer
        # that is in frame when the footer is not. Panel-answered: the trail
        # tool runs with no model turn. It writes one node, so _run_spatial
        # itself refuses while a task is running; a refused send keeps its draft.
        if _low == "/spatial":
            return bool(self._run_spatial())
        # A read of the whole scene, with no model turn (panel/report_action).
        if _low == "/report":
            return bool(self._run_report())
        # Four questions a read of the scene answers, with no model turn (panel/dive_action).
        if _low.split(None, 1)[:1] and _low.split(None, 1)[0] in ("/trace", "/why", "/reach", "/who"):
            from synapse.panel import dive_action
            return dive_action.slash(self, text)
        # Check this shot, and what changed since a marked look (panel/shot_action).
        if _low.split(None, 1)[:1] and _low.split(None, 1)[0] in ("/check", "/changes"):
            from synapse.panel import shot_action
            return shot_action.slash(self, text)
        if _low.split(None, 1)[:1] and _low.split(None, 1)[0] in ("/take-back", "/strip-records", "/usd-history", "/own-layer"):
            from synapse.prompts import records
            said = records.slash(text)
            if said:
                return self._send(said)
        # Typed, it is the question its Commands row asks, which the panel answers itself.
        if _low == "/models":
            from synapse.panel.command_palette import COMMAND_PROMPTS
            return self._send(COMMAND_PROMPTS["/models"][1])
        if _low == "/build":
            from synapse.scene_recipes.surface import enabled as _recipes_on
            if _recipes_on():
                self._open_recipes()
                return True
            self._chat.append_system_message(
                "Solaris setups are switched off here: SYNAPSE_SCENE_RECIPES is set to 0. Remove "
                "that and restart Houdini to turn them on.")
            return False
        if getattr(self, "_recipe_running", False):
            from synapse.panel import recipe_action
            self._chat.append_system_message(recipe_action.WAIT)
            return False
        if getattr(self, "_dive_asking", False):
            from synapse.panel import dive_ask
            self._chat.append_system_message(dive_ask.STILL)
            return False
        if _ACTIVE_PANEL_WORKERS:
            self._chat.append_system_message(self._busy_message())
            return False
        worker = getattr(self, "_worker", None)
        if worker is not None and worker.isRunning():
            self._chat.append_system_message("Still working on the last task. Stop it first, or wait.")
            return False
        # Something decided, asked back or taken back in words is no edit, whatever it names.
        from synapse.panel import decision_action
        if to_model != decision_action.GO_ON:
            self._decision_told = self._decision_taken = False
            if getattr(self, "_order_used", None):      # the list for an earlier order goes with no other
                self._order_used = self._decision_hint = None
        # "Put the key back to the approved exposure": the decision is looked up here, and no model picks a value for it.
        from synapse.panel import restore
        put_back = None if to_model else restore.take(self, text)
        if put_back is not None:
            self._order_used = self._decision_hint = None
            return put_back
        settled = None if to_model else decision_action.take(self, text)
        if settled == decision_action.GO_ON:
            sent = self._send(text, to_model=decision_action.GO_ON)
            if not sent:
                decision_action.turn_ended(self, finished=False)
            return sent
        from synapse.core import manual_history, undo_record
        if settled is not None:
            undo_record.heard()
            return settled
        # History first: "Undo the exposure change" is about Undo, not a value.
        from synapse.panel import undo_request
        taken = None if to_model else undo_request.take(self, text)
        if taken is not None:
            return taken
        from synapse.prompts.decisions import do_it_over
        if manual_history.requests_history(text) and not do_it_over(text, getattr(self, "_after_an_edit", False)):
            self._chat.append_system_message(manual_history.stop_message(text))
            prompt_drive.went_on(self)
            return False
        if not to_model and prompt_drive.about_undo(self, text):
            return True
        # Any other question about Undo is the model's: no reading of the scene explains a history step.
        to_model = to_model or manual_history.asks(text)
        from synapse.panel import dive_action, exposure_hold, exposure_offer, move_recovery
        if not to_model and exposure_offer.says_why(self, text):
            return True
        # "I changed the exposure on key and nothing happened" asks why. It is no edit to hold back,
        # as long as the panel itself will answer it. A line for the model is stopped as ever.
        read = getattr(self, "_scene_read", "")                 # what a why without an answer was read from (dive_action)
        asks_why = bool(read) or not to_model and dive_action.answers(self, text)
        # "Half a stop", while a value is on offer. The order of a held change typed again is a yes to it.
        if not to_model and (exposure_offer.answers(self, text) or prompt_drive.ordered_again(self, text)):
            return prompt_drive.take(self, text)
        from synapse.panel import worked_on
        its_look = not asks_why and worked_on.its_look(self, text)      # the model gets it, and no light is opened for it
        from synapse.prompts import opinion
        # "Should the rim be brighter?" gets an answer first: the model's, which may change nothing then (read_first).
        self._offer_after, thinks = None, not asks_why and opinion.asks(text)
        answer_first = thinks and not opinion.both_ways(text)
        held_back = not asks_why and not its_look and not thinks and exposure_hold.refuse_request(self, text)
        if answer_first and not its_look and not to_model and not prompt_drive.waits(self):
            exposure_offer.keep_for_after(self, text, "exposure" in text.lower())
        if not asks_why and not its_look and not answer_first and not to_model and exposure_offer.offer(self, text, held_back):
            return True
        if held_back:
            from synapse.panel import exposure_now
            self._chat.append_system_message(exposure_now.stop_message(text))
            exposure_offer.refused(self, text)
            prompt_drive.went_on(self)
            return False
        if not asks_why and move_recovery.stop_retry(self, text):
            self._chat.append_system_message(move_recovery.STOP)
            prompt_drive.went_on(self)
            return False
        # W7-SESSCOPE: /restore-session brings back the conversation parked by
        # a fresh-boot scoped load. Panel-local, never reaches the model.
        if (text or "").strip().lower() in ("/restore-session", "/restore_session"):
            self._restore_previous_session()
            return True
        if (text or "").strip().lower() in ("/new", "/new-conversation", "/clear"):
            self._new_conversation()
            return True
        # Whatever SYNAPSE can do itself, it does here, with no model turn.
        handled = None if to_model else prompt_drive.take(self, text)
        if handled is not None:
            self._order_used = self._decision_hint = None       # no model was told anything
            return handled
        # A question about the scene that the reader couldn't place: the local model may sort it
        # first (panel/dive_ask, off unless SYNAPSE_DIVE_PICK=1). It sends the line on when it can't.
        if not to_model:
            from synapse.panel import dive_ask
            if dive_ask.start(self, text):
                return True
        if ClaudeWorker is None:
            self._chat.append_system_message("The chat worker is unavailable in this build.")
            return False
        try:
            from synapse.model_access import capture_scope
            accepted_scope = capture_scope()
            connection = self._prepare_connection()
            connection = self._check_local_at_send(connection)
            connection = self._route_connection(connection, text)
            connection.provider._model_scope = accepted_scope
        except (ValueError, RuntimeError) as exc:
            if "connection" in locals():
                connection.release()
            self._chat.append_system_message(str(exc))
            return False
        except Exception:
            if "connection" in locals():
                connection.release()
            self._chat.append_system_message("Could not prepare this model. Open Connect models to check the selection.")
            return False
        # A key Local only withheld is refused below with the Local only reason.
        if not connection.provider.resolve_key() and not getattr(connection, "key_withheld", None):
            connection.release()
            self._chat.append_system_message("Connect a model before sending. Click the model's name at the top.")
            return False
        try:
            allowed = self._allow_connection(connection)
        except RuntimeError as exc:
            connection.release()
            self._chat.append_system_message(str(exc))
            return False
        if not allowed:
            connection.release()
            return False
        # Approval can run a nested Qt loop. Another panel may have started
        # meanwhile; refuse before changing this panel's draft or task display.
        admission = _ACTIVE_PANEL_WORKERS.reserve()
        if admission is None:
            connection.release()
            self._chat.append_system_message(self._busy_message())
            return False
        self._worker_admission = admission
        try:
            prompt_drive.went_on(self)      # a file, or a button's request, came between a question and its yes
            self._task_connection = connection
            self._permission_connections[:] = [connection]
            self._last_task_facts = connection.facts
            self._chat.append_system_message(getattr(connection.provider, "_route_reason", connection.facts.description))
            # Submitting is the artist handing off — drop input focus. The last
            # turn's receipt goes with it (bc-wave BC-6a): a new turn, a new record.
            self._hide_turn_receipt()
            # Only used for stale receipt detection after manual Undo.
            from synapse.panel import other_one, turn_revert
            put_back = other_one.put_back(self, text)       # "no, the other one": the first change goes back first
            self._turn_undo_before = turn_revert.snapshot(turn_revert.hou_undos())
            self._turn_undo_after = None
            self._turn_revert_held = False
            undo_record.begin(text, self)
            if getattr(self, "_input", None) is not None:
                self._input.clearFocus()
            display = text
            self._last_request_text = display
            self._last_request_draft = getattr(self, "_typed_line", None) or display
            self._last_request_to_model = to_model and self._last_request_draft == display
            pending = list(self._pending_context)
            self._last_request_files = pending
            told = decision_action.context(self)
            left = prompt_drive.left_waiting(self, text)
            self._answered_request = prompt_drive.answered_request(self, text) if left else ""
            from synapse.panel import exposure_offer
            exposure_offer.remember_levels(self, text)
            stopped = exposure_offer.just_refused(self, text)
            from synapse.panel import worked_on
            about = "" if left or stopped else worked_on.context(self, text)
            view = exposure_offer.for_an_opinion(self) if thinks else ""
            from synapse.prompts import scene_file
            told = [*self._pending_context, *told, *(t for t in (put_back, left, stopped, about, view, read, scene_file.for_the_model(display)) if t)]
            if told:
                text = "[Context: %s]\n%s" % (", ".join(told), text)
                self._pending_context = []
                self._sync_attachment_button()
            try:
                if getattr(self, "_line_shown", None) != display:   # dive_ask showed it while it was sorted
                    self._chat.append_user_message(display)
            except Exception:
                pass
            self._messages.append({"role": "user", "content": text})
            try:
                self._start_worker()
            except Exception:
                connection.release()
                self._pending_context = pending
                self._sync_attachment_button()
                self._on_error("The task could not start. Your draft is still available.")
                self._messages.pop()
                return False
            exposure_hold.accepted(self, display)
            self._light_refused = self._other_one = None
            self._prompt_left = None            # said once; a send that failed keeps it for the next try
            self._refresh_engine_selector()
            return True
        finally:
            # Once bound, only worker completion can release the host slot.
            _ACTIVE_PANEL_WORKERS.release_reservation(admission)
            if getattr(self, "_worker_admission", None) is admission:
                self._worker_admission = None

    def _announce_parked(self):
        """W7-SESSCOPE: tell the artist their previous-boot work is parked, not
        gone. Fires once via singleShot after the UI exists. Best-effort."""
        try:
            self._chat.append_system_message(
                "Previous session from your last Houdini boot was parked - "
                "type /restore-session to bring it back.")
        except Exception:
            pass

    def _scroll_chat_to_end(self):
        """Show the newest line of the chat view."""
        try:
            bar = self._chat.verticalScrollBar()
            bar.setValue(bar.maximum())
        except (RuntimeError, AttributeError) as exc:  # view gone at teardown
            logger.debug("chat scroll skipped: %s", exc)

    def _show_finished_reply(self, text):
        """The end of the chat, but the start of a reply that a long list of changes would
        push out of view. The block under the chat says what the list holds."""
        from synapse.panel import result_block
        show = getattr(self._chat, "show_reply", None)
        if show is not None and result_block.has_change_list(text) and self._receipt_nodes.isVisible():
            show()
        else:
            self._scroll_chat_to_end()

    def _replay_history(self, messages):
        """Draw a stored conversation in the chat view, so what the artist sees
        matches what the model holds: the artist's messages and SYNAPSE's
        text (capability_view.history_for_view), and, when only the latest
        turns are drawn, the line saying how many of how many. Clears the
        view first. Returns the number of rows drawn."""
        from synapse.panel import capability_view as cv
        rows, shown, total = cv.history_for_view(messages, named=True)
        chat = self._chat
        chat.clear()
        line = cv.history_cut_line(shown, total)
        if line:
            chat.append_system_message(line)
        for who, text, model in rows:
            if who == "user":
                chat.append_user_message(text)
            elif who == "panel":
                chat.append_system_message(text)
            else:
                chat.append_synapse_message(text, signed=model)
        return len(rows)

    def _keep_panel_line(self, text, by="panel", held=None):
        """Store a line of the panel's own that a reopened chat must show too: a render's
        findings, a question about a held change. It goes under the newest message; no
        model is sent it."""
        messages = getattr(self, "_messages", None)
        worker = getattr(self, "_worker", None)
        if worker is not None and worker.isRunning():
            # The running task hands back its own copy of the chat: stored when it ends.
            self._lines_to_keep = getattr(self, "_lines_to_keep", []) + [(text, by, held)]
            return
        if not messages:
            return
        try:
            from synapse.panel.history_view import keep_line
            from synapse.server import session_store as _session_store
            keep_line(messages, text, by=by, held=held)
            _session_store.save_conversation_pinned(
                messages, getattr(self, "_conversation_path", None))
        except Exception as exc:  # noqa: BLE001 -- persistence is best-effort, as in _on_done
            logger.debug("line not saved: %s", exc)

    def _store_kept_lines(self):
        """Lines that came up while the task ran, now that its copy of the chat is here.
        The caller saves the chat."""
        from synapse.panel.history_view import keep_line
        lines, self._lines_to_keep = getattr(self, "_lines_to_keep", []), []
        for text, by, *held in lines:
            keep_line(self._messages, text, by=by, held=held[0] if held else None)

    def _announce_reattached(self):
        """Say that this panel opened onto a stored conversation, drawn in the
        view. Best-effort."""
        try:
            self._replay_history(self._messages)
            self._chat.append_system_message(
                "Continuing this scene's conversation (%d messages). The "
                "model still has the earlier turns." % len(self._messages))
        except (RuntimeError, AttributeError, TypeError) as exc:  # the notice is cosmetic
            logger.debug("reattach notice skipped: %s", exc)

    def _new_conversation(self):
        """Start an empty conversation in this scene. The one on screen is saved, then
        parked where Restore last session finds it. If either step fails, it stays."""
        # The worker is let go only once its reply is in the chat: before that, the reply
        # of the old conversation would land in the new one.
        from synapse.panel import prompt_drive
        if getattr(self, "_worker", None) is not None or prompt_drive.answer_on_its_way(self):
            self._chat.append_system_message("Still working on the last task. Stop it first, or wait.")
            return
        parked = False
        if self._messages:
            try:
                from synapse.server import session_store as _session_store
                pinned = getattr(self, "_conversation_path", None)
                pinned = pinned if isinstance(pinned, str) and pinned else None
                parked = (_session_store.save_conversation_pinned(self._messages, pinned)
                          and _session_store.park_current_conversation(path=pinned))
            except Exception as exc:  # noqa: BLE001 -- said in the chat below
                logger.warning("New conversation: the current one was not parked: %s", exc)
            if not parked:
                self._chat.append_system_message(
                    "Could not save the current conversation, so no new one was started. "
                    "It is still open here.")
                return
            self._parked_previous = True
        self._messages = []
        self._lines_to_keep, self._last_edits = [], []
        self._render_check_latest = None        # its answer belongs to the conversation before
        if parked:
            self._parked_exposure_hold = getattr(self, "_exposure_deferred", False) is True
        unasked = prompt_drive.UNASKED if prompt_drive.yes_waits(self) else ""
        prompt_drive.start_over(self)
        self._forget_last_result()
        self._chat.clear()
        self._rest_hints()
        self._chat.append_system_message(
            "New conversation. The one before is kept: 'Restore last session' brings it back, until you start another or restart Houdini."
            + unasked if parked else "New conversation." + unasked)

    def _restore_previous_session(self):
        """W7-SESSCOPE: swap the parked conversation (the last Houdini session's, or the one before New conversation) back in as
        the live context, and draw it in the view (_replay_history), so the
        artist sees what the model holds."""
        worker = getattr(self, "_worker", None)
        from synapse.panel import prompt_drive
        if (worker is not None and worker.isRunning()) or prompt_drive.answer_on_its_way(self):
            self._chat.append_system_message("Still working on the last task. Stop it first, or wait.")
            return
        swapped = bool(getattr(self, "_messages", None))
        had_parked = False
        try:
            from synapse.server import session_store as _session_store
            # PUX-01: restore into the scene this conversation was loaded from.
            pinned = getattr(self, "_conversation_path", None)
            if swapped and not _session_store.save_conversation_pinned(self._messages, pinned):
                # On disk first, so the restore swaps it into the parked slot.
                # Unsaved, it would exist only in memory: keep it, restore nothing.
                self._chat.append_system_message(
                    "Could not save the current conversation, so nothing was restored.")
                return
            had_parked = _session_store.has_previous_conversation(
                path=pinned if isinstance(pinned, str) and pinned else None)
            if isinstance(pinned, str) and pinned:
                restored = _session_store.restore_previous_conversation(path=pinned)
            else:
                restored = _session_store.restore_previous_conversation()
        except Exception:
            restored = []
        try:
            if restored:
                self._messages = restored
                self._parked_previous = swapped
                self._render_check_latest = None        # its answer belongs to the conversation before
                # "State the exposure value" belongs to its conversation, so it swaps along.
                held, parked_hold = (getattr(self, name, False) is True
                                     for name in ("_exposure_deferred", "_parked_exposure_hold"))
                unasked = prompt_drive.UNASKED if prompt_drive.yes_waits(self) else ""
                prompt_drive.start_over(self)
                self._exposure_deferred, self._parked_exposure_hold = parked_hold, held
                self._rest_hints()
                self._forget_last_result()
                try:
                    self._replay_history(restored)
                except (RuntimeError, AttributeError, TypeError) as exc:
                    logger.debug("restored history not drawn: %s", exc)
                self._chat.append_system_message(
                    "Restored %d messages of the conversation before this one. New replies "
                    "continue from them." % len(restored)
                    + (" The conversation you were in is parked: 'Restore last "
                       "session' brings it back." if swapped else "") + unasked)
            elif had_parked:
                self._chat.append_system_message(
                    "Could not read the parked conversation, so it was left in "
                    "place on disk and the current one was kept.")
            else:
                self._chat.append_system_message("No parked previous session to restore.")
        except Exception:
            pass

    # ---------------------------------------------- conversation follows scene
    def _register_hip_cb(self):
        """PUX-01b: follow the scene. The conversation is pinned to the store
        it loaded from; these events move or rebind that pin. Feature-detected,
        like the selection callback; headless it is a no-op."""
        self._hip_cb = None
        try:
            import hou
            hip_file = getattr(hou, "hipFile", None)
            if hip_file is not None and hasattr(hip_file, "addEventCallback"):
                self._hip_cb = lambda event: self._on_hip_event(event)
                hip_file.addEventCallback(self._hip_cb)
                from synapse.core import scene_tie
                scene_tie.watch(hou)
                from synapse.touched import capture
                capture.watch(hou)
                self.destroyed.connect(partial(_remove_hip_callback, self._hip_cb))
                self._scene_file = hip_file.path()
        except Exception as exc:  # noqa: BLE001 -- the panel works without it
            logger.debug("hipFile callback not registered: %s", exc)

    def _on_hip_event(self, event):
        """File > Open (BeforeLoad ... AfterLoad) and File > New (AfterClear)
        rebind to the new scene's conversation; Save As carries this one to
        the new $HIP. A plain save leaves everything where it is."""
        try:
            import hou
            kinds = hou.hipFileEventType
            if event in (getattr(kinds, "AfterLoad", None), getattr(kinds, "AfterClear", None)):
                self._scenes_opened = getattr(self, "_scenes_opened", 0) + 1
                from synapse.core import scene_tie, undo_record
                # The undo list is that scene's own. Only a request whose own step opened it goes on.
                undo_record.new_scene(running=scene_tie.current() is not None)
                getattr(self, "_leave_scene", lambda: None)()
                self._scene_file = hou.hipFile.path()
            if event == getattr(kinds, "BeforeLoad", None):
                self._hip_loading = True
            elif event == getattr(kinds, "AfterLoad", None):
                self._hip_loading = False
                self._rebind_conversation()
                self._ask_about_copied_decisions()
            elif event == getattr(kinds, "AfterMerge", None):
                QTimer.singleShot(0, self._ask_about_merged_decisions)      # after every hook has seen it
            elif (event == getattr(kinds, "AfterClear", None)
                  and not getattr(self, "_hip_loading", False)):
                self._rebind_conversation()
                # After every hook: the memory still holds the scene before while this one runs.
                QTimer.singleShot(0, self, self._count_decisions)
            elif event == getattr(kinds, "AfterSave", None):
                # No save happens mid-load: a load that failed or was cancelled
                # without an AfterLoad no longer keeps File > New from rebinding.
                self._hip_loading = False
                self._follow_save_as()
                self._count_decisions()
                # Once the save is over: an autosave can go under another name for as long as it takes.
                QTimer.singleShot(0, self, self._say_layer_file)
        except Exception as exc:  # noqa: BLE001 -- a scene event must never break
            logger.warning("Conversation did not follow the scene change: %s", exc)

    def _leave_scene(self):
        """A request asked in the scene before ends here, and so does a question that waited in it.
        One whose own step opened this scene goes on (core/scene_tie.py)."""
        from synapse.core import scene_tie
        from synapse.panel import prompt_drive
        scene_tie.scene_opened()
        prompt_drive.scene_opened(self)
        worker = getattr(self, "_worker", None)
        if worker is not None and scene_tie.is_cut(worker):
            self._on_stop()

    def _ask_about_copied_decisions(self):
        """Not while a turn runs in the scene before: its end comes back here."""
        if getattr(self, "_conversation_rebind_pending", False):
            return
        try:
            from synapse.panel import decision_action
            decision_action.scene_opened(self)
        except Exception as exc:  # noqa: BLE001 -- the decisions still hold, as before
            logger.warning("Decisions that came along with this scene were not asked about: %s", exc)
        count = getattr(self, "_count_decisions", None)
        if count is not None:
            count()

    def _ask_about_merged_decisions(self):
        try:
            if getattr(self, "_worker", None) is not None:
                QTimer.singleShot(1000, self._ask_about_merged_decisions)   # not in the middle of a turn
                return
            from synapse.panel import decision_action
            decision_action.scene_merged(self)
        except Exception as exc:  # noqa: BLE001 -- the scene's own decisions are untouched
            logger.warning("Decisions of the merged scene were not offered: %s", exc)

    def _say_layer_file(self):
        try:
            import hou
            from synapse.panel import record_action
            said = record_action.saved_as(getattr(self, "_scene_file", ""), hou)
            self._scene_file = hou.hipFile.path()
            if said:
                self._chat.append_system_message(said)
        except Exception as exc:  # noqa: BLE001 -- the scene is saved all the same
            logger.warning("The new name of SYNAPSE's layer was not shown: %s", exc)

    def _follow_save_as(self):
        """Save As: move this conversation's files into the new $HIP/claude/,
        re-pin, and write the live chat there (an untitled store may never
        have been writable, so the files alone are not enough)."""
        if getattr(self, "_conversation_rebind_pending", False):
            return  # File > Open mid-turn: the turn's end binds to this scene
        from synapse.server import session_store as _session_store
        old = getattr(self, "_conversation_path", None)
        new = _session_store.conversation_path()
        if _session_store.same_store(old, new):
            return
        import os as _os
        _session_store.move_conversation(old, new)
        if old and _os.path.exists(old) and _os.path.exists(new):
            # The move failed partway (a locked file: antivirus, a sync
            # client) and left the destination's own chat unparked. Saving
            # here would write over it: stay with the source store instead.
            self._chat.append_system_message(
                "Could not move this conversation beside the saved scene (a file "
                "was in use). It stays with the previous scene's folder, and the "
                "chat already in the new folder was left as it is.")
            _session_store.save_conversation_pinned(self._messages, old)
            return
        self._conversation_path = new
        _session_store.save_conversation_pinned(self._messages, new)

    def _rebind_conversation(self):
        """File > Open / New: keep this chat in its own scene and load the new
        scene's conversation. A turn in flight would land its answer in
        whichever scene is pinned when it ends, so the rebind waits for it."""
        from synapse.server import session_store as _session_store
        old = getattr(self, "_conversation_path", None)
        new = _session_store.conversation_path()
        render = getattr(self, "_prompt_render", None)
        if render is not None and not _session_store.same_store(old, new):
            render.chat_changed()       # before the wait: a yes in this scene must not start it
        if getattr(self, "_worker", None) is not None:
            self._conversation_rebind_pending = True
            return
        self._conversation_rebind_pending = False
        from synapse.sight.last import remember as _remember_look
        _remember_look(None)        # it was about the other scene's picture
        self._render_check_latest = None        # and so is a check still running
        if _session_store.same_store(old, new):
            return
        if old:
            _session_store.save_conversation_pinned(self._messages, old)
        self._lines_to_keep = []
        self._parked_exposure_hold = False
        messages, scope = _session_store.load_conversation_scoped(path=new)
        from synapse.core.tool_results import cap_history as _cap_history
        self._messages = _cap_history(messages)
        self._conversation_path = new
        forget = getattr(self, "_forget_last_result", None)
        if forget is not None:
            forget()
        self._parked_previous = (scope == "previous_parked")
        if scope == "unreadable":
            self._chat.append_system_message(_session_store.CHAT_NOT_READ)
        try:
            if self._parked_previous:
                getattr(self._chat, "clear", lambda: None)()   # not this scene's chat
                self._announce_parked()
            elif self._messages:
                # The view shows this scene's conversation, not the last one's.
                replay = getattr(self, "_replay_history", None)
                if callable(replay):
                    replay(self._messages)
                self._chat.append_system_message(
                    "Scene changed - continuing this scene's conversation "
                    "(%d messages)." % len(self._messages))
            else:
                getattr(self._chat, "clear", lambda: None)()
                self._chat.append_system_message(
                    "Scene changed - this scene has no conversation yet.")
        except Exception as exc:  # noqa: BLE001 -- the notice is cosmetic
            logger.debug("Scene-change notice not shown: %s", exc)

    def _build_system_prompt(self):
        """SYNAPSE's identity + the 'act via tools, don't narrate' steering.
        The redesigned panel dropped this — with an empty system prompt the
        model EXPLAINS build requests instead of executing them (the artist
        sees 'processing… text, no nodes'). Reads live scene context on the
        main thread (this runs from the send handler), all best-effort."""
        overlay = getattr(self, "_system_prompt_overlay", "") or ""
        try:
            from synapse.panel.system_prompt import build_system_prompt
        except Exception as exc:
            return self._prompt_fallback(overlay, "import", exc)
        ctx = {}
        try:
            import hou
            from synapse.panel.open_network import open_networks
            from synapse.sight.last import context_line
            selection = [n.path() for n in hou.selectedNodes()]
            net, others = open_networks(hou, selection)
            ctx = {
                "network": net or "/obj",
                "also_open": others,
                "selection": selection,
                "frame": int(hou.frame()),
                "hip": hou.hipFile.basename(),
                "picture": context_line(),
            }
        except Exception:
            ctx = {}
        try:
            base = build_system_prompt(ctx)
        except Exception as exc:
            return self._prompt_fallback(overlay, "build", exc)
        # This turn is steered by the real prompt. Clearing the marker means a
        # LATER degradation is announced to the artist again rather than being
        # swallowed as "already reported".
        self._prompt_fallback_reason = None
        # L5-2: the active profile's overlay rides on top of the built prompt —
        # tone/pacing only, never capability (L5/L6).
        return (base + "\n\n" + overlay) if overlay else base

    def _prompt_fallback(self, overlay, branch, exc):
        """Declare a substituted system prompt, then return the same substitute.

        INTENT.md §6 — a substitution nobody is told about is the system
        claiming a state it has not earned; the steering prompt is UNAVAILABLE
        and must read that way. §4 — a degraded turn must be distinguishable
        from a healthy one, so the branch and the reason travel with the
        notice. §7 — "what is it doing" is an artist-facing question, so the
        chat says it too, not only the log.

        This reports; it does not steer. The returned prompt is byte-identical
        to what each fallback branch has always returned.
        """
        substitute = "overlay-only" if overlay else "empty"
        reason = "%s: %s" % (type(exc).__name__, exc)
        logger.warning(
            "panel: steering prompt UNAVAILABLE - branch=%s reason=%s - sending an "
            "%s system prompt; the model may explain build requests instead of "
            "executing them", branch, reason, substitute)
        # Announce every degradation, not every turn: the log carries the full
        # per-turn record, the chat carries the transition into degraded state.
        signature = (branch, reason)
        if getattr(self, "_prompt_fallback_reason", None) != signature:
            self._prompt_fallback_reason = signature
            try:
                self._chat.append_system_message(
                    "Steering prompt UNAVAILABLE (branch=%s, %s) - this turn runs on "
                    "an %s system prompt, so build requests may be explained instead "
                    "of executed." % (branch, reason, substitute))
            except Exception:
                logger.warning("panel: could not surface the prompt fallback to chat",
                               exc_info=True)
        return overlay

    def _start_worker(self):
        connection = getattr(self, "_task_connection", None)
        if connection is None:
            raise RuntimeError("A panel task needs an approved connection.")
        admission = getattr(self, "_worker_admission", None)
        if admission is None:
            raise RuntimeError("A panel task needs an exclusive worker admission.")
        # Addendum 3.6 (2026-09-05): never a second worker into the same
        # transcript. While one streams, a new turn (send, revert) waits.
        w = getattr(self, "_worker", None)
        if w is not None and hasattr(w, "isRunning") and w.isRunning():
            logger.warning("panel: _start_worker refused - a turn is still streaming")
            try:
                self._chat.append_system_message(
                    "Still working on the last turn - Stop it first, or wait.")
            except Exception:
                pass
            return False
        if ClaudeWorker is None:
            try:
                self._chat.append_system_message(
                    "We hit a snag — the chat worker isn't available in this build."
                )
            except Exception:
                pass
            return
        self._stream_buf = []
        self._streaming_started = False
        self._turn_tools = []        # P2: fresh turn — the result surface's producer
        self._last_tool = None       # C8: fresh run — no stale in-flight tool name
        self._set_thinking(True)
        self._set_busy(True)
        # FRZ probe 1 (SEND). All of this runs on the main thread the instant the
        # artist presses send: _build_system_prompt() (which does unmarshalled
        # hou.* reads), _make_provider(), and ClaudeWorker.__init__ — which
        # resolves the worker's own filtered roster (get_anthropic_tools_for_worker,
        # cached per policy mode; BP9-WORKER: the full 143-schema roster is no
        # longer passed in from here) and whose `copy.deepcopy(messages)`
        # (claude_worker.py) deep-copies every
        # prior tool_result payload of the session on THIS thread. Cost therefore
        # grows with conversation length, which is the scaling law payload_chars is
        # here to expose.
        # SIZE PROXY, deliberately cheap: payload_chars carries the conversation's
        # MESSAGE COUNT here, not a character count. Summing len(str(m)) over the
        # history would cost O(conversation) on the very thread being measured —
        # an instrument that costs as much as the thing it measures corrupts its
        # own reading. Turn count is O(1) and is the axis deepcopy cost scales on.
        with _timed_phase("send") as _frz_send:
            _frz_send.set_sizes(payload_chars=len(self._messages or ()))
            system = self._build_system_prompt()
            # Interactive panel — the artist is in the loop for creative intent,
            # but the WORKER (an LLM) may not self-authorize gated ops.
            # Joe DECIDE 2026-08-18 (ENG-INJ-GATE-OFF): consent posture = ON.
            # The worker-policy allowlist (denies review/approve/critical gates:
            # execute_python/execute_vex, delete_node, renders, exports, prunes,
            # PDG cooks — fails closed on unknown tools) now binds this path too.
            # A denied op is refused with a reason (worker_policy) and the artist
            # runs it in the native Houdini UI, not through the panel worker.
            # The /mcp bridge is no consent gate either: get_process_bridge
            # builds it auto-approve (shared/bridge.py; denial text d5d2b415).
            # BP9-WORKER: tools=None → the worker resolves its own filtered
            # roster (get_anthropic_tools_for_worker), so the LLM never sees a
            # schema the allowlist would deny at dispatch.
            self._worker = ClaudeWorker(self._messages, system_prompt=system,
                                        tools=None, parent=None,
                                        enforce_worker_policy=True,
                                        provider=connection.provider)
            from synapse.panel import exposure_hold, move_recovery
            move_recovery.bind(self, self._worker)
            earlier = getattr(self, "_answered_request", "")
            if earlier:
                exposure_hold.bind_to_both(self._worker, self._last_request_text, earlier, self)
            else:
                exposure_hold.bind(self._worker, getattr(self, "_last_request_text", ""), self)
            from synapse.panel import prompt_drive
            self._worker._asks_before_undoing = prompt_drive.enabled()
            self._worker._asks_why = bool(getattr(self, "_scene_read", ""))
            from synapse.panel import decision_action
            decision_action.bind(self, self._worker)
            self._worker._earlier_edits = list(getattr(self, "_last_edits", None) or ())
            from synapse.core import scene_tie
            self._worker._scene_tie = scene_tie.Tie()
            logger.info("Worker roster at send: %d tools",
                        len(getattr(self._worker, "_tools", None) or ()))
        # The selection, current node and view as the artist left them when
        # they sent. A build in this turn frames its nodes only while all three
        # are still this; once the artist touches the network, it is theirs.
        try:
            from synapse.server import ui_hands
            ui_hands.mark_seen()
        except Exception:
            logger.debug("ui_hands baseline not taken", exc_info=True)
        self._worker.token_received.connect(self._on_token)
        self._worker.stream_done.connect(self._on_done)
        self._worker.stream_error.connect(self._on_error)
        if self._tool_executor is not None:
            self._worker.tool_requested.connect(self._tool_executor.execute_tool)
        self._worker.tool_status.connect(self._on_tool_status)
        self._worker.render_receipt.connect(self._on_render_receipt)
        self._worker.render_check_due.connect(self._on_render_check_due)
        self._worker.integrity_updated.connect(self._on_integrity)
        self._worker.activity_changed.connect(self._on_activity)
        # Capture THIS binding, never a later selection. Release only when the
        # worker thread has actually finished (including close/headless finish).
        # Qt does not keep this plain Python bound-method receiver alive. The
        # panel can drop it in stream_done before the queued finished callback.
        from functools import partial
        self._worker.finished.connect(partial(type(connection).release, connection))
        self._worker.finished.connect(self._on_worker_thread_finished, Qt.QueuedConnection)
        self._worker.finished.connect(partial(_release_panel_worker, self._worker))
        worker = self._worker
        _ACTIVE_PANEL_WORKERS.bind(admission, worker)
        try:
            worker.start()
        except Exception:
            # A failed return from start is not proof that the thread stopped.
            # Keep a running worker owned until its existing finished callback.
            if not worker.isRunning():
                _release_panel_worker(worker)
                if getattr(self, "_worker", None) is worker:
                    self._worker = None
            raise

    def _on_activity(self, text):
        face = getattr(self, "_work_face", None)
        if face is not None:
            face.set_activity(text)
        from synapse.panel import activity
        if text != activity.WAITING or getattr(self, "_stopping", False):
            self._end_waiting()
            return
        begin = getattr(self._chat, "begin_waiting", None)
        if begin is not None:
            provider = getattr(getattr(self, "_task_connection", None), "provider", None)
            loading = getattr(provider, "model_not_loaded", False) is True
            if loading:
                provider.model_not_loaded = False       # this request loads it; the next wait is ordinary
            begin(activity.NOT_LOADED_LINE if loading else activity.WAITING_LINE)

    def _end_waiting(self):
        end = getattr(getattr(self, "_chat", None), "end_waiting", None)
        if end is not None:
            end()

    # -- what the empty box says ----------------------------------------------
    _EMPTY_HINT = "Type a request first"

    def _hint_answered(self):
        self._input.say("")

    _rest_hints = _hint_answered

    def _on_worker_finished(self, worker, connection):
        # Aborting intentionally omits stream_done in the existing worker.
        # The thread's terminal event is still authoritative for UI cleanup.
        if (worker is not getattr(self, "_worker", None)
                or getattr(self, "_task_connection", None) is not connection):
            return
        if getattr(worker, "_abort", False):
            # Before _on_done, which may follow the artist into another scene. A held change
            # asks its question next, and the answer to that goes in the prompt.
            back = "" if getattr(worker, "_held_call", None) else getattr(self, "_draft_back", lambda: "")()
            self._on_done()
            from synapse.core import scene_tie
            from synapse.panel.history_view import STOPPED_LINE, left_said
            if scene_tie.is_cut(worker):        # the chat is the new scene's by now
                self._chat.append_system_message(left_said(getattr(self, "_last_request_draft", None)
                                                           or getattr(self, "_last_request_text", "")))
                return
            self._chat.append_system_message(STOPPED_LINE + back)      # the worker stored it, without "back"
        else:
            self._on_error("The task ended without a completion receipt.")

    def _on_worker_thread_finished(self):
        worker = self.sender()
        connection = getattr(self, "_task_connection", None)
        if connection is not None and worker is getattr(self, "_worker", None):
            self._on_worker_finished(worker, connection)

    def _on_token(self, tok):
        if not getattr(self, "_streaming_started", False):
            # first token: the toy hands off to live streaming text
            self._streaming_started = True
            self._set_thinking(False)
            try:
                self._chat.begin_stream()
            except Exception:
                pass
        self._stream_buf.append(tok)
        try:
            # FRZ probe 2 (STREAM). Fires once per SSE delta, so this is recorded as
            # an AGGREGATE — the module accumulates count/sum/max and only logs a
            # line when a single delta crosses the slow threshold. A per-call log at
            # token cadence would itself become the freeze.
            with _timed_phase("stream", payload_chars=len(tok or "")):
                self._chat.stream_chunk(tok)
        except Exception:
            pass

    def _on_done(self):
        sender = getattr(self, "sender", lambda: None)()
        if (sender is not None and ClaudeWorker is not None and isinstance(sender, ClaudeWorker)
                and sender is not getattr(self, "_worker", None)):
            return
        text = "".join(self._stream_buf).strip()
        if getattr(getattr(self, "_worker", None), "_save_offer", ""):
            # The offer under the reply says the same, with a way to do it.
            from synapse.panel import result_block, save_claims
            text = result_block.without(text, (save_claims.NOTHING_SAVED_YET,))
        connection = getattr(self, "_task_connection", None)
        if connection is not None:
            connection.revoke()
        signed = connection.spec.identity if connection else self._author_token()
        if getattr(self, "_streaming_started", False):
            # finalize the live stream → fully formatted (links, code blocks)
            try:
                # FRZ probe 3 (FINALIZE) — the fattest single main-thread event on
                # the result path: removeSelectedText over the whole streamed span,
                # then the four-regex formatter, then a full insertHtml re-layout.
                # NOTE: this phase strictly CONTAINS the "append" phase recorded
                # inside ChatDisplay.append_synapse_message; the two are nested, not
                # disjoint, and must not be summed.
                with _timed_phase("finalize", payload_chars=len(text or "")):
                    self._chat.end_stream(text if text else None, signed=signed)
            except Exception:
                pass
        else:
            # no text tokens (e.g. a tool-only turn) → just stop + append
            self._set_thinking(False)
            if text:
                try:
                    self._chat.append_synapse_message(text, signed=signed)
                except Exception:
                    pass
        if self._worker is not None:
            try:
                messages = self._worker.get_terminal_messages()
                if messages is not None:
                    self._messages = messages
                # Without a copy of the chat too, or the next task's reply would get them.
                getattr(self, "_store_kept_lines", lambda: None)()
            except Exception:
                pass
        # Session survival (R.2): persist the completed transcript so a reopen —
        # even one after the panel was closed while this turn finished headless —
        # restores the full conversation. Best-effort; keyed by the HIP the
        # conversation was loaded under (PUX-01).
        try:
            from synapse.server import session_store as _session_store
            if _session_store.save_conversation_pinned(
                    self._messages, getattr(self, "_conversation_path", None)) is False:
                self._chat.append_system_message(_session_store.CHAT_NOT_SAVED)
        except Exception:
            pass
        self._set_busy(False)
        if getattr(self, "_decision_told", False) is True:
            from synapse.panel import decision_action
            decision_action.turn_ended(self)
        # What follows works on the nodes this turn made. In another scene they aren't there, and
        # nodes of the same name may be.
        from synapse.core import scene_tie
        left = scene_tie.is_cut(getattr(self, "_worker", None))
        layer = None if left else getattr(self, "_own_layer_after_turn", None)
        if layer is not None:
            layer()
        # Organise before the receipt's undo snapshot, so a tidy step, when there is
        # one, is part of what this turn left on the stack. Stub hosts carry no such method.
        organise = None if left else getattr(self, "_organise_after_turn", None)
        if organise is not None:
            organise()
        # Use the same edit evidence for the receipt and the Work face.
        # Best-effort like every seam in this method: a completion must never
        # fail on the receipt (duck-typed completions carry no slot).
        receipt = None if left else getattr(self, "_show_turn_end_receipt", None)
        if receipt is not None:
            receipt()
        # BP2-PANELTRUTH T2 / W5-PANEL item 3: the completed task's real token
        # receipt (usage_sink) now lands on the TOKEN face + the rail meter/pill
        # — event-driven from completion here, NEVER a QTimer (V3: a probe must
        # not trip the rate limit it reports on). Best-effort; never breaks the
        # completion path.
        # The receipt row just shown takes height from the chat view, which
        # leaves the new reply below the fold: scroll once layout has settled.
        try:
            # An offer or a question comes after the reply, so then the end has to show.
            asks = any(getattr(self._worker, name, None) for name in ("_held_call", "_save_offer"))
            QTimer.singleShot(0, self, partial(self._show_finished_reply, "" if asks else text))
        except (RuntimeError, AttributeError, TypeError, NameError) as exc:  # stub hosts
            logger.debug("chat scroll not scheduled: %s", exc)
        self._refresh_token_surfaces()
        finished = self._worker
        self._task_connection = None
        self._worker = None
        self._refresh_engine_selector()
        self._last_edits = [] if left else getattr(finished, "_turn_edits", None) or []
        from synapse.panel import worked_on
        worked_on.edited(self)
        if left:
            pass                                # its questions were about the scene before
        elif getattr(finished, "_held_call", None):
            from synapse.panel import prompt_drive
            prompt_drive.hold(self, finished._held_call)
        elif getattr(finished, "_save_offer", ""):
            from synapse.panel import decision_action
            decision_action.offer(self, finished._save_offer)
        else:
            from synapse.panel import exposure_offer
            exposure_offer.after_answer(self, stopped=getattr(finished, "_abort", False) is True or not text)
        if getattr(self, "_order_used", None):      # was the model stopped from setting a decided value?
            from synapse.panel import decision_used
            if not left:
                decision_used.ended(self, finished)
            self._order_used = None
        if not left:
            from synapse.panel import decision_action
            decision_action.after_the_turn(self, finished)
        count = getattr(self, "_count_decisions", None)
        if count is not None:
            count()                             # the model can save one too
        if getattr(self, "_conversation_rebind_pending", False):
            # PUX-01b: the scene changed during this turn; the turn is saved
            # to its own scene above, so the panel can follow now.
            try:
                self._rebind_conversation()
                self._ask_about_copied_decisions()
            except Exception as exc:  # noqa: BLE001 -- completion must not fail
                logger.warning("Conversation did not follow the scene change: %s", exc)

    def _own_layer_after_turn(self):
        try:
            import hou
            from synapse.panel import record_action
            worker = getattr(self, "_worker", None)
            said = getattr(worker, "layer_said", None)
            if not isinstance(said, str):       # the worker couldn't: Houdini was busy
                check = getattr(worker, "last_turn_check", None)
                made = check.get("made") if isinstance(check, dict) else None
                said = record_action.after_turn(made, hou) if made else ""
            if said:
                self._chat.append_system_message(said)
        except Exception as exc:  # noqa: BLE001 -- the turn's receipt still has to come
            logger.warning("new work was not put on SYNAPSE's layer: %s", exc)

    def _organise_after_turn(self):
        """Colour, box and note the nodes this turn made, unless the artist
        turned that off (no model call). Never raises into the completion path."""
        try:
            from synapse.panel import settings as _pset
            if not _pset.organise_builds():
                return
            import hou
            from synapse.panel import organise_hook
            results = organise_hook.organise_after_turn(
                getattr(getattr(self, "_worker", None), "last_turn_check", None),
                hou, enabled=True)
            for result in results:
                if result.get("status") == "failed":
                    self._chat.append_system_message(
                        "Organise after build stopped partway: %s. %s" % (
                            result["reason"],
                            "It is one step in Houdini's Undo history." if result.get("undo_step", True)
                            else "It has no Undo step of its own. Undoing the build takes the nodes away."))
        except Exception as exc:  # noqa: BLE001 -- a tidy pass must never cost the receipt
            logger.warning("organise after build skipped: %s", exc)

    def _set_organise_builds(self, enabled):
        from synapse.panel import settings as _pset
        st = _pset.load_settings()
        st["organise_builds"] = bool(enabled)
        _pset.save_settings(st)

    def _refresh_token_surfaces(self):
        """Push the last task's per-task token receipt (usage_sink) onto the
        TOKEN face and the rail meter + pill on TASK COMPLETION.

        Called from _on_done only — event-driven, never a timer (V3; the TOKEN
        face is likewise refreshed on OPEN, see _show_token_face). UNKNOWN stays
        UNKNOWN: an unmeasured task leaves the meter empty and the pill at its
        base label, never a fabricated figure and never a fuel-gauge bar (R162 /
        V3-F4). All best-effort so a completed turn never breaks on the read-out.
        The display rule is pure (token_readout); this method only supplies the
        live surfaces."""
        try:
            from synapse.panel import token_readout
        except Exception:
            return
        face = getattr(self, "_token_face", None)
        meter = getattr(self, "_meter_lbl", None)
        pills = getattr(self, "_face_pills", None)
        pill = pills.get("token") if isinstance(pills, dict) else None
        token_readout.refresh_surfaces(face=face, meter=meter, pill=pill)

    def _show_turn_end_receipt(self):
        """The turn receipt as a turn ends, finished or stopped on an error:
        the worker builds last_turn_check on both paths, so an error turn shows
        what it made before the stop."""
        # With nothing selected, Flow moves only the nodes recorded here.
        try:
            from synapse.panel.flow_button import remember_made
            remember_made(getattr(getattr(self, "_worker", None), "last_turn_check", None))
        except Exception as exc:  # noqa: BLE001 -- the receipt below must still show
            logger.debug("Flow did not record this turn's nodes: %s", exc)
        try:
            # Final label snapshot for stale receipt detection only.
            from synapse.panel import turn_revert
            self._turn_undo_after = turn_revert.snapshot(turn_revert.hou_undos())
        except Exception as exc:  # noqa: BLE001
            logger.debug("turn undo snapshot failed: %s", exc)
            self._turn_undo_after = None
        try:
            credit = self._turn_evidence()[0]
            fill = getattr(self, "_fill_turn_receipt", None)
            if fill is not None:
                # The worker's turn check (tool results only; the scene half
                # runs in _fill_turn_receipt). None on a worker without it.
                check = getattr(getattr(self, "_worker", None), "last_turn_check", None)
                fill(credit, check, self._turn_attempts())
            elif credit:
                self._show_turn_receipt(len(credit))
            else:
                self._hide_turn_receipt()
        except Exception:
            pass

    def _put_back(self, line, files=(), to_model=False):
        """A line that was not answered goes back in the prompt, with its attachments, and
        nothing is sent. Something typed since stays as it is."""
        box = getattr(self, "_input", None)
        if box is None or not line or box.toPlainText().strip():
            return False
        box.setPlainText(line)
        box.moveCursor(QtGui.QTextCursor.End)
        # A line written for the model is one again when it is sent from the prompt.
        self._line_for_model = line.strip() if to_model else None
        if files and not self._pending_context:
            self._pending_context = list(files)
            self._sync_attachment_button()
        return True

    def _draft_back(self, msg=""):
        """After a request that failed or was stopped: put it back, and return the words that
        say so. They are not stored with the chat, since a reopened prompt is empty."""
        from synapse.model_access import SEND_AGAIN
        if getattr(self, "_conversation_rebind_pending", False):    # not into another scene's prompt
            return ""
        line = getattr(self, "_last_request_draft", None) or getattr(self, "_last_request_text", "")
        if self._put_back(line, getattr(self, "_last_request_files", None),
                          getattr(self, "_last_request_to_model", False)):
            return " Your request is back in the prompt."
        if line and SEND_AGAIN in str(msg) and self._input.toPlainText().strip() != line:
            return " The prompt keeps what you typed since. This request is above."
        return ""

    def _on_error(self, msg):
        sender = getattr(self, "sender", lambda: None)()
        if (sender is not None and ClaudeWorker is not None and isinstance(sender, ClaudeWorker)
                and sender is not getattr(self, "_worker", None)):
            return
        connection = getattr(self, "_task_connection", None)
        if connection is not None:
            connection.revoke()
        # The worker publishes this snapshot before any terminal signal. Never
        # read its live list while an error/finished event is still in flight.
        worker = getattr(self, "_worker", None)
        if worker is not None:
            try:
                messages = worker.get_terminal_messages()
                if messages is not None:
                    self._messages = messages
                waiting = bool(getattr(self, "_lines_to_keep", None))
                getattr(self, "_store_kept_lines", lambda: None)()
                if messages is not None or waiting:
                    from synapse.server import session_store as _session_store
                    if _session_store.save_conversation_pinned(
                            self._messages, getattr(self, "_conversation_path", None)) is False:
                        self._chat.append_system_message(_session_store.CHAT_NOT_SAVED)
            except Exception:
                pass
        self._set_thinking(False)
        if getattr(self, "_streaming_started", False):
            try:
                connection = getattr(self, "_task_connection", None)
                self._chat.end_stream("".join(self._stream_buf).strip() or None,
                                      signed=connection.spec.identity if connection else None)
            except Exception:
                pass
        back = getattr(self, "_draft_back", lambda _msg: "")(msg)
        try:
            from synapse.panel.history_view import ERROR_LINE
            self._chat.append_system_message(ERROR_LINE % msg + back)  # the worker stored it, without "back"
        except Exception:
            pass
        self._set_busy(False)
        if getattr(self, "_decision_told", False) is True:
            from synapse.panel import decision_action
            decision_action.turn_ended(self, finished=False)
        self._order_used = None                 # nothing is offered for an order that failed
        # A start that failed before a worker existed has no new receipt.
        receipt = getattr(self, "_show_turn_end_receipt", None)
        if receipt is not None and worker is not None:
            receipt()
        self._refresh_token_surfaces()
        self._task_connection = None
        self._worker = None
        self._refresh_engine_selector()
        if getattr(self, "_conversation_rebind_pending", False):
            # PUX-01b: the scene changed during this turn; the turn is saved
            # to its own scene above, so the panel can follow now.
            try:
                self._rebind_conversation()
                self._ask_about_copied_decisions()
            except Exception as exc:  # noqa: BLE001 -- completion must not fail
                logger.warning("Conversation did not follow the scene change: %s", exc)

    def _on_tool_status(self, name, phase, _detail):
        if is_cookish_tool is not None and is_cookish_tool(name):
            self._watch_cook(phase, _detail)
        getattr(self, "_end_waiting", lambda: None)()
        if phase == "running":
            self._last_tool = name          # C8: remember what's in flight for Stop
            # H3b: also remember WHERE. _detail is json.dumps(tool_input)[:120]
            # — often truncated, so the reader handles fragments (direct_tool).
            if extract_node_path is not None:
                try:
                    self._last_tool_node = extract_node_path(_detail)
                except Exception:
                    self._last_tool_node = None
        # TT-2: "warn" is a tool that ran but reported misses (cook_error,
        # parms_missed, ...). It gets the HOT_SOFT dot and no DECISION credit.
        verb = {"running": "running", "done": "ok", "warn": "warn",
                "error": "failed"}.get(phase, phase)
        # P2: accumulate what the turn actually DID. Every terminal tool result
        # is recorded once, in order, so _populate_review has something real to
        # credit. Before this the result surface had no producer at all and five
        # of its eight setters were unreachable from product code.
        if phase in ("done", "warn", "error"):
            try:
                self._turn_tools.append((name, verb, _detail))
            except Exception:
                pass
        # bc-wave BC-2: tool names no longer write the rail sentence - the
        # Work face's plan already carries them; the rail says one truth.
        wf = getattr(self, "_work_face", None)
        if wf is not None:
            wf.set_tool_status(name, verb, _detail)   # feed the plan-with-progress
        # A render's TRUTH is no longer guessed here: the RETINA T0 receipt flows
        # from the worker via render_receipt → _on_render_receipt. The old argless
        # quality-flag path is gone — it hardwired a BL-007 FAIL (empty output
        # path) beside a good render.
        # No auto-switch (same-pane law): a live tool feeds the Work face's plan
        # + the rail mark; the artist switches to Work to watch when they choose.

    def _on_stop(self):
        _revoke_model_connections(getattr(self, "_permission_connections", ()))
        # Honest Stop: abort the loop, but DO NOT claim idle — Houdini may still be
        # finishing the in-flight tool (abort is cooperative; it takes effect at the
        # next tool/iteration boundary). Stay busy and say "Stopping…"; the worker
        # emits stream_done / stream_error when it actually stops, which resets to
        # idle via _on_done / _on_error. (Cancelling the in-flight tool itself —
        # tops_cancel_cook / render cancel — must run off the UI thread against a live
        # bridge; deferred to the bridge-live pass, see Ledger.)
        if self._worker is not None:
            self._worker.abort()
        self._stop_btn.setEnabled(False)    # the press registered — avoid a confusing re-press
        # bc-wave BC-2: the sentence says 'Stopping…' (inside its floor); the
        # in-flight tool it waits on is named in the sentence's tooltip and
        # on the Work face's plan, never as rail text that would elide.
        self._stopping = True
        self._header_status.setToolTip(
            "Waiting on %s" % (self._last_tool or "the current tool"))
        self._set_header("working", _STOPPING_PHRASE)

    def _set_busy(self, busy):
        self._send_btn.setEnabled(not busy)
        self._stop_btn.setEnabled(busy)
        self._stop_btn.setVisible(busy)   # Stop is state-gated to working only
        self._connect_btn.setVisible(True)
        self._connect_btn.setEnabled(not busy)
        # state→Work-sub-state edges. Quiet state never moves the visible face
        # (v9.1 · only an ACTIONABLE consent gate auto-surfaces — see
        # _on_gate_raised). A new work cycle shows the cook sub-state; finishing
        # fills the done payoff and lifts the RAIL MARK to 'done' as the quiet
        # ready-result signal (a plain answer never changes the view).
        if busy and not self._was_busy:
            self._stopping = False
            self._turn_state = "working"
            self._set_work_substate("cook")
        elif not busy and self._was_busy:
            # FRZ probe 4 (REVIEW). Last main-thread work of the turn and the only
            # one that destroys and rebuilds widgets (face_review._clear → takeAt +
            # setParent(None) + deleteLater per row), so it is the natural suspect
            # for a tail stall that reads as "and then it recovers".
            with _timed_phase("review"):
                self._populate_review()  # fill verdict + provenance for the payoff
            self._set_work_substate("done")
            self._stopping = False
            self._turn_state = "done"
        elif busy:
            self._turn_state = "working"
        else:
            self._turn_state = "idle"
        self._was_busy = busy
        self._refresh_sight()             # a turn can pause Sight
        self._render_state()

    def _render_state(self):
        """The rail's one sentence, from the panel's state (bc-wave BC-2).

        Precedence: a turn in flight (working / stopping) > a finished turn
        (done: 'Result ready') > the connection truth at rest (disconnected
        'Not connected' / warning 'Worth a look' / connected 'Ready'). The
        idle phrase is never shown on its own - at rest the truth IS the
        connection, so boot reads exactly STATUS['disconnected'] and nothing
        else says 'nothing yet' (F14). Every phrase is inside the sentence's
        floor, so it never elides.

        joe-five J1: one status decision, then the two readouts that share
        it — the mark + sentence (``_set_header``) and the model token's
        liveness colour (``_render_token_state``). Every context tick lands
        here, so the token can never hold a stale green."""
        if getattr(self, "_was_busy", False):
            status = "working"
            phrase = _STOPPING_PHRASE if getattr(self, "_stopping", False) else None
        elif getattr(self, "_turn_state", "idle") == "done":
            status, phrase = "done", _DONE_PHRASE
        else:
            status = getattr(self, "_conn_state", "disconnected")
            if status not in t.STATUS:
                status = "disconnected"
            phrase = None
        self._set_header(status, phrase)
        self._render_token_state()

    def _render_token_state(self):
        """Keep liveness metadata and truthful tooltips on the model selector.

        Soft Editorial gives model selection a stable blue-green identity.
        The status sentence and mark carry activity; the tooltip still explains
        missing connections and keys. No model request is made here.
        """
        lbl = getattr(self, "_author_lbl", None)
        if lbl is None:
            return
        conn = getattr(self, "_conn_state", "disconnected")
        reachable = conn in ("connected", "warning")
        if getattr(self, "_was_busy", False):
            state, reason = "working", None
        elif reachable and getattr(self, "_engine_keyed", False):
            state, reason = "live", None
        elif not reachable:
            state, reason = "off", "Not connected"
        else:
            pid = (getattr(self, "_provider_id", "claude") or "claude").strip().lower()
            state, reason = "off", getattr(self, "_engine_withheld", None) or "No key for %s" % pid
        tip = "Engine & model - click to switch"
        detail = getattr(self, "_model_connection_detail", "")
        if detail:
            tip += "\n\n" + detail
        lbl.setToolTip(tip if reason is None else "%s\n%s" % (tip, reason))
        if lbl.property("liveness") != state:
            lbl.setProperty("liveness", state)
            try:
                st = lbl.style()
                st.unpolish(lbl)
                st.polish(lbl)
            except Exception:
                pass

    def _set_header(self, status, phrase=None):
        """Low-level writer: the mark takes ``status``; the sentence takes
        ``phrase`` (default: the STATUS phrase for ``status``)."""
        if phrase is None:
            phrase = t.STATUS.get(status, ("", "", ""))[2]
        can_stop = status == "working" and self._stop_btn.isEnabled()
        if can_stop and not self._mark.halt_available():
            self._mark.begin_cycle()
        self._mark.set_state(status)
        self._mark.set_halt_handler(
            self._stop_btn.click if can_stop else None)
        self._header_status.setText(phrase)
        if phrase == _STOPPING_PHRASE:
            getattr(self, "_end_waiting", lambda: None)()   # nothing is waited for any more
        if status != "working":
            self._header_status.setToolTip("")

    def _update_context(self):
        """Refresh the context ribbon + connection footer — OFF the Qt/main thread.

        W2-S5: the three live reads (``hou.frame()`` / ``hou.selectedNodes()`` /
        ``hou.hipFile.basename()``) used to run INLINE here on the Qt/main thread,
        unmarshalled — the W1-MTFIX crash-path class. They now run via
        ``ws_bridge.gather_context_off_main`` (a daemon thread → ``run_on_main``
        DEFERRED path, bounded + interleaved with UI events), and the result is
        marshalled back to the Qt thread through the ``_context_ready`` queued
        signal, where ``_apply_context`` renders the ribbon + health strip.

        ``import hou`` below is the availability guard ONLY — it makes no data
        read; the standalone message is unchanged. Content, cadence (2s), and
        consumers are identical to before; only the thread the reads run on
        changed. On a busy main thread the gather sheds and the last-rendered
        ribbon is kept (advisory), mirroring the poll/send freeze-hardening.
        """
        try:
            from synapse.panel import health_strip as _hs
            _unmeasured = _hs.UNMEASURED
        except Exception:
            _unmeasured = None
        try:
            import hou  # noqa: F401 — availability guard only (see docstring);
            # the three data reads run off-main in gather_context_off_main below.
        except Exception:
            self._ctx_label.setText("standalone — no Houdini")
            self._update_health_strip(_unmeasured, _unmeasured)  # no hou → cells stay UNKNOWN
            return
        try:
            from synapse.panel.ws_bridge import gather_context_off_main
        except Exception:
            return  # ws_bridge unavailable → keep the last-rendered ribbon
        gather_context_off_main(self._context_ready.emit)

    def _apply_context(self, ctx):
        """Render the ribbon + health strip from an off-main context gather.

        Runs on the Qt/main thread (queued ``_context_ready`` delivery), so this
        is the ONLY place the tick touches Qt widgets. ``ctx`` is the dict from
        ``ws_bridge._gather_context_on_main_thread`` — keys ``selected_nodes``
        (node paths), ``current_network``, ``scene_file`` (full path), ``frame``
        (float), and ``undo_labels`` (the undo history, for the turn receipt
        only). The ribbon/strip content is byte-identical to the former inline
        computation: ``scene_file`` basename == ``hipFile.basename()`` and the
        first selection's parent path == ``sel[0].parent().path()`` were both
        confirmed on live H22.0.400 (W2-S5 probe).
        """
        # Each read reports from a thread of its own, so an older read can arrive
        # after a newer one. It is dropped: it would put back old scene facts and
        # could hide the receipt of a turn that finished after it was taken.
        read_no = ctx.get("read_no") if isinstance(ctx, dict) else None
        if read_no is not None:
            if read_no < getattr(self, "_ctx_read_no", 0):
                return
            self._ctx_read_no = read_no
        try:
            from synapse.panel import health_strip as _hs
            _unmeasured = _hs.UNMEASURED
        except Exception:
            _unmeasured = None
        conn = _unmeasured
        proj = _unmeasured
        try:
            frame = int(ctx.get("frame") or 0)
            sel = ctx.get("selected_nodes") or []
            scene_file = ctx.get("scene_file") or ""
            _hip = scene_file.rsplit("/", 1)[-1] if scene_file else None
            # project / show name — the hip basename, or None when the scene is
            # untitled (a MEASURED quiet state, not the same as "not measured").
            proj = None if (not _hip or _hip == "untitled.hip") else _hip
            if sel:
                # parent path of the first selection == sel[0].parent().path()
                # (string-derived from the node path; W2-S5 live-verified).
                where = sel[0].rsplit("/", 1)[0] or "/"
                txt = "%s · %d selected · f%d" % (where, len(sel), frame)
            else:
                txt = "%s · f%d" % (_hip or "untitled.hip", frame)
            self._ctx_label.setText(txt)
            if self._gate_stale_reason:
                # M3-A: a disarmed phantom-API gate must be LOUD, not a
                # one-line console warning the week API drift peaks. The
                # sentence says 'Worth a look'; the reason rides its tooltip.
                self._conn_state = "warning"
                self._foot_dot.set_status("warning")
                self._foot_label.setText("Houdini · API gate stale")
                conn = "warning"
            else:
                self._conn_state = "connected"
                self._foot_dot.set_status("connected")
                self._foot_label.setText("Houdini")
                conn = "ok"
            # bc-wave BC-2: the connection truth reads through the ONE state
            # sentence (precedence in _render_state), not a second label.
            self._render_state()
            if conn == "warning" and not self._was_busy:
                self._header_status.setToolTip(
                    "API gate stale: %s" % self._gate_stale_reason)
        except Exception:
            pass
        self._look_for_offers(ctx)
        # STALERECEIPT: the same read carries the undo history's labels. A
        # block of its own, so a failure here never costs the ribbon above.
        try:
            self._retire_stale_receipt(ctx)
        except Exception as exc:  # noqa: BLE001 -- the receipt stays
            logger.debug("stale receipt check failed: %s", exc)
        self._update_health_strip(conn, proj)

    def _look_for_offers(self, ctx):
        """While the welcome shows, find out what it can offer to do with the open scene."""
        try:
            from synapse.panel import welcome_offer
            scene = ctx.get("scene_file") or ""
            seen = getattr(self, "_offers_seen", None)      # (scene, when, what was found)
            # The first look comes before the panel is on screen, so the offers arrive with the welcome.
            if seen is not None and (not self._chat.welcome_shown() or not welcome_offer.due(
                    seen[0] != scene, seen[2], time.monotonic() - seen[1])):
                return
            self._offers_seen = (scene, time.monotonic(), seen[2] if seen else None)
            welcome_offer.look(self._offers_ready.emit, getattr(self, "_conversation_path", None))
        except Exception as exc:  # noqa: BLE001 -- the welcome stands without offers
            logger.debug("no offers for the welcome: %s", exc)

    def _apply_offers(self, facts):
        from synapse.panel import prompt_drive, welcome_offer
        from synapse.scene_recipes.surface import enabled as setups
        scene, when, _ = getattr(self, "_offers_seen", None) or ("", 0.0, None)
        self._offers_seen = (scene, when, facts)
        self._input.offers.set_offers(
            welcome_offer.choose(facts, typed=prompt_drive.enabled(), setups=setups()), welcome_offer.name(facts))
        self._input.order_tabs()
        self._sync_offers()
        self._input._place_offers()

    def _update_health_strip(self, connection, project):
        """Refresh the persistent health strip from cheap in-process facts.

        ``connection`` / ``project`` are what ``_update_context`` just derived;
        memory-backend and active-job are read O(1) inside ``gather_snapshot``.
        This never calls the doctor or ``get_health`` — the strip must not become
        a main-thread hold. Best-effort: any failure leaves the last-rendered
        cells untouched (never a fabricated green)."""
        # bc-wave BC-2: the strip left the rail; the facts it was fed are kept
        # here and the overflow's 'Health' submenu builds its four cells from
        # them at open time (same producer, same honesty, no rail pixels).
        self._health_facts = (connection, project)

    def _on_help(self):
        """Context-sensitive help, the way Houdini's own F1 behaves.

        Opens the artist help document (docs/help/index.html) — written for
        someone who knows Houdini and does not know Synapse. The engineering
        docs under docs/ are a different audience and are not what Help is for.
        """
        self._open_doc("docs/help/index.html")

    def _open_doc(self, rel):
        """Open a repo doc in the browser — the Houdini-help convention: a doc
        is a control, never a path the artist has to go find.

        Order is deliberate. hou.ui.showHelp is tried first so a registered
        help path renders in Houdini's own browser and the artist never leaves
        the host; QDesktopServices is the honest fallback (the doc is a real
        file on disk and every desktop can open it). Never raises: a failed
        help click must not disturb a working session.
        """
        import os
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        path = os.path.join(root, rel.replace("/", os.sep))
        try:
            import hou
            if hasattr(hou.ui, "showHelp"):
                hou.ui.showHelp(path)
                return
        except Exception:
            pass
        try:
            from qtpy import QtGui, QtCore as _QtCore
            QtGui.QDesktopServices.openUrl(_QtCore.QUrl.fromLocalFile(path))
        except Exception:
            try:
                import webbrowser
                webbrowser.open("file:///" + path.replace(os.sep, "/"))
            except Exception:
                pass

    def _register_selection_cb(self):
        """Update the context line on selection change. hou.ui is graphical-only
        and its callback API can't be probed headlessly, so we feature-detect at
        the call site (V0 at the call site) and fall back to the 2s timer (which
        uses the V1-confirmed hou.selectedNodes / hou.frame). No phantom call is
        ever made; the callback simply self-detects when running live."""
        self._sel_cb = None
        try:
            import hou
            ui = getattr(hou, "ui", None)
            if ui is not None and hasattr(ui, "addSelectionCallback"):
                self._sel_cb = lambda *_a, **_k: self._on_selection_changed()
                ui.addSelectionCallback(self._sel_cb)
        except Exception:
            self._sel_cb = None

    def _on_selection_changed(self):
        """Selection changed → refresh the context line. Guarded so a callback
        firing into a torn-down panel can never crash."""
        try:
            self._update_context()
        except Exception:
            pass
        try:
            self._refresh_identify_enabled()
        except Exception:
            pass

    def closeEvent(self, event):
        from synapse.panel import dive_action
        dive_action.close(self)
        getattr(self, "_end_waiting", lambda: None)()
        picker = getattr(self, "_model_picker", None)
        if picker is not None:
            try:
                picker.close()
            except RuntimeError:
                pass
        inspector = getattr(self, "_selection_inspector", None)
        if inspector is not None:
            inspector.close()
        discovery = getattr(self, "_ollama_discovery", None)
        if discovery is not None:
            discovery.close()
        suggestion = getattr(self, "_lookdev_suggestion", None)
        if suggestion is not None:
            suggestion.shutdown()
        controller = getattr(self, "_notification_controller", None)
        if controller is not None:
            controller.close()
        _revoke_model_connections(getattr(self, "_permission_connections", ()))
        watch = getattr(self, "_recipe_watch", None)
        if watch is not None:
            watch.close()
            self._recipe_watch = None
            self._saved_recipes_dialog = None
        self._session_keys.clear()
        timer = getattr(self, "_location_timer", None)
        if timer is not None:
            timer.stop()
        # Remove the global selection callback so it never fires into a deleted
        # panel (dangling-ref safety).
        cb = getattr(self, "_sel_cb", None)
        if cb is not None:
            try:
                import hou
                hou.ui.removeSelectionCallback(cb)
            except Exception:
                pass
            self._sel_cb = None
        hip_cb = getattr(self, "_hip_cb", None)
        if hip_cb is not None:
            _remove_hip_callback(hip_cb)
            self._hip_cb = None

        # R.2: the freeze beat is owned by a PROCESS-LIFETIME source
        # (server/runtime_beat.py), not this widget — so panel close is a
        # DELIBERATE DETACH, not a chain shutdown. Leaving the beat running is
        # what keeps the Watchdog seeing a live main thread (no false freeze on
        # the healthy runtime the artist just closed) AND keeps freeze
        # protection armed for any operation still finishing headless. The old
        # path shut the whole chain down here — that traded the R310a zombie for
        # zero protection after close. detach_panel never shuts the chain down;
        # it freshens the beat and records the detach.
        try:
            from synapse.server.runtime_beat import detach_panel
            detach_panel()
        except Exception:
            pass
        # Session survival (R.2): persist the current conversation so a reopen
        # restores it. Best-effort; keyed by the HIP it was loaded under (PUX-01).
        try:
            from synapse.server import session_store as _session_store
            _session_store.save_conversation_pinned(
                self._messages, getattr(self, "_conversation_path", None))
        except Exception:
            pass
        super().closeEvent(event)

    # ------------------------------------------------------------ drag & drop
    def dragEnterEvent(self, event):
        try:
            from synapse.panel import dnd
            if dnd.mime_is_acceptable(event.mimeData()):
                event.acceptProposedAction()
        except Exception:
            pass

    def dragMoveEvent(self, event):
        event.acceptProposedAction()

    def dropEvent(self, event):
        """Node-in / SOP-USD-in / files-in → add to the next request's context."""
        try:
            from synapse.panel import dnd
            mime = event.mimeData()
            added = []
            for p in dnd.extract_node_paths(mime) + dnd.extract_files(mime):
                if p and p not in self._pending_context:
                    self._pending_context.append(p)
                    added.append(p)
            if added:
                self._sync_attachment_button()
                try:
                    self._chat.append_system_message(
                        "Added to context: %s — ask away." % ", ".join(added)
                    )
                except Exception:
                    pass
                self._input.setFocus()
            event.acceptProposedAction()
        except Exception:
            pass

    def _on_keep_clicked(self, line):
        """"Save it" under a line that was not saved as a decision."""
        from synapse.panel import decision_action
        self._pressed()
        decision_action.save_offered(self, line)

    def _on_node_clicked(self, node_path):
        """Results-out / locate: a node link selects + frames the node in the
        Network Editor. It never moves the node."""
        from synapse.panel import dnd
        if not dnd.show_node(node_path):
            self._chat.append_system_message("%s can't be shown. It may be gone, or no network editor is open."
                                             % node_path)

    def _copy_conversation(self):
        """Text-copy-out: copy the transcript as markdown for reports / LLMs."""
        try:
            from synapse.panel import dnd
            QtWidgets.QApplication.clipboard().setText(
                dnd.transcript_to_markdown(self._messages)
            )
            self._chat.append_system_message("Conversation copied as markdown.")
        except Exception:
            pass


def _question_ends_after(send):
    """``_send``, and then no question from before the line waits on unseen, whichever way the line went."""
    @functools.wraps(send)
    def sending(panel, text, to_model=False):
        from synapse.panel import prompt_drive
        before = prompt_drive.before_a_line(panel)
        worker = getattr(panel, "_worker", None)
        busy = bool(_ACTIVE_PANEL_WORKERS or getattr(panel, "_dive_asking", False) or worker is not None and worker.isRunning())
        sent = send(panel, text, to_model=to_model)
        prompt_drive.after_a_line(panel, text, before, sent, to_model, busy)
        return sent
    return sending


SynapsePanel._send = _question_ends_after(SynapsePanel._send)      # no decorator: several tests compile the method by itself


def onCreateInterface():
    """Houdini Python Panel entry point — Houdini calls onCreateInterface()."""
    return SynapsePanel()


# Some code paths / older docs use createInterface — alias so either name works.
createInterface = onCreateInterface
