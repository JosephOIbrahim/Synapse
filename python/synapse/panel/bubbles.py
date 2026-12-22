"""Press-and-hold info bubble for every SYNAPSE panel button.

Hover shows the button's normal tooltip. Pressing and holding for about half
a second shows a small bubble with the same text, and releasing after the
bubble appeared does NOT fire the button's click (the release is swallowed and
the button is put back to its un-pressed state), so holding a button is a safe
way to ask what it does.

Exception, safety first: the Stop button (objectName ``DsStop``) is never
swallowed. A hold of half a second or more on Stop may show the bubble, but the
release still clicks, so Stop always stops.

Text precedence (``bubble_text``): an explicit ``set_bubble`` value, then the
``BUBBLES`` registry keyed by objectName, then the button's toolTip. A value
may be a callable returning a str, evaluated at the moment it is shown, for
buttons whose text depends on settings read at that moment (Send, Generate HDA).
Bound methods are held weakly so a bubble never keeps its owner (a panel) alive.
Hover on a button whose explicit bubble is a callable shows that live text
(``QEvent.ToolTip``); other buttons keep Qt's default tooltip.

The bubble is ``QToolTip.showText`` at the button, so it is styled by the
app's existing tooltip rules; no stylesheet is added here. Keyboard activation
is not touched. Disabled buttons receive no mouse events from Qt, so they get
their hover tooltip only.

Install: ``install(root)`` registers ``root`` and puts ONE application-level
event filter in place (once). The filter acts only on QAbstractButton
instances that descend from a registered root (walk up the parent chain), so
buttons added at any time, anywhere under the root, are covered with no
rescan. The filter is removed when the last root is destroyed. Menu actions
are not buttons and are out of scope.
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtWidgets import QAbstractButton, QApplication, QToolTip

HOLD_MS = 500

# objectName -> one plain line. Only for buttons whose objectName is unique;
# most buttons carry their text as a tooltip instead.
BUBBLES: dict = {}

_PLACEHOLDERS = ("", "todo", "tbd", "...", "…", "placeholder", "button", "n/a")

_EXPLICIT = weakref.WeakKeyDictionary()
_CALL_ERRORS = (TypeError, ValueError, RuntimeError, AttributeError, KeyError)


def set_bubble(widget, text_or_callable):
    """Give ``widget`` an explicit bubble: a str, or a callable returning one.

    A bound method is stored as a ``WeakMethod``: the dict value must not
    reference the owner, or owner -> widget -> dict -> owner is never freed.
    """
    value = text_or_callable
    if hasattr(value, "__self__") and hasattr(value, "__func__"):
        value = weakref.WeakMethod(value)
    _EXPLICIT[widget] = value


def _alive(widget):
    """False once Qt has deleted the widget behind this Python object."""
    try:
        widget.objectName()
    except RuntimeError:
        return False
    return True


def _unwrap(value):
    if isinstance(value, weakref.WeakMethod):
        return value()          # None once the owner is gone
    return value


def _resolve(value):
    value = _unwrap(value)
    if callable(value):
        try:
            value = value()
        except _CALL_ERRORS:
            return ""
    return value.strip() if isinstance(value, str) else ""


def bubble_text(widget) -> str:
    """explicit > registry by objectName > toolTip; '' when none."""
    explicit = _EXPLICIT.get(widget)
    if explicit is not None:
        text = _resolve(explicit)
        if text:
            return text
    name = widget.objectName()
    if name and name in BUBBLES:
        text = _resolve(BUBBLES[name])
        if text:
            return text
    return (widget.toolTip() or "").strip()


def is_placeholder(text: str) -> bool:
    return (text or "").strip().lower() in _PLACEHOLDERS


def _live_text(widget) -> str:
    """Text from an explicit callable bubble on ``widget``; '' otherwise."""
    explicit = _EXPLICIT.get(widget)
    if isinstance(explicit, weakref.WeakMethod) or callable(explicit):
        return _resolve(explicit)
    return ""


_STOP_NAME = "DsStop"
_WATCHED_TYPES = frozenset((
    QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
    QEvent.Type.Leave, QEvent.Type.Hide, QEvent.Type.EnabledChange,
    QEvent.Type.ToolTip))


class _Filter(QObject):
    """The single application-level filter."""

    def __init__(self):
        super().__init__()
        self._roots = weakref.WeakSet()
        self._held = weakref.WeakSet()       # buttons whose bubble is showing
        self._timers = weakref.WeakKeyDictionary()
        self._installed = False

    # -- roots ----------------------------------------------------------
    def add_root(self, root):
        self._roots.add(root)
        root.destroyed.connect(self._root_gone)
        if not self._installed:
            app = QApplication.instance()
            if app is not None:
                app.installEventFilter(self)
                self._installed = True

    def _root_gone(self, *_):
        QTimer.singleShot(0, self._maybe_uninstall)

    def _maybe_uninstall(self):
        if self._installed and not any(_alive(r) for r in list(self._roots)):
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._installed = False

    def covers(self, widget) -> bool:
        """True when ``widget`` is, or descends from, a registered root."""
        roots = self._roots
        node = widget
        while node is not None:
            if node in roots:
                return True
            node = node.parent()
        return False

    # -- hold timer -----------------------------------------------------
    def _timer_for(self, button):
        timer = self._timers.get(button)
        if timer is None:
            timer = QTimer(button)
            timer.setSingleShot(True)
            timer.setInterval(HOLD_MS)
            ref = weakref.ref(button)
            timer.timeout.connect(lambda: self._fire(ref()))
            self._timers[button] = timer
        return timer

    def _stop(self, button):
        timer = self._timers.get(button)
        if timer is not None:
            timer.stop()

    def _fire(self, button):
        if button is None or not button.isDown():
            return
        text = bubble_text(button)
        if not text:
            return
        self._held.add(button)
        QToolTip.showText(button.mapToGlobal(QPoint(0, button.height())), text, button)

    # -- events ---------------------------------------------------------
    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in _WATCHED_TYPES or not isinstance(obj, QAbstractButton):
            return False
        if not self.covers(obj):
            return False
        if kind == QEvent.Type.ToolTip:
            text = _live_text(obj)
            if text:
                QToolTip.showText(event.globalPos(), text, obj)
                return True
            return False             # Qt's default tooltip
        if kind == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton and obj.isEnabled():
                self._held.discard(obj)
                self._timer_for(obj).start()
        elif kind == QEvent.Type.MouseButtonRelease:
            self._stop(obj)
            if obj in self._held:
                self._held.discard(obj)
                QToolTip.hideText()
                if obj.objectName() == _STOP_NAME:
                    return False     # Stop always stops
                obj.setDown(False)
                obj.update()
                return True          # swallowed: clicked never fires
        else:
            self._stop(obj)
            self._held.discard(obj)
        return False


_FILTER = None


def install(root):
    """Cover every button under ``root``, now and any added later."""
    global _FILTER
    if _FILTER is None:
        _FILTER = _Filter()
    _FILTER.add_root(root)
    return _FILTER


def is_covered(widget) -> bool:
    """True when the shared filter would act on ``widget``."""
    return _FILTER is not None and _FILTER.covers(widget)


def all_buttons(root):
    """Every QAbstractButton under ``root`` (used by the pin test)."""
    return root.findChildren(QAbstractButton)
