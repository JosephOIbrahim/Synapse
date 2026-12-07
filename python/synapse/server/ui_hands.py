"""Whose hands are on the Network Editor: SYNAPSE's or the artist's.

The rule this module serves: SYNAPSE never moves the artist's selection or
view out from under them. A build may select and frame what it made only when
the selection, the current node and the view are still exactly as SYNAPSE last
saw them -- at the start of the panel turn, or right after its own last build.
Anything else means the artist has touched the network since, and the build
leaves all three alone.

Call everything here on Houdini's main thread. Every read is best-effort: when
the state cannot be read, the answer is "touched", so the build leaves the
network alone. No function here writes to the scene or the UI.
"""

import logging
import threading
import time

try:
    import hou
except ImportError:  # standalone / tests
    hou = None

logger = logging.getLogger(__name__)

_BOUNDS_TOLERANCE = 1e-3     # network units
_SETTLE_MARGIN_S = 0.15      # past the framing transition before the view is re-read

_lock = threading.Lock()
_baseline = None             # the state SYNAPSE last saw; None = never seen
_generation = 0              # bumps on every new baseline; guards a late settle
_settling_until = 0.0        # monotonic time until which SYNAPSE's own framing is moving the view


def _editors():
    ui = getattr(hou, "ui", None)
    if ui is None:
        return []
    return [tab for tab in ui.paneTabs() if isinstance(tab, hou.NetworkEditor)]


def _bounds(editor):
    rect = editor.visibleBounds()
    low, high = rect.min(), rect.max()
    return (float(low[0]), float(low[1]), float(high[0]), float(high[1]))


def _item_key(item):
    """One selected network item as text: nodes by path; network boxes, sticky
    notes and dots by kind, network and session id."""
    path = getattr(item, "path", None)
    if callable(path):
        return path()
    parent = item.parent()
    return "%s:%s:%s" % (type(item).__name__, parent.path() if parent is not None else "",
                         item.sessionId())


def _wire_key(wire):
    source, target = wire.inputNode(), wire.outputNode()
    return "wire:%s:%s>%s:%s" % (source.path() if source is not None else "", wire.outputIndex(),
                                 target.path() if target is not None else "", wire.inputIndex())


def _selection():
    """Everything selected in a network: nodes, network boxes, sticky notes,
    dots and wires. A build's ``clear_all_selected`` drops all of them, so a
    change to any of them is the artist's hand on the network."""
    items = getattr(hou, "selectedItems", None)
    keys = [_item_key(item) for item in (items() if callable(items) else hou.selectedNodes())]
    wires = getattr(hou, "selectedConnections", None)
    if callable(wires):
        keys.extend(_wire_key(wire) for wire in wires())
    return tuple(sorted(keys))


def _read_state():
    """The artist-visible state, or None when it cannot be read."""
    try:
        if hou is None or not hou.isUIAvailable():
            return None
        selection = _selection()
        editors = {}
        for editor in _editors():
            current = editor.currentNode()
            pwd = editor.pwd()
            editors[editor.name()] = {
                "pwd": pwd.path() if pwd is not None else None,
                "current": current.path() if current is not None else None,
                "bounds": _bounds(editor),
            }
        return {"selection": selection, "editors": editors}
    except Exception as exc:  # noqa: BLE001 -- unreadable means "touched"
        logger.debug("ui_hands: state unreadable: %s", exc)
        return None


def _mouse_button_down():
    """True while a mouse button is held: a drag or box-select is in flight and
    its result is not in the selection yet. True too when the mouse state
    cannot be read: unreadable means "touched", like everything here."""
    try:
        from PySide6 import QtCore, QtWidgets
        return QtWidgets.QApplication.mouseButtons() != QtCore.Qt.MouseButton.NoButton
    except Exception as exc:  # noqa: BLE001 -- unreadable: leave the network alone
        logger.debug("ui_hands: mouse state unreadable: %s", exc)
        return True


def _same_bounds(a, b):
    return all(abs(x - y) <= _BOUNDS_TOLERANCE for x, y in zip(a, b))


def mark_seen(set_current=None):
    """Record the state as it is now as the one SYNAPSE last saw.

    Called when a panel turn starts and after a build has framed its nodes.
    ``set_current`` is the path of the node SYNAPSE has just made current
    (the caller passes it only once ``setCurrent`` has run): every Network Editor showing that node's network records it as its
    current node. On 22.0.400 ``NetworkEditor.currentNode()`` still reports the
    previous node right after ``setCurrent`` (measured live: the read-back gave
    the old node, the same read a moment later the new one), so recording the
    read-back blamed SYNAPSE's own change on the artist and the next build in
    the same turn was never framed.
    Returns the new baseline's generation (0 when the state is unreadable, in
    which case there is no baseline and the next build leaves the UI alone).
    """
    global _baseline, _generation, _settling_until
    state = _read_state()
    if state is not None and set_current:
        network = set_current.rsplit("/", 1)[0] or "/"
        for seen in state["editors"].values():
            if seen["pwd"] == network:
                seen["current"] = set_current
    with _lock:
        _baseline = state
        _settling_until = 0.0
        if state is None:
            return 0
        _generation += 1
        return _generation


def settle_view(generation):
    """Re-read only the view into the baseline once a framing transition has
    ended. A no-op when a newer baseline exists, or when the selection or a
    current node no longer match it -- then the artist already moved on, and
    their view must not be adopted as SYNAPSE's."""
    global _baseline, _settling_until
    state = _read_state()
    with _lock:
        if state is None or _baseline is None or generation != _generation:
            return False
        _settling_until = 0.0
        if state["selection"] != _baseline["selection"]:
            return False
        for name, seen in _baseline["editors"].items():
            now = state["editors"].get(name)
            if now is None or now["current"] != seen["current"] or now["pwd"] != seen["pwd"]:
                return False
        for name, now in state["editors"].items():
            if name in _baseline["editors"]:
                _baseline["editors"][name]["bounds"] = now["bounds"]
        return True


def schedule_settle(generation, transition_s):
    """Run :func:`settle_view` once the framing transition is over. Without a
    Qt event loop there is no transition to wait for, so it runs at once."""
    global _settling_until
    if not generation:
        return
    with _lock:
        # until the animated move is over, a moving view is SYNAPSE's own
        _settling_until = time.monotonic() + float(transition_s) + _SETTLE_MARGIN_S
    try:
        from PySide6 import QtCore
        delay_ms = int((float(transition_s) + _SETTLE_MARGIN_S) * 1000)
        QtCore.QTimer.singleShot(delay_ms, lambda: settle_view(generation))
    except Exception as exc:  # noqa: BLE001
        logger.debug("ui_hands: no timer, settling now: %s", exc)
        settle_view(generation)


def artist_untouched():
    """(untouched, reason). ``untouched`` is True only when the selection, every
    Network Editor's current node, network and view are what SYNAPSE last saw
    and no mouse button is down. ``reason`` says what differed, in plain words,
    for the build's result."""
    with _lock:
        seen = _baseline
        view_is_moving = time.monotonic() < _settling_until
    if seen is None:
        return False, ("no SYNAPSE panel turn has recorded the selection and view, "
                       "so a build from outside the panel leaves them alone")
    if _mouse_button_down():
        return False, "a mouse button is down"
    now = _read_state()
    if now is None:
        return False, "the selection and view could not be read"
    if now["selection"] != seen["selection"]:
        return False, "the selection changed since SYNAPSE last looked"
    if set(now["editors"]) != set(seen["editors"]):
        return False, "a Network Editor was opened or closed since SYNAPSE last looked"
    for name, was in seen["editors"].items():
        cur = now["editors"][name]
        if cur["pwd"] != was["pwd"]:
            return False, "a Network Editor moved to another network since SYNAPSE last looked"
        if cur["current"] != was["current"]:
            return False, "the current node changed since SYNAPSE last looked"
        if not view_is_moving and not _same_bounds(cur["bounds"], was["bounds"]):
            return False, "the network view moved since SYNAPSE last looked"
    return True, None


def forget():
    """Drop the baseline (tests). The baseline outlives a panel reload: the
    panel loader clears ``synapse.panel.*`` only."""
    global _baseline, _settling_until
    with _lock:
        _baseline = None
        _settling_until = 0.0
